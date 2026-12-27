"""Audit intensive ventilation in local HA exports. No device access.

Windows are independent, so overlapping exports count repeatedly. Only
distinct_utc counts exact UTC receipts across exports, with runs keyed by
first ON and subsequent first OFF. Times belong to chunks completing frames.
A duration candidate is a recent panel observation. It does not establish
the selected timer or an automatic stop.
The runtime bounds bracket transitions between consecutive 01F8 reports.

preset_observations retains the last direct 0195 reply before a start
separately from the last reply during that run. Compare next_before only
with a new reading while OFF. Unconfirmed bytes have no assigned unit.
The distinct counts apply within each row. Overlapping windows can provide
different context for the same receipt, so never sum them across rows.
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from custom_components.proxon_hesp.hesp.decoder import intensive_flag
from tools.audit_p2_clock import _chunks, _timestamp
from tools.frame_observations import frames
from tools.inventory_capture import inventory

# Passive continuity follows the 01F8 rotation even during quiet receives.
# The active transaction's receive limit is independent of this audit.
ROTATION_MS = 6_500
PRESET_MS = 30_000


class _PresetObservations:
    """Keep only aggregated labels and private keys for exact deduplication."""

    fields = {
        "replies": ("phase", "code"),
        "starts": ("before",),
        "complete_runs": ("before", "last_during"),
        "next_starts": ("before", "last_during", "next_before"),
    }

    def __init__(self):
        self.counts = Counter()
        self.distinct = defaultdict(set)

    def add(self, group, labels, times):
        key = (group, labels)
        self.counts[key] += 1
        if None not in times:
            self.distinct[key].add(times)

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
    return "observed_30" if value == 30 else f"unconfirmed_{value}"


def _last_code(reply, end, *, after=None):
    if reply is None:
        return "missing"
    stamp, code = reply
    if stamp == end or stamp == after:
        return "ambiguous"
    if after is None and end - stamp >= PRESET_MS:
        return "missing"
    return code


def _segments(chunks, counts):
    """Break before framing, so a partial telegram cannot span a receive gap."""
    elapsed = "elapsed_ms" in chunks[0]
    start = previous = _timestamp(chunks[0], elapsed)
    batch = []
    for chunk in chunks:
        stamp = _timestamp(chunk, elapsed)
        if stamp < previous:
            raise ValueError("Unordered capture")
        if stamp - previous > ROTATION_MS * 1000:
            counts["receive_gaps"] += 1
            yield batch
            batch = []
        previous = stamp
        utc = stamp
        if elapsed:
            utc = _timestamp(chunk, False) if "received_utc" in chunk else None
        batch.append(
            {"elapsed_ms": (stamp - start) // 1000, "hex": chunk["hex"], "utc": utc}
        )
    yield batch


def _scan(batch, counts, routes, runs, distinct, observations):
    """Consume only checksum-checked frames in wire order, never mix routes."""
    report = inventory(batch, include_frame_observations=True)
    # Inventory reports whole milliseconds. Exclude ambiguous UTC matches.
    receipts = {}
    for chunk in batch:
        ms, utc = chunk["elapsed_ms"], chunk["utc"]
        if receipts.setdefault(ms, utc) != utc:
            receipts[ms] = None
    skipped = 0
    state = last = start = preset = during = completed = None
    for row in frames(report):
        now = row["elapsed_ms"]
        utc = receipts[now]
        if row["unparsed_bytes_before"] != skipped:
            counts["framing_breaks"] += 1
            skipped = row["unparsed_bytes_before"]
            state = last = start = preset = during = completed = None
        if row["dp"] == 0x0195:
            routes[row["identity"]] += 1
            if row["header"] == "124000":
                # Only one byte equal to 30 is supported by P2 evidence.
                code = _code(row["payload_hex"])
                known = code == "observed_30"
                counts["bde_30min" if known else "bde_unmapped"] += 1
                if known and utc is not None:
                    distinct["bde_30min"].add(utc)
                phase = "unassigned"
                if last is not None and now - last <= ROTATION_MS:
                    phase = "on" if state else "off"
                    if not state:
                        preset = (now, code)
                    elif start is not None:
                        during = (now, code)
                observations.add("replies", (phase, code), (utc,))
            continue
        if row["header"] != "118000" or row["dp"] != 0x01F8:
            continue
        if row["identity"] != "118000/0x01F8/4":
            # A checksum-valid but unusable flag can hide an intervening edge.
            counts["invalid_flag_lengths"] += 1
            state = last = start = preset = during = completed = None
            continue
        active = intensive_flag(bytes.fromhex(row["payload_hex"]))
        if active is None:
            counts["invalid_flag_values"] += 1
            state = last = start = preset = during = completed = None
            continue
        counts["on_reports" if active else "off_reports"] += 1
        if last is not None and not 0 < now - last <= ROTATION_MS:
            counts["flag_timing_breaks"] += 1
            state = start = preset = during = completed = None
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
            start = (last, now, before)
            preset = during = completed = None
        elif state is True and not active:
            counts["stops"] += 1
            if start is not None:
                last_off, first_on, before = start
                candidate = before == "observed_30"
                labels = (before, _last_code(during, now, after=first_on))
                times = (receipts[first_on], utc)
                completed = (labels, times)
                observations.add("complete_runs", labels, times)
                # Last ON - first ON through first OFF - preceding OFF.
                runs[candidate, last - first_on, now - last_off] += 1
                if candidate and receipts[first_on] is not None and utc is not None:
                    distinct["complete_runs_with_30min_candidate"].add(
                        (receipts[first_on], utc)
                    )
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
        for batch in _segments(chunks, counts):
            _scan(batch, counts, routes, runs, distinct, observations)
    return {
        **counts,
        "distinct_utc": {key: len(times) for key, times in distinct.items()},
        "0195_by_route_dp_bytes": dict(sorted(routes.items())),
        "preset_observations": observations.export(),
        "complete_runs": runs.total(),
        "runs": [
            {
                "preset_30min_candidate": known,
                "min_seconds": low / 1000,
                "max_seconds": high / 1000,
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
