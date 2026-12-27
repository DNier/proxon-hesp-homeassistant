"""Compare BDE mode replies, cyclic modes and candidate fields offline.

Each export stands alone. observed counts overlapping windows repeatedly.
distinct_windows counts different timed chunk lists, even without UTC.
distinct_utc counts exact UTC receipts (both endpoints for transitions),
excluding absent or ambiguous timestamps. A stable interval needs consecutive
matching 020A reports within one rotation and no conflicting direct mode.
Candidate changes are observations, never evidence of a stored permission.

transition_profiles lists each candidate in the last two complete sampling
rounds starting in the old mode and the first six in the new mode. A round
starts with 020A and ends just before the next 020A. The trace describes
wire order, not button times or a safe waiting period for a write.

Only --include-targets discloses temperature levels. In this mode
repeated_targets counts pairs of matching 0227 reports in consecutive
mode intervals. settled_target_changes requires two on each side. Compare
direct 0194 replies with both neighbouring targets in the same mode. No
observed temperature implies a writable range or an accepted command.

complete_rounds requires all four candidates, request and setpoint exactly
once between two matching mode reports. repeated_changes and repeated_returns
require two consecutive complete rounds per state, unchanged request, target
and all other flag bits. Fields changing together are listed together. Count
an edge only once, using the last round before and the first after the change.
"""

import argparse
import hashlib
import json
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from custom_components.proxon_hesp.hesp.decoder import (
    BDE_MODES,
    BDE_TARGET_KEY,
    MODES,
    Decoder,
)
from tools.audit_bde_boost import ROTATION_MS, _segments
from tools.audit_p2_clock import _chunks
from tools.frame_observations import frames
from tools.inventory_capture import inventory

MODE = "118000/0x020A/2"
DIRECT = "124000/0x0191/2"
TARGET = "118000/0x0227/4"
DIRECT_TARGET = "124000/0x0194/4"
FLAGS = "118000/0x01F8/4"
# Observed values only, see CONTROL_EVIDENCE.md and STATUS_EVIDENCE.md.
STATES = {
    "118007/0x0191/2": (0, 1, 3),
    "118000/0x03B6/4": (0, 1, 3),
    "118000/0x022C/2": (0, 1),
}
CONTEXT = {"118000/0x00E1/2": "fan_level", TARGET: "target_temperature"}
OTHER_FLAGS = "other_flags"
CANDIDATES = (*STATES, f"{FLAGS} bit11")
POINTS = {
    p.rsplit("/", 1)[0]: p
    for p in (MODE, DIRECT, DIRECT_TARGET, FLAGS, *STATES, *CONTEXT)
}
UNKNOWN = "unknown"


class Sample(NamedTuple):
    ms: int
    utc: int | None
    point: str
    value: str


def _within_rotation(first: Sample, last: Sample) -> bool:
    """Keep distinct millisecond slots and reject sub-ms overruns where known."""
    if not 0 < last.ms - first.ms <= ROTATION_MS:
        return False
    if first.utc is None or last.utc is None:
        return True
    return 0 < last.utc - first.utc <= ROTATION_MS * 1000


def _value(point, row):
    number = int.from_bytes(bytes.fromhex(row["payload_hex"]), "little")
    if point == MODE:
        return MODES.get(number, UNKNOWN)
    if point == DIRECT:
        return BDE_MODES.get(number, UNKNOWN)
    if point == FLAGS:
        return str((number >> 11) & 1) if number != 0xFFFFFFFF else UNKNOWN
    return str(number) if number in STATES[point] else UNKNOWN


class _Targets:
    """Compare only adjacent intervals with the same mode on all boundaries."""

    def __init__(self):
        self.right = None
        self.recent: deque[Sample] = deque(maxlen=4)
        self.after = []

    def observe(self, left, right, samples, add):
        targets = [i for i, sample in enumerate(samples) if sample.point == TARGET]
        if len(targets) != 1 or samples[targets[0]].value == UNKNOWN:
            self.recent.clear()
            return
        index = targets[0]
        target = samples[index]
        if self.right is not left or (
            self.recent and not _within_rotation(self.recent[-1], target)
        ):
            self.recent.clear()
        if self.recent:
            prev = self.recent[-1]
            for sample in (*self.after, *samples[:index]):
                if sample.point == DIRECT_TARGET:
                    if prev.ms < sample.ms < target.ms:
                        add(
                            "direct_between_targets",
                            f"{left.value} {prev.value}/{sample.value}/{target.value}",
                            prev.utc,
                            sample.utc,
                            target.utc,
                        )
                    else:
                        add("target_time_ambiguous", left.value, sample.utc)
            if prev.value == target.value:
                add(
                    "repeated_targets",
                    f"{left.value} {target.value}",
                    prev.utc,
                    target.utc,
                )
        self.recent.append(target)
        if len(self.recent) == 4:
            a, b, c, d = self.recent
            if a.value == b.value != c.value == d.value:
                add(
                    "settled_target_changes",
                    f"{left.value} {b.value}->{c.value}",
                    a.utc,
                    b.utc,
                    c.utc,
                    d.utc,
                )
        self.right = right
        self.after = [s for s in samples[index + 1 :] if s.point == DIRECT_TARGET]


@dataclass
class _Run:
    values: tuple[str, ...]
    first: tuple
    last: tuple
    rounds: int = 1


class _Series:
    """Keep mode transitions separate from changes within a stable mode."""

    def __init__(self, include_targets: bool):
        self.targets = _Targets() if include_targets else None
        self.runs = deque(maxlen=3)
        self.right = None
        self.last = {}
        self.profile = deque(maxlen=8)

    def _profile(self, left, right, current, add):
        """Include delayed changes even when the first reports look unchanged."""
        if self.profile:
            _, previous, last = self.profile[-1]
            if previous is not left or any(
                not _within_rotation(last[k], sample) for k, sample in current.items()
            ):
                self.profile.clear()
        self.profile.append((left, right, current))
        if (
            len(self.profile) < 8
            or self.profile[1][0].value == self.profile[2][0].value
        ):
            return
        before = self.profile[0][0].value
        after = right.value
        if any(
            start.value != (before if i < 2 else after)
            for i, (start, _, _) in enumerate(self.profile)
        ):
            return
        # Count overlapping exports only once when every receipt is dated.
        times = [right.utc]
        for start, _, fields in self.profile:
            times.append(start.utc)
            times.extend(s.utc for s in fields.values())
        for point in CANDIDATES:
            values = [fields[point].value for _, _, fields in self.profile]
            add(
                "transition_profiles",
                f"{before}->{after} {point} "
                f"{','.join(values[:2])} / {','.join(values[2:])}",
                *times,
            )

    def observe(self, left, right, samples, add):
        stable = left.value == right.value
        if self.targets is not None and stable:
            self.targets.observe(left, right, samples, add)
        fields = [s for s in samples if s.point not in (DIRECT, DIRECT_TARGET)]
        current = {s.point: s for s in fields}
        if (
            len(fields) != len(current)
            or current.keys() != {*CANDIDATES, *CONTEXT, OTHER_FLAGS}
            or any(s.value == UNKNOWN for s in fields)
        ):
            return
        self._profile(left, right, current, add)
        if not stable:
            return
        # A skipped or rejected interval cannot share this exact boundary.
        if (
            self.right is not left
            or any(not _within_rotation(self.last[s.point], s) for s in fields)
            or any(
                current[k].value != self.last[k].value for k in (*CONTEXT, OTHER_FLAGS)
            )
        ):
            self.runs.clear()
        self.right, self.last = right, current
        times = (left.utc, *(s.utc for s in fields), right.utc)
        add("complete_rounds", left.value, *times)
        values = tuple(current[k].value for k in CANDIDATES)
        if not self.runs or values != self.runs[-1].values:
            self.runs.append(_Run(values, times, times))
            return
        run = self.runs[-1]
        run.last = times
        run.rounds += 1
        if run.rounds != 2 or len(self.runs) < 2 or self.runs[-2].rounds < 2:
            return
        before = self.runs[-2]
        self._record(add, left.value, "repeated_changes", before, run)
        if (
            len(self.runs) == 3
            and self.runs[0].rounds >= 2
            and self.runs[0].values == values
        ):
            self._record(add, left.value, "repeated_returns", *self.runs)

    @staticmethod
    def _record(add, mode, group, *runs):
        changes = []
        for i, point in enumerate(CANDIDATES):
            values = [run.values[i] for run in runs]
            if values[0] != values[1]:
                changes.append(f"{point} {'->'.join(values)}")
        times = (*runs[0].last, *runs[-1].first)
        if len(runs) == 3:
            times += (*runs[1].first, *runs[1].last)
        add(group, f"{mode} {' + '.join(changes)}", *times)


def _compare(left, right, samples, previous, add, series):
    """Only compare adjacent observations with continuous mode coverage."""
    stable = left.value == right.value
    if not stable:
        add("mode_transitions", f"{left.value}->{right.value}", left.utc, right.utc)
    consistent = True
    for item in samples:
        if item.point == DIRECT:
            add(
                "direct_between_modes",
                f"{left.value}/{item.value}/{right.value}",
                item.utc,
            )
            if item.value != left.value:
                consistent = False
    if not consistent:
        return {}
    series.observe(left, right, samples, add)
    if not stable:
        return {}
    latest = {}
    for item in samples:
        if item.point not in CANDIDATES:
            continue
        key = f"{item.point} {left.value}"
        if item.value != UNKNOWN:
            add("stable_samples", f"{key} {item.value}", item.utc)
            old = latest.get(item.point, previous.get(item.point))
            if (
                old
                and old.value not in (UNKNOWN, item.value)
                and _within_rotation(old, item)
            ):
                add(
                    "stable_changes",
                    f"{key} {old.value}->{item.value}",
                    old.utc,
                    item.utc,
                )
        latest[item.point] = item
    return latest


def _scan(batch, counts, add, include_targets):
    report = inventory(batch, include_frame_observations=True)
    receipts = {}
    for chunk in batch:
        ms, utc = chunk["elapsed_ms"], chunk["utc"]
        if receipts.setdefault(ms, utc) != utc:
            receipts[ms] = None
    skipped = 0
    series = _Series(include_targets)
    left, samples, previous = None, [], {}
    for row in frames(report):
        if row["unparsed_bytes_before"] != skipped:
            counts["framing_breaks"] += 1
            skipped = row["unparsed_bytes_before"]
            left, samples, previous = None, [], {}
        identity = row["identity"]
        stamp = row["elapsed_ms"]
        utc = receipts[stamp]
        if row["header"] == "124000":
            add("bde_inventory", identity, utc)
        point = POINTS.get(identity.rsplit("/", 1)[0])
        if point is None:
            continue
        if point == DIRECT_TARGET:
            if not include_targets:
                continue
            value = Decoder._value(BDE_TARGET_KEY, bytes.fromhex(row["payload_hex"]))
            label = UNKNOWN if value is None else str(value)
            add("direct_targets", label, utc)
            if left is not None:
                samples.append(Sample(stamp, utc, point, label))
            continue
        if point in CONTEXT:
            if left is not None:
                value = None
                if point == identity:
                    value = Decoder._value(
                        CONTEXT[point], bytes.fromhex(row["payload_hex"])
                    )
                samples.append(
                    Sample(stamp, utc, point, UNKNOWN if value is None else str(value))
                )
            continue
        if point != identity:
            add("unexpected_length", identity, utc)
            left, samples, previous = None, [], {}
            continue
        value = _value(point, row)
        name = f"{point} bit11" if point == FLAGS else point
        item = Sample(stamp, utc, name, value)
        if point != MODE:
            if point == DIRECT:
                add("direct_modes", value, utc)
            elif value == UNKNOWN:
                add("unknown_candidates", name, utc)
            if left is not None:
                samples.append(item)
                if point == FLAGS:
                    flags = int.from_bytes(bytes.fromhex(row["payload_hex"]), "little")
                    samples.append(Sample(stamp, utc, OTHER_FLAGS, str(flags & ~0x800)))
            continue
        add("regular_modes", value, utc)
        if value == UNKNOWN:
            left, samples, previous = None, [], {}
            continue
        if left is not None:
            if _within_rotation(left, item):
                previous = _compare(left, item, samples, previous, add, series)
            else:
                counts["mode_timing_breaks"] += 1
                previous = {}
        left, samples = item, []


def audit(
    paths: list[Path], source: str = "passive", *, include_targets: bool = False
) -> dict:
    return audit_windows(
        (_chunks(path, source) for path in paths), include_targets=include_targets
    )


def audit_windows(
    captures: Iterable[list[dict]], *, include_targets: bool = False
) -> dict:
    """Summarize separate captures without paths, timestamps or raw payloads."""
    counts = dict.fromkeys(
        ("captures", "empty", "receive_gaps", "framing_breaks", "mode_timing_breaks"), 0
    )
    groups = (
        "bde_inventory",
        "direct_modes",
        "regular_modes",
        "mode_transitions",
        "transition_profiles",
        "direct_between_modes",
        "stable_samples",
        "stable_changes",
        "complete_rounds",
        "repeated_changes",
        "repeated_returns",
        "unexpected_length",
        "unknown_candidates",
    )
    if include_targets:
        groups += (
            "direct_targets",
            "repeated_targets",
            "settled_target_changes",
            "direct_between_targets",
            "target_time_ambiguous",
        )
    observed = {group: Counter() for group in groups}
    distinct = {group: defaultdict(set) for group in groups}
    windows = set()

    def add(group, key, *times):
        observed[group][key] += 1
        if None not in times:
            distinct[group][key].add(times)

    for chunks in captures:
        if not chunks:
            counts["empty"] += 1
            continue
        counts["captures"] += 1
        # Older event captures have relative times only. The same saved
        # event can accompany hundreds of different passive windows.
        windows.add(
            hashlib.sha256(json.dumps(chunks, sort_keys=True).encode()).digest()
        )
        for batch in _segments(chunks, counts):
            _scan(batch, counts, add, include_targets)
    return {
        **counts,
        "distinct_windows": len(windows),
        "observed": observed,
        "distinct_utc": {
            group: {key: len(times) for key, times in values.items()}
            for group, values in distinct.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--include-targets",
        action="store_true",
        help="Include temperature values from 0227 and 0194 in the local report",
    )
    parser.add_argument(
        "--source", choices=("passive", "event", "capture"), default="passive"
    )
    parser.add_argument("exports", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        report = audit(args.exports, args.source, include_targets=args.include_targets)
    except OSError, ValueError, KeyError, TypeError, OverflowError:
        parser.error("Cannot read the selected HA capture and timing data")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
