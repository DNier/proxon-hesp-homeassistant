"""Review one saved 45-second get_p2_receive_timing response offline.

The result describes a past observation only. It cannot authorize a command,
identify a panel, verify the duration preset or predict another window.
"""

import argparse
import json
from pathlib import Path

from tools.verify_bde_boost import Incomplete, _check, _counter, _unique

_DIRECTIONS = ("turn_on", "turn_off")
_DURATION_S = 45
_MIN_STREAM_MS = 16000
_MIN_ROTATION_MS = 4750
_MISSED = (
    "no_empty_sample",
    "invalid_order",
    "late_at_delivery",
    "late_at_dispatch",
    "late_at_check",
)
_FIELDS = {
    "mode",
    "target",
    "boost",
    "level",
    "stage",
    "rpm",
    "valves",
    "drive",
    "fan_supply_rpm",
    "fan_extract_rpm",
}
_STATUSES = {
    "matched",
    "awaiting_close",
    "timing",
    "local_delay",
    "stale",
    "incomplete",
    "irregular_close",
    "collecting",
    "mismatch",
    "sequence_reset",
    "no_delivery",
    "non_single",
}


def _tail(row):
    status, field, action = row["status"], row["mismatch_field"], row["action"]
    count = _counter(row["consecutive_closed_slots"])
    _check(status in _STATUSES, "status")
    _check(field in _FIELDS if status == "mismatch" else field is None, "field")
    _check(action in _DIRECTIONS if count else action is None, "direction")
    if status != "awaiting_close":
        _check((status == "matched") == bool(count), "closed_slots")
    return count


def _summary(row):
    # Only emit validated fixed labels and counts. Never echo the source export.
    return {
        key: row[key]
        for key in ("status", "mismatch_field", "action", "consecutive_closed_slots")
    }


def _fits_observation(peaks, tail, available):
    """Lower bounds for one comparison, independent of the other clock."""
    closed = elapsed_ms = 0
    for action in _DIRECTIONS:
        peak = peaks[action]
        if not peak:
            continue
        # ActionTiming resets its baseline when the direction changes.
        elapsed_ms += _MIN_STREAM_MS + (peak - 1) * _MIN_ROTATION_MS
        closed += peak
        # A shorter positive tail cannot overlap the earlier peak. Even a
        # single missed slot separates the runs by two trigger intervals.
        if (
            tail["action"] == action
            and (count := tail["consecutive_closed_slots"]) < peak
        ):
            elapsed_ms += (count + 1) * _MIN_ROTATION_MS
            closed += count
    return elapsed_ms <= _DURATION_S * 1000 and closed <= available


def review(response):
    """Recompute the endpoint independently of peaks and of the recent snapshot."""
    _check(response["connected"] is True, "disconnected")
    _check(response["interrupted_by_control"] is False, "control_interruption")
    _check(response["interrupted_by_clock"] is False, "clock_interruption")
    observation = response["readiness"]
    _check("boost_sequence" in observation, "missing_sequence")
    sequence = observation["boost_sequence"]
    _check(_counter(sequence["seconds"]) == _DURATION_S, "duration")
    end = sequence["at_end"]
    delivery, empty = end["from_delivery"], end["from_empty"]
    n, m = _tail(delivery), _tail(empty)
    _check(m <= n and (not m or empty["action"] == delivery["action"]), "end_counts")
    # The stricter comparison can miss a trigger, but it cannot count a
    # different closure or see a different operating state on the same frame.
    _check(
        (delivery["status"], delivery["mismatch_field"])
        == (empty["status"], empty["mismatch_field"])
        or (
            delivery["status"]
            in ("matched", "awaiting_close", "irregular_close", "stale")
            and empty["status"] == "local_delay"
        ),
        "end_status",
    )
    peaks = {}
    for action in _DIRECTIONS:
        outer = _counter(sequence["from_delivery"][action])
        inner = _counter(sequence["from_empty"][action])
        _check(inner <= outer, "peak_order")
        if action == delivery["action"]:
            _check(n <= outer and m <= inner, "peak_below_end")
        peaks[action] = [outer, inner]
    fast = _counter(response["timing"]["candidates_with_fast_processing"])
    lead = observation["lead"]
    missed = {key: _counter(lead[key]) for key in _MISSED}
    pairs = _counter(lead["pairs"])
    within = _counter(lead["within_budget"])
    candidates = _counter(lead["fast_candidates"])
    paired = _counter(lead["fast_within_budget"])
    _check(
        _fits_observation(sequence["from_delivery"], delivery, fast)
        and _fits_observation(sequence["from_empty"], empty, paired)
        and pairs <= _counter(lead["requests"])
        and within + sum(missed.values()) == pairs
        and paired <= candidates <= min(fast, pairs)
        and paired <= within
        and candidates - paired <= pairs - within,
        "timing_counts",
    )
    direction = (
        empty["action"]
        if m >= 4 and empty["status"] == delivery["status"] == "matched"
        else None
    )
    _check(end["four_closed_for"] == direction, "end_marker")
    recent = response["recent"]
    _check(recent is not None, "missing_recent")
    current = recent["boost"]
    now = _tail(current)
    _check(now <= fast, "recent_count")
    if not direction:
        outcome = "no_closed_sequence_at_end"
    elif current["status"] != "matched" or current["action"] != direction or now < 4:
        outcome = "recent_does_not_confirm"
    elif direction == "turn_off":
        outcome = "switch_off_baseline_only"
    else:
        outcome = "switch_on_baseline_observed"
    return {
        "observation": outcome,
        "peaks_delivery_empty": peaks,
        "missed_pairs": missed,
        "from_delivery": _summary(delivery),
        "from_empty": _summary(empty),
        "recent": _summary(current),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("response", type=Path)
    path = parser.parse_args(argv).response
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2**20:
            raise ValueError
        result = review(json.loads(path.read_bytes(), object_pairs_hook=_unique))
    except Incomplete as exc:
        print("incomplete", str(exc))
        return 1
    except OSError, KeyError, TypeError, RecursionError, ValueError:
        print("invalid_response")
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["observation"] == "switch_on_baseline_observed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
