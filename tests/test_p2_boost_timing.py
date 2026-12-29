"""The passive comparison never reserves a slot or treats old bytes as a live signal."""

import hashlib
import struct
from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_timing import BdeTiming
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import (
    BOOST,
    COMFORT,
    COOLER,
    ECO3,
    NEXT,
    TRIGGER,
    frame,
)
from tests.test_bde_window import _time


@pytest.fixture
def timing(monkeypatch):
    identity = b"".join(f[:-2] if f[0] == 0x10 else f[:8] for f in cycle(COMFORT))
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(identity).hexdigest())
    return BdeTiming()


def feed(
    timing, index, raw, *, wire=0, queue=0, local=0.001, finish=0.001, receipt=True
):
    delivery = _time(index) + wire
    at = delivery + queue
    timing.feed(
        raw,
        at,
        delivered_at=delivery if receipt else None,
        timer_active=True,
        wall_time=at,
    )
    if local is not None:
        timing.processed(local, finished_at=None if finish is None else at + finish)
    return at


def run(timing, first, stop, state=COMFORT, **kwargs):
    frames = cycle(state)
    for i in range(first, stop):
        at = feed(timing, i, frames[i % 98], **kwargs)
    return timing.recent(at)["boost"]


FIRST = 4 * 98
FOURTH = 7 * 98


@pytest.mark.parametrize("channel", [0, 1])
@pytest.mark.parametrize("invalid", [0, -1, 10001, float("nan"), float("inf")])
def test_positive_fan_feedback_is_separate_from_drive(timing, channel, invalid):
    stop = FOURTH + 74
    assert run(timing, 0, stop)["consecutive_closed_slots"] == 4
    speeds = [1740, 1760]
    speeds[channel] = invalid
    at = feed(timing, stop, frame("224000", 0xC9, struct.pack("<ff", *speeds)))
    recent = timing.recent(at)
    assert recent["boost"] == {
        "status": "mismatch",
        "mismatch_field": ("fan_supply_rpm", "fan_extract_rpm")[channel],
        "action": None,
        "consecutive_closed_slots": 0,
    }
    assert recent["peak_closed_slots"]["boost"]["turn_on"] == 4
    assert run(timing, stop + 1, stop + 99)["consecutive_closed_slots"] == 0


def test_no_fan_telemetry_never_counts_a_boost_window(timing, monkeypatch):
    frames = cycle(COMFORT)
    frames[74] = frame("224000", 0x304A, b"\0")
    # Even a complete synthetic signature cannot stand in for the missing 00C9.
    identity = b"".join(f[:-2] if f[0] == 0x10 else f[:8] for f in frames)
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(identity).hexdigest())
    for i in range(FOURTH + 2):
        at = feed(timing, i, frames[i % 98])
    assert timing.recent(at)["peak_closed_slots"]["boost"]["turn_on"] == 0


@pytest.mark.parametrize(
    ("state", "action"), [(COMFORT, "turn_on"), (BOOST, "turn_off")]
)
def test_comparison_counts_only_completed_gaps_and_expires(timing, state, action):
    pending = run(timing, 0, FIRST + 1, state)
    assert pending == dict(
        status="awaiting_close",
        action=None,
        mismatch_field=None,
        consecutive_closed_slots=0,
    )
    first = run(timing, FIRST + 1, FIRST + 2, state)
    assert first["consecutive_closed_slots"] == 1
    assert run(timing, FIRST + 2, FOURTH + 1, state)["consecutive_closed_slots"] == 3
    last = run(timing, FOURTH + 1, FOURTH + 2, state)
    assert last == dict(
        status="matched", action=action, mismatch_field=None, consecutive_closed_slots=4
    )
    last.clear()
    at = _time(FOURTH + 1)
    assert timing.recent(at + 0.35)["boost"]["consecutive_closed_slots"] == 4
    old = timing.recent(at + 0.350001)["boost"]
    assert old["status"] == "stale" and old["action"] is None
    assert not old["consecutive_closed_slots"]
    assert timing.diagnostics()["longest_fast_candidate_run"] == 4
    timing.interrupt()
    assert timing.recent(at + 0.4) is None


@pytest.mark.parametrize(
    ("position", "raw", "field"),
    [
        (31, frame("224000", 0x6C, b"\x25\x01\0\0"), "valves"),
        (34, cycle(replace(COMFORT, rpm=4500))[34], "rpm"),
        (53, cycle(COOLER)[53], "target"),
        (59, cycle(ECO3)[59], "mode"),
        (66, cycle(BOOST)[66], "stage"),
        (67, cycle(BOOST)[67], "boost"),
        (69, cycle(BOOST)[69], "level"),
        (76, frame("224000", 0xD7, struct.pack("<ff", 5200, 5199)), "drive"),
    ],
)
def test_one_conflicting_sample_clears_the_current_streak_immediately(
    timing, position, raw, field
):
    run(timing, 0, FOURTH + position)
    at = feed(timing, FOURTH + position, raw)
    assert timing.recent(at)["boost"] == dict(
        status="mismatch", action=None, mismatch_field=field, consecutive_closed_slots=0
    )
    assert timing.recent(at + 0.35)["boost"]["mismatch_field"] == field
    assert timing.recent(at + 0.350000001)["boost"] == dict(
        status="stale", action=None, mismatch_field=None, consecutive_closed_slots=0
    )
    result = run(timing, FOURTH + position + 1, FOURTH + 3 * 98 + 2)
    assert result["consecutive_closed_slots"] == 0
    assert timing.diagnostics()["longest_fast_candidate_run"] == 7


def test_reversal_requires_new_full_rotations_even_if_timing_is_unchanged(timing):
    assert run(timing, 0, FIRST + 2)["action"] == "turn_on"
    assert run(timing, FIRST + 2, FIRST + 98 * 4, BOOST)["action"] is None
    result = run(timing, FIRST + 98 * 4, FIRST + 98 * 4 + 2, BOOST)
    assert result["action"] == "turn_off"
    assert result["consecutive_closed_slots"] == 1
    recent = timing.recent(_time(FIRST + 98 * 4 + 1))
    assert recent["peak_closed_slots"]["boost"] == {"turn_on": 1, "turn_off": 1}


def test_peaks_keep_distinct_runs_separate_and_reset_with_series(timing):
    run(timing, 0, FOURTH + 2)
    at = feed(timing, FOURTH + 2, cycle(COMFORT)[2], receipt=False)
    recent = timing.recent(at)
    assert recent["boost"]["consecutive_closed_slots"] == 0
    assert recent["peak_closed_slots"]["boost"] == {"turn_on": 4, "turn_off": 0}
    recent["peak_closed_slots"]["boost"]["turn_on"] = 99
    stop = FOURTH + 98 * 6 + 2
    new_run = run(timing, FOURTH + 3, stop)
    assert 0 < new_run["consecutive_closed_slots"] < 4
    assert timing.recent(_time(stop - 1))["peak_closed_slots"]["boost"]["turn_on"] == 4
    # A wall-clock jump separates the comparison even with uninterrupted bytes.
    now = _time(stop)
    timing.feed(
        cycle(COMFORT)[2],
        now,
        delivered_at=now,
        timer_active=True,
        wall_time=now + 3600,
    )
    assert timing.recent(now)["peak_closed_slots"]["boost"]["turn_on"] == 0
    timing.interrupt()
    assert timing.recent(now) is None


def test_peak_clips_a_long_run_to_only_the_last_ten_minutes(timing):
    stop = FIRST + 130 * 98 + 2
    assert run(timing, 0, stop)["consecutive_closed_slots"] == 131
    last = _time(stop - 1)
    # At 4.9 s per cycle only 123 closures remain and the 123rd expires
    # exactly 600 seconds after its own closure.
    assert timing.recent(last)["peak_closed_slots"]["boost"]["turn_on"] == 123
    assert timing.recent(last + 2.2)["peak_closed_slots"]["boost"]["turn_on"] == 122
    assert timing.recent(last + 60) is None


@pytest.mark.parametrize(
    ("wire", "queue", "valid"),
    [
        (-0.008, 0, True),
        (0.015, 0, True),
        (-0.008001, 0.001, False),
        (0.015, 0.000001, False),
        (0, 0.016, False),
    ],
)
def test_passive_closing_boundary_is_required_on_both_clocks(
    timing, wire, queue, valid
):
    run(timing, 0, FOURTH + 1)
    at = feed(timing, FOURTH + 1, NEXT, wire=wire, queue=queue)
    actual = timing.recent(at)["boost"]
    assert actual["status"] == ("matched" if valid else "irregular_close")
    assert actual["consecutive_closed_slots"] == (4 if valid else 0)


@pytest.mark.parametrize(
    ("kwargs", "queue"),
    [
        ({"local": None}, 0),
        ({"finish": None}, 0),
        ({"local": 0.014}, 0),
        ({"finish": 0.014}, 0),
        ({"queue": 0.001, "finish": 0.013}, 0),
        ({}, 0.0015),
    ],
)
def test_both_local_budgets_need_current_evidence(timing, kwargs, queue):
    run(timing, 0, FOURTH - 1)
    feed(timing, FOURTH - 1, cycle(COMFORT)[-1], **kwargs)
    at = feed(timing, FOURTH, TRIGGER, queue=queue)
    assert timing.recent(at)["boost"]["status"] == "local_delay"
    # End-of-processing evidence is required for the lifetime counters too.
    counts = timing.diagnostics()
    assert counts["timing_candidates"] == 4
    assert counts["candidates_with_fast_processing"] == 3
    assert counts["longest_fast_candidate_run"] == 3
    result = run(timing, FOURTH + 1, FOURTH + 2)
    assert result["action"] is None and not result["consecutive_closed_slots"]


def test_history_with_no_transport_clock_cannot_supply_a_live_baseline(timing):
    result = run(timing, 0, FOURTH, receipt=False)
    assert result["status"] == "no_delivery"
    assert run(timing, FOURTH, FOURTH + 2)["action"] is None
    assert timing.diagnostics()["timing_candidates"] == 4


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (NEXT + cycle(COMFORT)[2], "non_single"),
        (NEXT[:3], "non_single"),
        (NEXT[:-1] + bytes([NEXT[-1] ^ 1]), "sequence_reset"),
        (TRIGGER, "sequence_reset"),
    ],
)
def test_bad_delivery_cannot_close_a_series(timing, data, reason):
    run(timing, 0, FOURTH + 1)
    assert timing.recent(_time(FOURTH) + 0.096)["boost"]["status"] == "stale"
    at = feed(timing, FOURTH + 1, data)
    result = timing.recent(at)["boost"]
    assert result["status"] == reason
    assert result["action"] is None and not result["consecutive_closed_slots"]


def test_partial_rotation_may_veto_but_never_confirm(timing):
    run(timing, 48, 76)
    feed(timing, 76, cycle(BOOST)[76])
    result = run(timing, 77, FIRST + 2)
    assert timing.diagnostics()["longest_fast_candidate_run"] == 1
    assert result["action"] is None and not result["consecutive_closed_slots"]


def test_delivery_queued_before_previous_dispatch_breaks_comparison(timing):
    run(timing, 0, FIRST + 3)
    frames = cycle(COMFORT)
    feed(timing, FIRST + 3, frames[3], queue=0.021)
    at = feed(timing, FIRST + 4, frames[4], queue=0.002)
    assert timing.recent(at)["boost"]["status"] == "sequence_reset"
    assert run(timing, FIRST + 5, FIRST + 98 + 2)["action"] is None
