"""Audit intensive ventilation in local HA exports. No device access.

Windows are independent, so overlapping exports count repeatedly. Both
distinct_utc and duration_by_utc use exact UTC receipts across exports, with
runs keyed by first ON and subsequent first OFF. Times refer to the chunks
completing frames.
A duration candidate is a recent panel observation. It does not establish
the selected timer or an automatic stop.
duration_comparisons compares a separately received preset with the full
flag interval. A split flag cannot supply either boundary or bridge a gap.
The runtime bounds bracket transitions between consecutive 01F8 reports.
Use original receipt precision for the bounds. When the snapshot includes
both elapsed time and UTC, neither clock may bridge a missed rotation.

preset_observations retains the last direct 0195 reply before a start
separately from the last reply during that run. Compare next_before only
with a new reading while OFF. Unconfirmed bytes have no assigned unit.
The distinct counts apply within each row. Overlapping windows can provide
different context for the same receipt, so never sum them across rows.
"""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from custom_components.proxon_hesp.boost_timing import RunPresets
from custom_components.proxon_hesp.hesp.decoder import (
    BDE_PRESET_READBACKS,
    decode_bde_boost,
    intensive_flag,
)
from tools.audit_p2_clock import _chunks, _timestamp
from tools.frame_observations import frames
from tools.inventory_capture import inventory

# Passive continuity follows the 01F8 rotation even during quiet receives.
# The active transaction's receive limit is independent of this audit.
ROTATION_MS = 6_500
OBSERVED_MINUTES = {f"observed_{value}": value for value in BDE_PRESET_READBACKS}
PRESET_MS = 30_000


class _PresetObservations:
    """Keep only aggregated labels and private keys for exact deduplication."""

    fields = {
        "replies": ("phase", "code"),
        "starts": ("before",),
        "complete_runs": ("before", "last_during"),
        "duration_comparisons": ("basis", "minutes", "result", "during"),
        "next_starts": ("before", "last_during", "next_before"),
    }

    def __init__(self):
        self.counts = Counter()
        self.distinct = defaultdict(set)
        self.undated_runs = 0

    def add(self, group, labels, times):
        key = (group, labels)
        self.counts[key] += 1
        if None not in times:
            self.distinct[key].add(times)
        elif group == "duration_comparisons":
            self.undated_runs += 1

    def duration_by_utc(self):
        """Count each pair once, without merging evidence between exports."""
        results = defaultdict(set)
        for key in self.counts:
            group, labels = key
            if group != "duration_comparisons":
                continue
            for times in self.distinct[key]:
                results[times].add(labels)
        counts = Counter()
        for labels in results.values():
            if len(labels) != 1:
                counts["mixed_context"] += 1
            else:
                (comparison,) = labels
                _, _, result, _ = comparison
                counts[result] += 1
        return {
            "unique_runs": len(results),
            "results": dict(sorted(counts.items())),
            "windows_without_utc": self.undated_runs,
        }

    def export(self):
        rows = {group: [] for group in self.fields}
        for key, count in sorted(self.counts.items()):
            group, labels = key
            rows[group].append(
                {
                    **dict(zip(self.fields[group], labels, strict=True)),
                    "count": count,
                    "distinct_utc": len(self.distinct[key]),
                }
            )
        return rows


def _code(payload):
    if len(payload) != 2:
        return "invalid_length"
    value = int(payload, 16)
    return (
        f"observed_{value}" if value in BDE_PRESET_READBACKS else f"unconfirmed_{value}"
    )


def _intervals(first, last):
    """Compare exact microseconds on each available time axis."""
    yield last["elapsed_us"] - first["elapsed_us"]
    if first["utc"] is not None and last["utc"] is not None:
        yield last["utc"] - first["utc"]


@dataclass(slots=True)
class _Run:
    preceding_off: dict
    first_on: dict
    before: str
    dated_preset: int | None
    samples: RunPresets = field(default_factory=RunPresets)

    def compare(self, last_on, first_off, split_signal, last_during):
        if last_during == "ambiguous":
            self.samples.observe(None)
        # Compare each clock separately before rounding the interval for
        # display. Mixed availability of UTC must not hide a missing bound.
        bounds = []
        edges = self.preceding_off, self.first_on, last_on, first_off
        if (
            split_signal < self.preceding_off["index"]
            and len({edge["utc"] is None for edge in edges}) == 1
        ):
            for low_us, high_us in zip(
                _intervals(self.first_on, last_on),
                _intervals(self.preceding_off, first_off),
                strict=True,
            ):
                bounds.append((low_us / 1_000_000, high_us / 1_000_000))
        return self.samples.compare(self.dated_preset, None, bounds)


def _observe_code(previous, now, code):
    """Do not resolve conflicting replies by file order within one receipt."""
    if (
        previous is not None
        and previous[1] != code
        and min(_intervals(previous[0], now)) <= 0
    ):
        code = "ambiguous"
    return now, code


def _close_phase(reply, now):
    """A direct transition sharing either timestamp ends attribution early."""
    if reply is not None and min(_intervals(reply[0], now)) <= 0:
        return reply[0], "ambiguous"
    return reply


def _last_code(reply, end, *, after=None):
    if reply is None:
        return "missing"
    stamp, code = reply
    if min(_intervals(stamp, end)) <= 0 or (
        after is not None and min(_intervals(after, stamp)) <= 0
    ):
        return "ambiguous"
    if after is None and max(_intervals(stamp, end)) >= PRESET_MS * 1000:
        return "missing"
    return code


def _segments(chunks, counts, *, precise=False):
    """Break before framing, so a partial telegram cannot span a receive gap."""
    elapsed = "elapsed_ms" in chunks[0]
    start = previous = _timestamp(chunks[0], elapsed)
    previous_utc = None
    batch = []
    for chunk in chunks:
        stamp = _timestamp(chunk, elapsed)
        if stamp < previous:
            raise ValueError("Unordered capture")
        utc = stamp
        if elapsed:
            utc = _timestamp(chunk, False) if "received_utc" in chunk else None
        gap = stamp - previous
        if precise and utc is not None and previous_utc is not None:
            if utc < previous_utc:
                raise ValueError("Unordered UTC receipts")
            gap = max(gap, utc - previous_utc)
        # A missing UTC sample could hide a long interval between two
        # otherwise regular elapsed-time reports. Start over on either edge.
        clock_changed = precise and (utc is None) != (previous_utc is None)
        if batch and (clock_changed or gap > ROTATION_MS * 1000):
            counts["receive_gaps"] += 1
            yield batch
            batch = []
        previous, previous_utc = stamp, utc
        item = {"elapsed_ms": (stamp - start) // 1000, "hex": chunk["hex"], "utc": utc}
        if precise:
            item["elapsed_us"] = stamp - start
        batch.append(item)
    yield batch


def _scan(batch, counts, routes, runs, distinct, observations):
    """Consume only checksum-checked frames in wire order, never mix routes."""
    # Inventory carries a single integer per completing chunk. Use its index
    # to recover both clocks without merging receipts in the same millisecond.
    indexed = [{"elapsed_ms": i, "hex": chunk["hex"]} for i, chunk in enumerate(batch)]
    report = inventory(indexed, include_frame_observations=True)
    # A completion timestamp cannot date a split frame. Keep the existing
    # completion-based counts, but require intact evidence for the comparison.
    offset = 0
    for i, chunk in enumerate(batch):
        chunk["index"] = i
        chunk["offset"] = offset
        chunk["size"] = len(bytes.fromhex(chunk["hex"]))
        offset += chunk["size"]
    parsed = 0
    split_signal = uncertain_preset = -1
    skipped = 0
    off_since = None
    state = last = start = preset = during = completed = leading = None
    for row in frames(report):
        now = batch[row["elapsed_ms"]]
        size = row["payload_bytes"] + 10
        split = parsed + row["unparsed_bytes_before"] < now["offset"]
        parsed += size
        utc = now["utc"]
        if row["unparsed_bytes_before"] != skipped:
            counts["framing_breaks"] += 1
            skipped = row["unparsed_bytes_before"]
            state = last = start = preset = during = completed = leading = None
        if row["header"] == "124000" and row["dp"] == 0x019A:
            if split:
                split_signal = now["index"]
            # Like BoostTiming, keep 01F8 as the only source of edges.
            # A direct reversal can hide a whole stop and restart.
            direct = decode_bde_boost(bytes.fromhex(row["payload_hex"]))
            if direct is None or (leading is not None and direct != leading):
                state = last = start = preset = during = completed = leading = None
            elif state is not None and direct != state:
                if leading is None:
                    if state:
                        during = _close_phase(during, now)
                    else:
                        preset = _close_phase(preset, now)
                leading = direct
            continue
        if row["dp"] == 0x0195:
            routes[row["identity"]] += 1
            if row["header"] == "124000":
                code = _code(row["payload_hex"])
                minutes = OBSERVED_MINUTES.get(code)
                if split or now["size"] != size:
                    uncertain_preset = now["index"]
                bucket = f"bde_{minutes}min" if minutes else "bde_unmapped"
                counts[bucket] = counts.get(bucket, 0) + 1
                if minutes and utc is not None:
                    distinct.setdefault(bucket, set()).add(utc)
                phase = "unassigned"
                # Between a leading 019A and its matching 01F8, a preset
                # belongs to neither the previous phase nor the next one.
                if (
                    leading is None
                    and last is not None
                    and max(_intervals(last, now)) <= ROTATION_MS * 1000
                ):
                    phase = "on" if state else "off"
                    if not state:
                        preset = _observe_code(preset, now, code)
                        # Re-establish OFF before accepting a new preset.
                        # An intact OFF after this answer cannot date it.
                        if last["index"] <= split_signal:
                            uncertain_preset = now["index"]
                        # The first OFF and its bundled preset have no
                        # independent timestamps, including after a reset.
                        if min(_intervals(off_since, now)) <= 0:
                            preset = (now, "ambiguous")
                    elif start is not None:
                        during = _observe_code(during, now, code)
                        start.samples.observe(
                            minutes
                            if uncertain_preset < now["index"]
                            and min(_intervals(start.first_on, now)) > 0
                            else None
                        )
                observations.add("replies", (phase, code), (utc,))
            continue
        if row["header"] != "118000" or row["dp"] != 0x01F8:
            continue
        if split:
            split_signal = now["index"]
        if row["identity"] != "118000/0x01F8/4":
            # A checksum-valid but unusable flag can hide an intervening edge.
            counts["invalid_flag_lengths"] += 1
            state = last = start = preset = during = completed = leading = None
            continue
        active = intensive_flag(bytes.fromhex(row["payload_hex"]))
        if active is None:
            counts["invalid_flag_values"] += 1
            state = last = start = preset = during = completed = leading = None
            continue
        counts["on_reports" if active else "off_reports"] += 1
        if leading is not None and active != leading:
            state = last = start = preset = during = completed = None
        leading = None
        if last is not None and not all(
            0 < gap <= ROTATION_MS * 1000 for gap in _intervals(last, now)
        ):
            counts["flag_timing_breaks"] += 1
            state = start = preset = during = completed = None
        if not active and state is not False:
            off_since = now
        if state is False and active:
            counts["starts"] += 1
            before = _last_code(preset, now)
            candidate = before == "observed_30"
            observations.add("starts", (before,), (utc,))
            if completed is not None:
                labels, times = completed
                observations.add("next_starts", (*labels, before), (*times, utc))
            counts["starts_with_30min_candidate"] += int(candidate)
            if utc is not None:
                distinct["starts"].add(utc)
                if candidate:
                    distinct["starts_with_30min_candidate"].add(utc)
            # Keep the historical 30-minute counters specific to that preset.
            dated = (
                OBSERVED_MINUTES.get(before)
                if preset and preset[0]["index"] > max(split_signal, uncertain_preset)
                else None
            )
            start = _Run(last, now, before, dated)
            preset = during = completed = None
        elif state is True and not active:
            counts["stops"] += 1
            if start is not None:
                candidate = start.before == "observed_30"
                labels = (start.before, _last_code(during, now, after=start.first_on))
                times = (start.first_on["utc"], utc)
                completed = (labels, times)
                observations.add("complete_runs", labels, times)
                comparison = start.compare(last, now, split_signal, labels[1])
                fields = observations.fields["duration_comparisons"]
                observations.add(
                    "duration_comparisons", tuple(comparison[k] for k in fields), times
                )
                # Last ON - first ON through first OFF - preceding OFF.
                low = last["elapsed_us"] - start.first_on["elapsed_us"]
                high = now["elapsed_us"] - start.preceding_off["elapsed_us"]
                runs[candidate, low, high] += 1
                if candidate and None not in times:
                    distinct["complete_runs_with_30min_candidate"].add(times)
                start = during = None
        last, state = now, active


def audit(paths: list[Path], source: str = "passive") -> dict:
    """Summarize one-byte codes without packets, dates, identifiers or paths."""
    counts = dict.fromkeys(
        (
            "captures",
            "empty",
            "receive_gaps",
            "framing_breaks",
            "flag_timing_breaks",
            "invalid_flag_lengths",
            "invalid_flag_values",
            "bde_30min",
            "bde_unmapped",
            "on_reports",
            "off_reports",
            "starts",
            "stops",
            "starts_with_30min_candidate",
        ),
        0,
    )
    routes, runs = Counter(), Counter()
    observations = _PresetObservations()
    distinct = {
        "bde_30min": set(),
        "starts": set(),
        "starts_with_30min_candidate": set(),
        "complete_runs_with_30min_candidate": set(),
    }
    for path in paths:
        chunks = _chunks(path, source)
        if not chunks:
            counts["empty"] += 1
            continue
        counts["captures"] += 1
        for batch in _segments(chunks, counts, precise=True):
            _scan(batch, counts, routes, runs, distinct, observations)
    return {
        **counts,
        "distinct_utc": {key: len(times) for key, times in distinct.items()},
        "0195_by_route_dp_bytes": dict(sorted(routes.items())),
        "preset_observations": observations.export(),
        "duration_by_utc": observations.duration_by_utc(),
        "complete_runs": runs.total(),
        "runs": [
            {
                "preset_30min_candidate": known,
                "min_seconds": low / 1_000_000,
                "max_seconds": high / 1_000_000,
                "count": n,
            }
            for (known, low, high), n in sorted(runs.items())
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", choices=("passive", "event", "capture"), default="passive"
    )
    parser.add_argument("exports", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        report = audit(args.exports, args.source)
    except OSError, ValueError, KeyError, TypeError, OverflowError:
        parser.error("Cannot read the selected HA capture and timing data")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
