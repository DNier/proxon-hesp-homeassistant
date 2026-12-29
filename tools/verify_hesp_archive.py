"""Verify one local HESP HA diagnostics export (manual/event v3, passive v1).

Exit 0: readable retained data, no detected loss or unfinished recording.
Exit 1: structurally readable but empty, ongoing, partial or loss reported.
Exit 2: invalid or unreadable file. No receiver, network or output file.
This cannot check the current device, another export, or HA history.
"""

import argparse
import json
import math
import re
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

from custom_components.proxon_hesp import capture as manual
from custom_components.proxon_hesp import event_capture as events
from custom_components.proxon_hesp.const import PROFILE
from custom_components.proxon_hesp.hesp.decoder import Decoder
from tools.inventory_capture import inventory

# Room for 5.5 MiB of hex-encoded recordings, JSON metadata and indentation.
_MAX_EXPORT = 64 * 1024 * 1024
_EVENT_ENDS = {
    "duration_limit",
    "byte_limit",
    "chunk_limit",
    "disabled",
    "disconnected",
    "candidate_retriggered",
}


class _Invalid(ValueError):
    """Only fixed diagnostic codes leave this module."""


def _check(condition, code):
    if not condition:
        raise _Invalid(code)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _check(key not in result, "duplicate_key")
        result[key] = value
    return result


def _count(value):
    _check(type(value) is int and value >= 0, "invalid_count")
    return value


def _number(value):
    _check(
        type(value) in (float, int) and math.isfinite(value) and value >= 0,
        "invalid_number",
    )
    return value


def _utc(text):
    try:
        stamp = datetime.fromisoformat(text)
    except TypeError, ValueError:
        raise _Invalid("invalid_utc") from None
    _check(stamp.utcoffset() == timedelta(0), "invalid_utc")
    return stamp


def _timed(rows, count, limit, end_ms, code):
    _check(type(rows) is list and len(rows) == _count(count) <= limit, code)
    last = 0
    for row in rows:
        at = _count(row["elapsed_ms"])
        _check(last <= at <= end_ms, "invalid_elapsed_ms")
        last = at
    return rows


def _text(value, limit):
    try:
        manual.validate_observation_text(value, limit)
        value.encode("utf-8")
    except ValueError:
        raise _Invalid("invalid_annotation") from None


def _event(item):
    kind = item["type"]
    if kind == "diagnostic_trigger":
        _text(item["label"], manual.MAX_LABEL_LENGTH)
    elif kind in ("compressor_started", "compressor_stopped"):
        rpm = _number(item["rpm"])
        _check(
            rpm <= 10000 and (rpm > 0) == (kind == "compressor_started"), "event_rpm"
        )
    else:
        if kind == "raw_bit_changed":
            bit = events.RAW_BIT_TRIGGERS.get(item["key"])
            _check(bit is not None and _count(item["bit"]) == bit, "event_bit")
            size = 2 if item["key"] == "raw_118007_0191" else 4
        else:
            _check(kind == "status_0208_bit_28_changed", "event_type")
            bit, size = 28, 4
        raw = item["raw"]
        _check(re.fullmatch(r"[a-fA-F0-9]+", raw) and len(raw) == size * 2, "event_raw")
        active = bool(int.from_bytes(bytes.fromhex(raw), "little") & (1 << bit))
        _check(item["active"] is active, "event_state")


def _stream(record, summary, end_ms, partial, warn, *, passive=False, idle=False):
    byte_limit = events.RING_BYTES if passive else manual.MAX_BYTES
    chunk_limit = events.RING_CHUNKS if passive else manual.MAX_CHUNKS
    _check(
        _count(record["max_bytes"]) == byte_limit
        and _count(record["max_chunks"]) == chunk_limit,
        "stream_limits",
    )
    rows = _timed(
        record["chunks"], record["chunk_count"], chunk_limit, end_ms, "chunk_count"
    )
    size = 0
    for row in rows:
        raw = row["hex"]
        _check(re.fullmatch(r"[a-fA-F0-9]+", raw) and len(raw) % 2 == 0, "invalid_hex")
        size += len(raw) // 2
    _check(size == _count(record["bytes"]) <= byte_limit, "byte_count")
    summary.update(chunks=len(rows), bytes=size)
    if not rows:
        if not idle:
            partial("empty")
        return
    # Match the existing offline reader; a TCP window may cut an outer frame.
    report = inventory(rows, include_frame_observations=True)
    summary.update(frames=report["frames"], unparsed_bytes=report["unparsed_bytes"])
    if not report["frames"]:
        partial("no_complete_frame")
    elif report["unparsed_bytes"]:
        observations = report["frame_observations"]
        prefix = observations[0]["unparsed_bytes_before"]
        before_last = observations[-1]["unparsed_bytes_before"]
        suffix = report["unparsed_bytes"] - before_last
        if before_last != prefix or max(prefix, suffix) >= 138:
            partial("unparsed_stream")
            return
        # A complete, known frame with a bad checksum is not a cut TCP edge.
        stream = bytes.fromhex("".join(row["hex"] for row in rows))
        for edge in (stream[:prefix], stream[len(stream) - suffix :]):
            decoder = Decoder()
            decoder.feed(edge)
            if decoder.stats.checksum_rejected:
                partial("unparsed_stream")
                return
        warn("edge_bytes")


def _window(record, summary, partial, warn, *, event=False, archived=False):
    _check(_count(record["format_version"]) == 3, "recording_format")
    duration = _number(record["duration_seconds"])
    configured = _count(record["configured_duration_seconds"])
    elapsed = _number(record["actual_duration_seconds"])
    end_ms = round(elapsed * 1000)
    status = record["status"]
    if event:
        reason = record["completion_reason"]
        enabled = record["enabled"]
        _check(type(enabled) is bool, "event_enabled")
        expected = "waiting" if enabled else "disabled"
        if reason == "recording":
            expected = "recording"
            _check(enabled, "event_enabled")
        elif reason != "idle":
            _check(reason in _EVENT_ENDS, "completion_reason")
            expected = "ready"
        _check(
            status == expected and (not archived or status == "ready"), "event_status"
        )
        _check(configured == events.POST_SECONDS, "event_configuration")
        pre = _number(record["pre_duration_seconds"])
        post = _count(record["requested_post_seconds"])
        _check(
            record["requested_pre_seconds"] == events.PRE_SECONDS
            and record["max_post_seconds"] == events.MAX_POST_SECONDS
            and pre <= events.PRE_SECONDS
            and post in (events.POST_SECONDS, events.RAW_BIT_POST_SECONDS)
            and pre + post - 0.001 <= duration <= pre + events.MAX_POST_SECONDS + 0.001,
            "event_duration",
        )
        triggers = _timed(
            record["events"],
            record["event_count"],
            events.MAX_EVENTS,
            end_ms,
            "event_count",
        )
        _check(bool(triggers) == (reason != "idle"), "event_presence")
        # A late timer may delay the stop, but cannot reopen a closed window.
        # Match EventCapture._record_event in order, at exported ms precision.
        deadline_ms = round(pre * 1000) + events.POST_SECONDS * 1000
        for trigger in triggers:
            _event(trigger)
            at = trigger["elapsed_ms"]
            _check(at <= deadline_ms, "trigger_deadline")
            if trigger["type"] == "raw_bit_changed":
                deadline_ms = at + events.RAW_BIT_POST_SECONDS * 1000
        omitted = _count(record["omitted_events"])
        if omitted:
            partial("omitted_events")
        if not omitted:
            raw_edges = [t for t in triggers if t["type"] == "raw_bit_changed"]
            expected_post = (
                events.RAW_BIT_POST_SECONDS if raw_edges else events.POST_SECONDS
            )
            origin = raw_edges[-1]["elapsed_ms"] / 1000 if raw_edges else pre
            _check(
                post == expected_post and abs(duration - origin - post) <= 0.001,
                "event_duration",
            )
        if triggers:
            _check(triggers[0]["elapsed_ms"] == round(pre * 1000), "event_start")
            if pre < events.PRE_SECONDS:
                warn("short_prehistory")
        summary.update(events=len(triggers), omitted_events=omitted)
    else:
        reason = status
        _check(reason in manual.STATUSES, "manual_status")
        manual.validate_duration(configured)
        manual.validate_duration(duration)
    # A delayed stop can increase the elapsed time but cannot admit new
    # bytes or markers. Use the actual window, including event extensions.
    data_end_ms = min(end_ms, round(duration * 1000))
    markers = _timed(
        record["observations"],
        record["observation_count"],
        manual.MAX_OBSERVATIONS,
        data_end_ms,
        "marker_count",
    )
    _check(record["max_observations"] == manual.MAX_OBSERVATIONS, "marker_limits")
    for marker in markers:
        _text(marker["label"], manual.MAX_LABEL_LENGTH)
        _text(marker["observation"], manual.MAX_OBSERVATION_LENGTH)
    summary.update(markers=len(markers))
    if reason == "idle":
        _check(
            record["started_utc"] is None
            and record["stopped_utc"] is None
            and not elapsed
            and not markers
            and record["chunks"] == []
            and _count(record["bytes"]) == _count(record["chunk_count"]) == 0,
            "idle_data",
        )
        _stream(record, summary, 0, partial, warn, idle=True)
        return
    start = _utc(record["started_utc"])
    if reason == "recording":
        _check(record["stopped_utc"] is None, "running_stop")
        partial("recording")
    else:
        stop = _utc(record["stopped_utc"])
        _check(stop >= start, "stop_before_start")
        # A wall-clock jump leaves the bytes readable but can misplace an
        # observation in UTC. The monotonic duration is rounded to milliseconds.
        tolerance = timedelta(seconds=events.MAX_CLOCK_SKEW_SECONDS, microseconds=500)
        if abs((stop - start) - timedelta(seconds=elapsed)) > tolerance:
            partial("duration_clock")
        if reason not in ("manual", "duration_limit"):
            partial(reason)
        elif (
            record["bytes"] == manual.MAX_BYTES
            or record["chunk_count"] == manual.MAX_CHUNKS
        ):
            # Capture.feed closes immediately on an exact fit. Neither the
            # timer nor a later manual stop can replace that completion reason.
            partial("unreported_limit")
        elif reason == "duration_limit" and elapsed + 0.001 < duration:
            partial("short_duration")
    summary.update(windows=1)
    _stream(record, summary, data_end_ms, partial, warn)
    if not event:
        return
    times = [row["elapsed_ms"] for row in record["chunks"]]
    if pre > 0 or triggers[0]["type"] == "diagnostic_trigger":
        # A first explicit trigger needs a ring chunk even at rounded zero.
        _check(times and times[0] == 0, "prehistory_start")
    for trigger in triggers:
        if trigger["type"] != "diagnostic_trigger":
            continue
        # Also check triggers joining an existing capture. Rounding can put
        # a valid sub-30-second interval exactly on the boundary.
        at = trigger["elapsed_ms"]
        end = bisect_right(times, at)
        if not end or at - times[end - 1] > events.STALE_SECONDS * 1000:
            partial("trigger_context")
            break


def _passive(record, summary, partial, warn):
    _check(
        _count(record["format_version"]) == 1
        and record["source_kind"] == "passive_received_snapshot"
        and record["status"] == "partial"
        and record["completion_reason"] == "passive_snapshot"
        and record["timestamp_basis"] == "original_received_utc_and_monotonic_elapsed",
        "passive_format",
    )
    skew = events.MAX_CLOCK_SKEW_SECONDS
    _check(
        record["max_age_seconds"] == events.PRE_SECONDS
        and _number(record["clock_skew_tolerance_seconds"]) == skew,
        "passive_limits",
    )
    first = previous = _utc(record["started_utc"])
    last = _utc(record["received_until_utc"])
    exported = _utc(record["exported_at_utc"])
    _check(
        first <= last <= exported
        and (exported - first).total_seconds() <= events.PRE_SECONDS + skew,
        "passive_range",
    )
    omitted = _count(record["prefix_bytes_omitted"])
    if omitted:
        partial("prefix_omitted")
    summary.update(windows=1, prefix_bytes_omitted=omitted)
    warn("partial_snapshot")
    _stream(record, summary, events.PRE_SECONDS * 1000, partial, warn, passive=True)
    rows = record["chunks"]
    _check(
        rows and rows[0]["elapsed_ms"] == 0 and _utc(rows[0]["received_utc"]) == first,
        "first_receipt",
    )
    prior_ms = 0
    for row in rows:
        now = _utc(row["received_utc"])
        ms = row["elapsed_ms"]
        _check(
            previous <= now <= last
            and abs((now - first).total_seconds() - ms / 1000) <= skew + 0.001
            and abs((now - previous).total_seconds() - (ms - prior_ms) / 1000)
            <= skew + 0.001,
            "receipt_clock",
        )
        previous, prior_ms = now, ms
    _check(previous == last, "last_receipt")
    # Export age is monotonic. Check the last receipt too, so opposite UTC
    # offsets cannot extend the ring's age beyond its advertised retention.
    _check(
        prior_ms / 1000 + (exported - last).total_seconds()
        <= events.PRE_SECONDS + skew + 0.001,
        "receipt_clock",
    )


def _read(path):
    if not path.is_file():
        raise OSError
    _check(path.stat().st_size <= _MAX_EXPORT, "file_too_large")
    doc = json.loads(
        path.read_bytes(), object_pairs_hook=_unique, parse_constant=_number
    )
    _check(isinstance(doc, dict), "not_diagnostics")
    data = doc.get("data", doc)
    _check(data["profile"] == PROFILE, "wrong_profile")
    version = data["integration_version"]
    _check(type(version) is str and version.strip(), "missing_version")
    for record in (data["capture"], data["event_capture"]):
        _check(
            record["profile"] == PROFILE and record["integration_version"] == version,
            "inconsistent_export",
        )
    return data


def _archive(record):
    previous = record["previous_captures"]
    _check(
        type(previous) is list and len(previous) < events.MAX_CAPTURES, "archive_size"
    )
    count = _count(record["capture_count"])
    overwritten = _count(record["overwritten_captures"])
    active = record["completion_reason"] != "idle"
    _check(
        count == len(previous) + active and (active or not previous), "archive_count"
    )
    # Each archived snapshot includes the counters from its own export time.
    for offset, window in enumerate([record, *reversed(previous)]):
        total = count + overwritten - offset
        _check(
            window["max_captures"] == events.MAX_CAPTURES
            and _count(window["capture_count"]) == min(total, events.MAX_CAPTURES)
            and _count(window["overwritten_captures"])
            == max(0, total - events.MAX_CAPTURES),
            "archive_sequence",
        )
        if offset:
            _check(
                "previous_captures" not in window and "passive_capture" not in window,
                "nested_archive",
            )
    return previous, overwritten


def verify(path: Path) -> dict:
    """Check all recording sections. Export no raw values, timestamps or paths."""
    reasons, warnings = set(), set()
    totals = {
        k: Counter(windows=0, chunks=0, bytes=0, frames=0)
        for k in ("manual", "event", "archive", "passive")
    }
    section = "file"
    status = "invalid"

    def partial(code):
        reasons.add(f"{section}_{code}")

    def warn(code):
        warnings.add(f"{section}_{code}")

    try:
        data = _read(path)
        section = "manual"
        _window(data["capture"], totals[section], partial, warn)
        section = "event"
        current = data["event_capture"]
        previous, overwritten = _archive(current)
        totals[section]["overwritten_captures"] = overwritten
        if overwritten:
            partial("overwritten")
        _window(current, totals[section], partial, warn, event=True)
        section = "archive"
        for record in previous:
            _window(record, totals[section], partial, warn, event=True, archived=True)
        # A later pre-roll may overlap the earlier window. Its first trigger
        # cannot precede the earlier stop, allowing half a millisecond for
        # the rounded offset. A UTC clock jump can also explain a conflict.
        for earlier, later in pairwise([*previous, current]):
            overlap = _utc(earlier["stopped_utc"]) - _utc(later["started_utc"])
            trigger_ms = later["events"][0]["elapsed_ms"]
            if overlap > timedelta(milliseconds=trigger_ms, microseconds=500):
                partial("window_order")
        section = "passive"
        snapshot = current["passive_capture"]
        if snapshot is not None:
            _check(current["enabled"], "disabled")
            _passive(snapshot, totals[section], partial, warn)
        elif current["enabled"]:
            partial("missing")
        if not any(group["bytes"] for group in totals.values()):
            reasons.add("no_recorded_data")
    except _Invalid as exc:
        error = str(exc)
    except OSError:
        status, error = "unreadable", "read_failed"
    except json.JSONDecodeError, UnicodeError, RecursionError:
        error = "invalid_json"
    except TypeError, KeyError, ValueError, OverflowError:
        error = "invalid_fields"
    else:
        return {
            "ready": not reasons,
            "readable": True,
            "status": "partial" if reasons else "complete",
            "reasons": sorted(reasons),
            "warnings": sorted(warnings),
            **totals,
        }
    return {
        "ready": False,
        "readable": False,
        "status": status,
        "reasons": [f"{section}_{error.removeprefix(section + '_')}"],
        "warnings": [],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.verify_hesp_archive", description=__doc__
    )
    parser.add_argument("export", type=Path, help="One local HESP HA JSON file")
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error("Expected one HESP export")
    report = verify(args.export)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ready"] else 1 if report["readable"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
