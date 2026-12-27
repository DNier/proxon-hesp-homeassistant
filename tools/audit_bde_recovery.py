"""Replay HA event captures offline with original chunk boundaries and times.

Each file starts a new observer. Report aggregate counts without local paths,
device identifiers or raw contents. Overlapping exports are not independent.
"""

import argparse
import json
from datetime import datetime
from pathlib import Path
from statistics import median

from custom_components.proxon_hesp.hesp.bde_recovery import BdeRecovery
from custom_components.proxon_hesp.hesp.bde_timing import BdeTiming
from custom_components.proxon_hesp.hesp.bde_window import MIN_ISOLATED_RECEIVES


def replay(chunks: list[dict]) -> tuple[float | None, BdeTiming]:
    """Return time to first stable observation and isolated timing candidates."""
    first, timing, _ = _replay(chunks)
    return first, timing


def _replay(chunks: list[dict]) -> tuple[float | None, BdeTiming, bool]:
    observer = BdeRecovery()
    eco = BdeRecovery()
    choice_seen = False
    timing = BdeTiming()
    start = previous = first = None
    for chunk in chunks:
        stamp = datetime.fromisoformat(chunk["received_utc"])
        if stamp.tzinfo is None:
            raise ValueError("Missing timezone")
        if previous is not None and stamp < previous:
            raise ValueError("Unordered capture")
        previous = stamp
        if start is None:
            start = stamp
        # Subtract aware datetimes before converting to seconds. Epoch floats
        # can move an exact microsecond boundary outside the timing gate.
        now = (stamp - start).total_seconds()
        raw = bytes.fromhex(chunk["hex"])
        if first is None and observer.feed(raw, now) is not None:
            first = now
        # A recorded read time can only test one of the two runtime clocks.
        if not choice_seen and (sample := eco.feed(raw, now, reference_eco=True)):
            choice_seen = sample.stored_level is not None
        # A qualifying boundary alone cannot authorize a command. No writer,
        # socket, transaction, artificial delay or regenerated timestamp.
        timing.feed(raw, now)
    return first, timing, choice_seen


def audit(paths: list[Path]) -> dict:
    delays = []
    qualified = empty = longest = short = eco = 0
    counts = dict.fromkeys(
        (
            "complete_bundles",
            "frames_in_complete_bundles",
            "gaps_over_350ms",
            "bundles_after_gap",
            "isolated_triggers",
            "bundled_triggers",
            "bundled_triggers_after_gap",
        ),
        0,
    )
    largest = 0
    for path in paths:
        data = json.loads(path.read_bytes())["data"]
        chunks = data["event_capture"]["passive_capture"]["chunks"]
        if not isinstance(chunks, list):
            raise ValueError("Expected a list of chunks")
        if not chunks:
            empty += 1
            continue
        delay, timing, choice_seen = _replay(chunks)
        eco += int(choice_seen)
        if delay is not None:
            delays.append(delay)
        qualified += int(timing.candidates > 0)
        longest = max(longest, timing.longest)
        short += int(timing.longest < MIN_ISOLATED_RECEIVES)
        largest = max(largest, timing.largest_bundle)
        report = timing.diagnostics()
        for key in counts:
            counts[key] += report[key]
    return {
        "captures": len(paths) - empty,
        "empty": empty,
        "stable": len(delays),
        "with_stored_eco_sequence": eco,
        "median_seconds_to_stable": round(median(delays), 2) if delays else None,
        "with_timing_candidate": qualified,
        "longest_possible_isolated_run": longest,
        "required_isolated_run": MIN_ISOLATED_RECEIVES,
        "too_short_even_before_timing_checks": short,
        "largest_bundle_frames": largest,
        **counts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exports", type=Path, nargs="+")
    try:
        report = audit(parser.parse_args().exports)
    except OSError, ValueError, KeyError, TypeError, OverflowError:
        parser.error("Cannot read a timestamped HA event capture")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
