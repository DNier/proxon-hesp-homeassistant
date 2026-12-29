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

With --include-status, status_order compares complete 006C words from
two preceding and four or six subsequent 020A intervals. status_spacing
checks 020A spacing, status_timed also requires separate 006C timestamps.
status_context checks the stopped reference independently of timing.
status_context_timed additionally checks all reference intervals. For
complete 2+6 reference changes, status_direct_order places the first
matching direct 0191 after the new 020A relative to the first return
of 006C to baseline in wire order, without attributing a sender. Stable
windows overlap and are not separate trials. Never infer a valve state or
permission.

direct_cooling counts only 124000/022A/2 words. cooling_between_reports
lists the mode and 118000/022C/2 before / direct reply / 118000/022C/2
after, including disagreements. Only complete, separately bracketed replies
qualify. direct_cooling_closed and cooling_with_reply_window additionally
require isolated, timely 02D9 → 022A → 02DF receives in the same capture.
The combined count requires this entire exchange to fit between the first
022C and the next 020A on both available clocks.
A zero in Eco winter does not imply a stored cooling permission.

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
from bisect import bisect_right
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import accumulate, pairwise
from pathlib import Path
from typing import NamedTuple

from custom_components.proxon_hesp.cooling_observation import (
    CoolingReplyWindow,
    CoolingSlot,
)
from custom_components.proxon_hesp.hesp.bde_feedback import (
    CONTROL_MODES,
    NORMAL_VALVES,
    operating_context,
)
from custom_components.proxon_hesp.hesp.bde_window import valid_cooling_timing
from custom_components.proxon_hesp.hesp.decoder import (
    BDE_COOLING_KEY,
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
DIRECT_COOLING = "124000/0x022A/2"
COOLING_REPORT = "118000/0x022C/2"
COOLING_SEQUENCE = (MODE, COOLING_REPORT, DIRECT_COOLING, MODE, COOLING_REPORT)
FLAGS = "118000/0x01F8/4"
# Observed values only, see CONTROL_EVIDENCE.md and STATUS_EVIDENCE.md.
STATES = {
    "118007/0x0191/2": (0, 1, 3),
    "118000/0x03B6/4": (0, 1, 3),
    COOLING_REPORT: (0, 1),
}
CONTEXT = {"118000/0x00E1/2": "fan_level", TARGET: "target_temperature"}
OTHER_FLAGS = "other_flags"
CANDIDATES = (*STATES, f"{FLAGS} bit11")
POINTS = {
    p.rsplit("/", 1)[0]: p
    for p in (MODE, DIRECT, DIRECT_TARGET, DIRECT_COOLING, FLAGS, *STATES, *CONTEXT)
}
UNKNOWN = "unknown"


class _ClosedReply(NamedTuple):
    elapsed: CoolingSlot
    utc: CoolingSlot | None = None

    def within(self, first: Sample, after: Sample) -> bool:
        if not self.elapsed.within(first.ms * 1_000_000, after.ms * 1_000_000):
            return False
        if self.utc is None:
            return True
        return (
            first.utc is not None
            and after.utc is not None
            and self.utc.within(first.utc * 1_000, after.utc * 1_000)
        )


class Sample(NamedTuple):
    ms: int
    utc: int | None
    point: str
    value: str
    closed: _ClosedReply | None = None
    split: bool = False


def _closed_reply(batch, index, dated) -> _ClosedReply | None:
    """Use actual read boundaries, never adjoining frames from the same read."""
    if not 0 < index < len(batch) - 1:
        return None
    blocks = batch[index - 1 : index + 2]
    clocks = [("elapsed_ms", 1_000_000)]
    if dated:
        clocks.append(("utc", 1_000))
    timings = []
    for key, scale in clocks:
        slot = CoolingReplyWindow()
        for block in blocks:
            if block[key] is None:
                return None
            answer = slot.feed(bytes.fromhex(block["hex"]), block[key] * scale)
        if answer is None:
            return None
        timings.append(answer)
    return _ClosedReply(*timings)


def _within_rotation(first: Sample, last: Sample) -> bool:
    """Keep distinct millisecond slots and reject sub-ms overruns where known."""
    if not 0 < last.ms - first.ms <= ROTATION_MS:
        return False
    if first.utc is None or last.utc is None:
        return True
    return 0 < last.utc - first.utc <= ROTATION_MS * 1000


_STATUS_POINTS = {
    "224000/0x006C": ("valves", 4),
    "224000/0x0208": ("stage", 4),
    "118000/0x01F8": ("boost", 4),
    "118000/0x00E1": ("level", 2),
    "224000/0x00D7": ("drive", 8),
    "224000/0x051C": ("rpm", 4),
    "118000/0x0227": ("target", 4),
}
_FIELD_ORDER = tuple(name for name, _ in _STATUS_POINTS.values())
_NORMAL = NORMAL_VALVES.hex()
_REFERENCE = (_NORMAL, _NORMAL, "65000000", "65000000", "45000000", _NORMAL)
_STOPPED = {
    key: raw.hex()
    for key, raw in operating_context("mode", "comfort").items()
    if key != "mode"
} | {"boost": "00000000"}  # Complete 01F8 word, not just the boost bit.


def _separate(samples):
    """Require whole frames and strictly increasing receipts on each clock."""
    return all(not sample.split for sample in samples) and all(
        (a.utc is None) == (b.utc is None) and _within_rotation(a, b)
        for a, b in pairwise(samples)
    )


class _StatusProfiles:
    """Compare an exact P2 sequence with same-mode controls in one segment."""

    def __init__(self):
        self.rounds = deque(maxlen=8)
        self.replies = deque(maxlen=8)
        self.first_reply = None
        self.start = None
        self.fields = {}

    def reset(self):
        self.rounds.clear()
        self.replies.clear()
        self.first_reply = None
        self.start = None
        self.fields.clear()

    def observe(self, row, ms, utc, split, add):
        point = row["identity"].rsplit("/", 1)[0]
        if point == MODE.rsplit("/", 1)[0]:
            value = _value(MODE, row) if row["identity"] == MODE else UNKNOWN
            if value not in CONTROL_MODES:
                self.reset()
                return
            end = Sample(ms, utc, MODE, value, split=split)
            if self.start is not None and "valves" in self.fields:
                self.rounds.append((self.start, self.fields))
                self.replies.append(self.first_reply)
                for length in (6, 8):
                    if len(self.rounds) >= length:
                        self._compare(tuple(self.rounds)[-length:], end, add)
            else:
                self.reset()
            self.start, self.fields = end, {}
            self.first_reply = None
            return
        if self.start is None:
            return
        if point == DIRECT.rsplit("/", 1)[0]:
            if row["identity"] != DIRECT or _value(DIRECT, row) != self.start.value:
                # Mark this context unusable without losing a real pair
                # of periodic 020A and 006C reports.
                self.fields["conflict"] = None
            elif self.first_reply is None:
                self.first_reply = ("valves" in self.fields, utc)
            return
        if point not in _STATUS_POINTS:
            return
        name, size = _STATUS_POINTS[point]
        if name in self.fields or row["payload_bytes"] != size:
            if name == "valves":
                self.reset()
            else:
                self.fields["conflict"] = None
            return
        self.fields[name] = Sample(ms, utc, name, row["payload_hex"], split=split)

    def _compare(self, rounds, end, add):
        modes = tuple(start for start, _ in rounds) + (end,)
        if modes[0].value != modes[1].value or any(
            item.value != end.value for item in modes[2:]
        ):
            return
        words = tuple(fields["valves"] for _, fields in rounds)
        values = tuple(item.value for item in words)
        if values == _REFERENCE + (_NORMAL,) * (len(rounds) - 6):
            pattern = "reference_change"
        elif all(value == _NORMAL for value in values):
            pattern = "baseline"
        else:
            pattern = "other"
        label = f"{modes[1].value}->{end.value} 2+{len(rounds) - 2} {pattern}"
        # Compare complete UTC anchors. Never join partial windows from
        # different exports or treat relative milliseconds as UTC evidence.
        times = tuple(item.utc for item in (*modes, *words))
        add("status_order", label, *times)
        spacing = _separate(modes)
        if spacing:
            add("status_spacing", label, *times)
        timed = (
            spacing
            and _separate(words)
            and all(
                _separate((modes[i], word, modes[i + 1]))
                for i, word in enumerate(words)
            )
        )
        if timed:
            add("status_timed", label, *times)
        if not all(
            tuple(fields) == _FIELD_ORDER
            and all(fields[key].value == value for key, value in _STOPPED.items())
            for _, fields in rounds
        ):
            return
        times += tuple(item.utc for _, fields in rounds for item in fields.values())
        add("status_context", label, *times)
        if (
            len(rounds) == 8
            and modes[1].value != end.value
            and pattern == "reference_change"
        ):
            # The fourth new 006C is the first return to 25 in this pattern.
            for i, reply in enumerate(self.replies):
                if i < 2 or reply is None:
                    continue
                follows_word, utc = reply
                side = "before" if i < 5 or (i == 5 and not follows_word) else "after"
                add("status_direct_order", f"{label} {side}", *times, utc)
                break
            else:
                add("status_direct_order", f"{label} absent", *times)
        if (
            timed
            and all(
                _separate((start, *fields.values(), modes[i + 1]))
                for i, (start, fields) in enumerate(rounds)
            )
            and all(
                _separate(tuple(fields[key] for _, fields in rounds))
                for key in _STOPPED
            )
        ):
            add("status_context_timed", label, *times)


def _value(point, row):
    payload = bytes.fromhex(row["payload_hex"])
    if point == DIRECT_COOLING:
        value = Decoder._value(BDE_COOLING_KEY, payload)
        return UNKNOWN if value is None else str(value)
    number = int.from_bytes(payload, "little")
    if point == MODE:
        return MODES.get(number, UNKNOWN)
    if point == DIRECT:
        return BDE_MODES.get(number, UNKNOWN)
    if point == FLAGS:
        return str((number >> 11) & 1) if number != 0xFFFFFFFF else UNKNOWN
    return str(number) if number in STATES[point] else UNKNOWN


def _cooling_sample(window, item, ambiguous, add):
    """Keep only uninterrupted mode/report pairs around a single direct reply."""
    if ambiguous or item.value == UNKNOWN:
        window.clear()
        return
    if item.point == DIRECT:
        mode = next((s.value for s in reversed(window) if s.point == MODE), None)
        if mode != item.value:
            window.clear()
        return
    window.append(item)
    if (
        item.point != COOLING_REPORT
        or tuple(s.point for s in window) != COOLING_SEQUENCE
    ):
        return
    before, first, reply, after, last = window
    times = tuple(s.utc for s in window)
    if (
        before.value == after.value
        and valid_cooling_timing((s.ms for s in window), units_per_second=1000)
        and (None in times or valid_cooling_timing(times, units_per_second=1_000_000))
    ):
        key = f"{before.value} {first.value}/{reply.value}/{last.value}"
        add("cooling_between_reports", key, *times)
        if reply.closed is not None and reply.closed.within(first, after):
            add("cooling_with_reply_window", key, *times)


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


def _scan(batch, counts, add, include_targets, include_status):
    report = inventory(batch, include_frame_observations=True)
    receipts = {}
    dated = False
    for chunk in batch:
        ms, utc = chunk["elapsed_ms"], chunk["utc"]
        dated |= utc is not None
        if receipts.setdefault(ms, utc) != utc:
            receipts[ms] = None
    # Inventory dates a frame at completion. Recover read boundaries as well
    # so a fragment can never qualify as a time-specific cooling comparison.
    ends = (
        list(accumulate(len(bytes.fromhex(c["hex"])) for c in batch))
        if include_status or DIRECT_COOLING in report["groups"]
        else []
    )
    cooling = deque(maxlen=len(COOLING_SEQUENCE))
    parsed = skipped = 0
    series = _Series(include_targets)
    status = _StatusProfiles() if include_status else None
    left, samples, previous = None, [], {}
    for row in frames(report):
        if row["unparsed_bytes_before"] != skipped:
            counts["framing_breaks"] += 1
            skipped = row["unparsed_bytes_before"]
            cooling.clear()
            if status is not None:
                status.reset()
            left, samples, previous = None, [], {}
        start = parsed + skipped
        parsed += row["payload_bytes"] + 10
        identity = row["identity"]
        stamp = row["elapsed_ms"]
        utc = receipts[stamp]
        if status is not None:
            # Multiple actual reads can fall within one elapsed millisecond.
            # Retain exact UTC for order, exclude fragments from timing.
            index = bisect_right(ends, parsed + skipped - 1)
            split = index > 0 and start < ends[index - 1]
            status.observe(row, stamp, batch[index]["utc"], split, add)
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
            cooling.clear()
            if point != DIRECT_COOLING:
                left, samples, previous = None, [], {}
            continue
        value = _value(point, row)
        name = f"{point} bit11" if point == FLAGS else point
        item = Sample(stamp, utc, name, value)
        if DIRECT_COOLING in report["groups"] and point in (
            MODE,
            DIRECT,
            DIRECT_COOLING,
            COOLING_REPORT,
        ):
            index = bisect_right(ends, start)
            split = parsed + skipped > ends[index]
            if (
                point == DIRECT_COOLING
                and value != UNKNOWN
                and not split
                and (not dated or utc is not None)
                and (slot := _closed_reply(batch, index, dated)) is not None
            ):
                item = item._replace(closed=slot)
                add("direct_cooling_closed", value, utc)
            # For dated captures an ambiguous millisecond cannot silently
            # discard the finer UTC timing of the rest of the comparison.
            _cooling_sample(cooling, item, split or (dated and utc is None), add)
        if point == DIRECT_COOLING:
            add("direct_cooling", value, utc)
            continue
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
    paths: list[Path],
    source: str = "passive",
    *,
    include_targets: bool = False,
    include_status: bool = False,
) -> dict:
    return audit_windows(
        (_chunks(path, source) for path in paths),
        include_targets=include_targets,
        include_status=include_status,
    )


def audit_windows(
    captures: Iterable[list[dict]],
    *,
    include_targets: bool = False,
    include_status: bool = False,
) -> dict:
    """Summarize separate captures without paths, timestamps or raw payloads."""
    counts = dict.fromkeys(
        ("captures", "empty", "receive_gaps", "framing_breaks", "mode_timing_breaks"), 0
    )
    groups = (
        "bde_inventory",
        "direct_modes",
        "direct_cooling",
        "direct_cooling_closed",
        "cooling_between_reports",
        "cooling_with_reply_window",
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
    if include_status:
        groups += (
            "status_order",
            "status_spacing",
            "status_timed",
            "status_context",
            "status_context_timed",
            "status_direct_order",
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
            _scan(batch, counts, add, include_targets, include_status)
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
        "--include-status",
        action="store_true",
        help="Compare 006C across Comfort and Eco Winter transitions and controls",
    )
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
        report = audit(
            args.exports,
            args.source,
            include_targets=args.include_targets,
            include_status=args.include_status,
        )
    except OSError, ValueError, KeyError, TypeError, OverflowError:
        parser.error("Cannot read the selected HA capture and timing data")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
