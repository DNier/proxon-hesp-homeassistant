"""Verify three local P2 exports for the Comfort 21 → 20.5 → 21 °C trial.

Offline only. The receiver records answers, not the outgoing bytes. Match
the recorded traffic to two distinct HA outcomes and their counter deltas.
The physical display and actual transport deadlines need independent checks.
"""

import argparse
import re
import struct
from datetime import timedelta
from pathlib import Path

from custom_components.proxon_hesp.const import STALE_SECONDS
from custom_components.proxon_hesp.hesp.bde_feedback import (
    NORMAL_VALVES,
    cyclic_sample,
    operating_context,
    room_sample,
)
from custom_components.proxon_hesp.hesp.bde_window import (
    CONFIRMATION_SECONDS,
    MAX_ROTATION_MS,
    READBACK_SECONDS,
    BdeWindow,
    P2Sequence,
)
from tools import verify_hesp_archive as archive
from tools.verify_bde_boost import (
    Incomplete,
    _check,
    _comfort_feedback,
    _counter,
    _handoffs,
    _read,
    _reservations,
    _snapshot,
)

_REPLY = bytes.fromhex("1240009401000008")
_ACK = bytes.fromhex("13c0009401000000")


def _capture(data, stamp):
    capture = data["event_capture"]["passive_capture"]
    _check(isinstance(capture, dict), "capture")
    # A passive ring may begin inside an unrelated frame. Validate all
    # metadata but require complete bytes over the actual comparison below.
    archive._passive(capture, {}, lambda _: None, lambda _: None)
    _check(capture["prefix_bytes_omitted"] == 0, "capture")
    exported = archive._utc(capture["exported_at_utc"])
    rows = [
        (
            archive._utc(row["received_utc"]),
            row["elapsed_ms"],
            bytes.fromhex(row["hex"]),
        )
        for row in capture["chunks"]
    ]
    # last_valid_received_utc marks decoded values. The last received
    # frame can instead be a request or a direct reply.
    _check(
        rows[-1][0] - timedelta(milliseconds=MAX_ROTATION_MS) <= stamp
        and stamp <= exported
        and exported - rows[-1][0] <= timedelta(milliseconds=MAX_ROTATION_MS),
        "timestamp",
    )
    return rows, exported


def _baseline(rows, exported, value):
    """A fresh key alone cannot tell us the initial 0227 value."""
    for stamp, _, raw in reversed(rows):
        if (exported - stamp).total_seconds() >= STALE_SECONDS:
            break
        # A partial receive cannot establish the latest regular value.
        frames = P2Sequence.complete_frames(raw)
        _check(frames, "baseline")
        for frame in reversed(frames):
            if (sample := cyclic_sample(frame)) and sample[0] == "target":
                _check(sample[1] == struct.pack("<f", value), "baseline")
                return
    raise Incomplete("baseline")


def _suffix(left, right, exported):
    """Prove the two exports overlap, even when the ring has advanced."""
    split = next((i for i, row in enumerate(right) if row[0] > left[-1][0]), len(right))
    _check(0 < split <= len(left) and split < len(right), "overlap")
    _check(right[split][0] > exported, "overlap")
    shift = left[-split][1]
    for (a, x, raw), (b, y, other) in zip(left[-split:], right[:split], strict=True):
        # elapsed_ms is rounded again relative to each ring's first byte.
        _check(a == b and raw == other and abs(x - shift - y) <= 1, "overlap")
    return right[split:]


def _exchange(rows, before, after):
    """Validate the three isolated replies alongside the regular P2 rotation."""
    expected = operating_context("target", before)
    expected["valves"] = NORMAL_VALVES
    target = struct.pack("<f", after)
    answers = (_REPLY + expected["target"], _ACK, _REPLY + target)
    gate = BdeWindow()
    start = rows[0][0]
    triggers = []
    seen = set()
    changed = False
    for i, (stamp, ms, raw) in enumerate(rows):
        phase = len(triggers)
        elapsed = (stamp - start) // timedelta(microseconds=1)
        _check(abs(elapsed - (ms - rows[0][1]) * 1000) <= 1000, "receipt_clock")
        if phase == 3 and gate.pending:
            # Include the 02DF that closes the readback window.
            _check(stamp - triggers[1] <= timedelta(seconds=READBACK_SECONDS), "timing")
        is_reply = raw[:8] in (_REPLY, _ACK)
        if is_reply:
            _check(phase < 3 and raw[:-2] == answers[phase], "reply")
            gate.expect(raw[:8])
        frames = gate.feed(raw, elapsed / 1e6)
        if is_reply:
            # The gate requires an isolated trigger immediately before
            # each reply. The receiver's deadlines start at this trigger.
            triggers.append(rows[i - 1][0])
            if phase == 0:
                _check(seen == expected.keys() | {"room"}, "baseline")
            elif phase == 1:
                _check(triggers[1] - triggers[0] <= timedelta(seconds=11), "timing")
                seen.clear()
            else:
                _check(changed and seen == expected.keys() | {"room"}, "echo")
                readback = stamp
            continue
        for frame in frames:
            if (room := room_sample(frame, reference_trial=True)) is not None:
                _check(room, "room")
                seen.add("room")
            if not (sample := cyclic_sample(frame)):
                continue
            key, value = sample
            if key == "target" and phase == 2 and not changed and value == target:
                _check(
                    stamp - triggers[1] <= timedelta(seconds=CONFIRMATION_SECONDS),
                    "timing",
                )
                expected[key] = target
                changed = True
            _check(expected[key] == value, "cyclic")
            seen.add(key)
    _check(
        len(triggers) == 3 and not gate.pending and gate.at_frame_boundary, "sequence"
    )
    return readback


def _trial(before, lower, restored):
    source = before["bde_boost_series"]
    _check(isinstance(source, str) and re.fullmatch("[0-9a-f]{32}", source), "series")
    seen = {before["bde_controls"]["operation_id"]}
    prior = None
    for data, value in ((before, 21.0), (lower, 20.5), (restored, 21.0)):
        stamp, counts = _snapshot(data, "target")
        control = data["bde_controls"]
        counters = (
            *counts,
            _reservations(data),
            _counter(data["statistics"]["bde_target_replies"]),
        )
        _check(
            data["integration_version"] == before["integration_version"]
            and bool(data["integration_version"])
            and control["enabled"] == before["bde_controls"]["enabled"]
            and _handoffs(data) == _handoffs(before),
            "configuration",
        )
        _check(data["bde_boost_series"] == source, "series")
        _comfort_feedback(data, False)
        _check(
            control["panel_conflict"] is None
            and data["bde_boost_timer"]["status"] == "off"
            and data["bde_boost_compressor"]["latest_stopped"] is True
            and "room_temperature" in data["fresh_keys"]
            and control.get("rejected_inputs", []) == [],
            "feedback",
        )
        reply = data["bde_target_readback"]
        if reply is not None:
            _check(
                reply["temperature_c"] == value
                and _counter(reply["age_seconds"]) < STALE_SECONDS,
                "readback",
            )
        current, exported = _capture(data, stamp)
        if prior is None:
            _check(control["status"] in ("idle", "aborted", "confirmed"), "baseline")
            _baseline(current, exported, value)
        else:
            left, previous, last_stamp, last_counts, previous_export = prior
            identifier = control["operation_id"]
            _check(
                control["status"] == "confirmed"
                and control["last_setting"] == "target"
                and identifier not in seen
                and re.fullmatch("[0-9a-f]{32}", identifier)
                and control["previous"] == previous
                and control["requested"] == value
                and "abort_step" not in control
                and all(
                    control[k] is None
                    for k in (
                        "already_current",
                        "missing_confirmation",
                        "conflict",
                        "resolution",
                        "observed",
                    )
                ),
                "operation",
            )
            seen.add(identifier)
            _check(stamp > max(last_stamp, previous_export), "timestamp")
            delta = tuple(b - a for a, b in zip(last_counts, counters, strict=True))
            # One reservation, one SET, two reads (12 + 14 + 12 bytes).
            _check(delta == (1, 1, 38, 38, 0, 0, 0, 1, 2), "counters")
            received = _exchange(
                _suffix(left, current, previous_export), previous, value
            )
            age = (exported - received).total_seconds()
            # The display rounds down to seconds. Allow a small difference
            # between the sampling of the cache and the UTC export clock.
            if reply is None:
                _check(age >= STALE_SECONDS - 0.01, "readback")
            else:
                _check(-0.01 <= age - reply["age_seconds"] < 1.01, "readback")
        prior = current, value, stamp, counters, exported


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("before", "lower", "restored"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args(argv)
    try:
        reports = [_read(path) for path in (args.before, args.lower, args.restored)]
    except OSError, KeyError, TypeError, RecursionError, ValueError:
        print("invalid_export")
        return 2
    try:
        _trial(*reports)
    except Incomplete as exc:
        print("incomplete", str(exc))
        return 1
    except KeyError, TypeError, IndexError, ValueError, OverflowError, RecursionError:
        print("incomplete fields_or_stream")
        return 1
    print("consistent_measurements panel_check_separate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
