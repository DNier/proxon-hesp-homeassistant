"""Passive central target comparisons on synthetic P2 rotations."""

import hashlib

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_timing import BdeTiming
from tests.test_bde_temperature_ha import _cycle
from tests.test_bde_transaction import BOOST, COMFORT, COOLER, NEXT
from tests.test_bde_window import _time
from tests.test_p2_boost_timing import FIRST, FOURTH, feed


@pytest.fixture
def timing(monkeypatch):
    # Include 0226 in the synthetic rotation's header fingerprint.
    identity = b"".join(f[:-2] if f[0] == 0x10 else f[:8] for f in _cycle(COMFORT))
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(identity).hexdigest())
    return BdeTiming()


def run(timing, first, stop, state=COMFORT, *, room=21.25, receipt=True):
    frames = _cycle(state, room)
    for i in range(first, stop):
        at = feed(timing, i, frames[i % len(frames)], receipt=receipt)
    return timing.recent(at)


@pytest.mark.parametrize(
    ("state", "action", "boost"),
    [(COMFORT, "decrease", "turn_on"), (COOLER, "increase", None)],
)
@pytest.mark.parametrize("room", [20.5, 22.0])
def test_target_direction_comes_from_0227_only_after_close(
    timing, state, action, boost, room
):
    pending = run(timing, 0, FIRST + 1, state, room=room)["target"]
    assert pending["status"] == "awaiting_close" and pending["action"] is None
    result = run(timing, FIRST + 1, FOURTH + 2, state, room=room)
    assert result["target"] == {
        "status": "matched",
        "action": action,
        "mismatch_field": None,
        "consecutive_closed_slots": 4,
    }
    assert result["boost"]["action"] == boost
    assert result["peak_closed_slots"]["target"][action] == 4
    assert result["peak_closed_slots"]["boost"]["turn_on"] == (4 if boost else 0)
    last = _time(FOURTH + 1)
    assert timing.recent(last + 0.350)["target"]["action"] == action
    expired = timing.recent(last + 0.350001)["target"]
    assert expired["status"] == "stale"
    assert expired["action"] is None and not expired["consecutive_closed_slots"]


@pytest.mark.parametrize("position", [-1, 0, 1, 2])
@pytest.mark.parametrize("jump", [-1, 1])
def test_new_wall_series_cannot_inherit_a_pending_or_closed_slot(
    timing, position, jump
):
    """Keep the live monotonic gate separate from both diagnostic comparisons."""
    split = FOURTH + position
    before = run(timing, 0, split)
    frames = _cycle(COMFORT)

    def observe(start, stop):
        for i in range(start, stop):
            now = _time(i)
            timing.feed(
                frames[i % len(frames)],
                now,
                delivered_at=now,
                timer_active=True,
                wall_time=now + jump,
            )
            timing.processed(0.001, finished_at=now + 0.001)
        return timing.recent(now)

    after = observe(split, FOURTH + 3)
    assert before["series"] != after["series"]
    first_new = FOURTH + 4 * len(frames)
    pending = observe(FOURTH + 3, first_new + 1)
    closed = observe(first_new + 1, first_new + 2)
    for key, action in (("boost", "turn_on"), ("target", "decrease")):
        assert before[key]["consecutive_closed_slots"] >= 3
        for report in (after, pending):
            assert report[key]["action"] is None
            assert report[key]["consecutive_closed_slots"] == 0
            assert report["peak_closed_slots"][key][action] == 0
        assert pending[key]["status"] == "awaiting_close"
        assert closed[key]["consecutive_closed_slots"] == 1
        assert closed["peak_closed_slots"][key][action] == 1
    assert timing.diagnostics()["longest_fast_candidate_run"] == 8


@pytest.mark.parametrize("room", [20.49, 22.01, float("nan"), float("inf")])
def test_contradictory_0226_discards_only_the_target_history(timing, room):
    index = FOURTH + 51
    assert run(timing, 0, index)["target"]["action"] == "decrease"
    at = feed(timing, index, _cycle(COMFORT, room)[51])
    assert timing.recent(at)["target"] == {
        "status": "mismatch",
        "mismatch_field": "room",
        "action": None,
        "consecutive_closed_slots": 0,
    }
    # Boost requires no room measurement. Even a NaN must not break its series.
    report = run(timing, index + 1, FOURTH + 3 * 98 + 2)
    assert report["boost"]["consecutive_closed_slots"] == 7
    assert report["boost"]["action"] == "turn_on"
    assert report["target"]["action"] is None


def test_invalid_room_during_active_boost_still_matches_turn_off(timing):
    report = run(timing, 0, FOURTH + 2, BOOST, room=float("nan"))
    assert report["boost"]["action"] == "turn_off"
    assert report["boost"]["consecutive_closed_slots"] == 4
    assert report["target"]["action"] is None


def test_change_of_setpoint_requires_an_independent_series(timing):
    assert run(timing, 0, FIRST + 2)["target"]["action"] == "decrease"
    changed = run(timing, FIRST + 2, FIRST + 54, COOLER)["target"]
    assert changed["mismatch_field"] == "target" and changed["action"] is None
    next_start = FIRST + 4 * 98
    assert run(timing, FIRST + 54, next_start, COOLER)["target"]["action"] is None
    fresh = run(timing, next_start, next_start + 2, COOLER)["target"]
    assert fresh["action"] == "increase" and fresh["consecutive_closed_slots"] == 1


@pytest.mark.parametrize(
    ("raw", "receipt", "reason"),
    [
        (NEXT, False, "no_delivery"),
        (NEXT + _cycle(COMFORT)[2], True, "non_single"),
    ],
)
def test_missing_or_bundled_closing_delivery_revokes_target(
    timing, raw, receipt, reason
):
    assert run(timing, 0, FOURTH + 1)["target"]["consecutive_closed_slots"] == 3
    at = feed(timing, FOURTH + 1, raw, receipt=receipt)
    current = timing.recent(at)["target"]
    assert current["status"] == reason
    assert current["action"] is None and not current["consecutive_closed_slots"]


def test_historical_read_times_alone_never_establish_a_target(timing):
    report = run(timing, 0, FOURTH + 2, receipt=False)
    assert timing.diagnostics()["timing_candidates"] == 4
    assert report["target"]["status"] == "no_delivery"
    assert report["target"]["action"] is None
