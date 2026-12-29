"""Eco telemetry cannot establish the choice stored in the BDE."""

from dataclasses import replace

import pytest

from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import COMFORT, ECO2, ECO3, frame
from tests.test_bde_window import _time
from tests.test_p2_boost_timing import FIRST, FOURTH, feed, run
from tests.test_p2_boost_timing import timing as timing


@pytest.mark.parametrize(
    "state",
    [
        COMFORT,
        replace(ECO2, controller=3),
        replace(ECO3, controller=2),
        replace(ECO3, level=4),
        replace(ECO3, boost=True),
        replace(ECO2, target=20.5),
        replace(ECO3, rpm=1700),
    ],
)
def test_regular_timing_alone_cannot_validate_an_eco_request(timing, state):
    run(timing, 0, FOURTH + 2, state)
    recent = timing.recent(_time(FOURTH + 1))
    assert recent["eco_level"]["action"] is None
    assert recent["peak_closed_slots"]["eco_level"] == {
        "from_request_2": 0,
        "from_request_3": 0,
    }


@pytest.mark.parametrize("position", [31, 76])
def test_valves_or_one_fan_contradict_eco_despite_matching_stage(timing, position):
    frames = cycle(ECO2)
    if position == 31:
        frames[31] = frame("224000", 0x6C, bytes(4))
    else:
        frames[76] = frame("224000", 0xD7, frames[76][8:12] + cycle(ECO3)[76][12:16])
    for i in range(FOURTH + 2):
        at = feed(timing, i, frames[i % 98])
    recent = timing.recent(at)
    assert recent["eco_level"]["action"] is None
    assert not any(recent["peak_closed_slots"]["eco_level"].values())


@pytest.mark.parametrize(("before", "after"), [(ECO2, ECO3), (ECO3, ECO2)])
def test_level_change_requires_a_new_complete_series(timing, before, after):
    run(timing, 0, FOURTH + 2, before)
    start = FOURTH + 2
    run(timing, start, start + 98, after)
    changed = timing.recent(_time(start + 97))
    assert changed["eco_level"]["consecutive_closed_slots"] == 0
    assert changed["peak_closed_slots"]["eco_level"][f"from_request_{after.level}"] == 0
    stop = start + 8 * 98
    run(timing, start + 98, stop, after)
    at = _time(stop - 1)
    recent = timing.recent(at)
    assert recent["eco_level"]["action"] == f"from_request_{after.level}"
    assert recent["peak_closed_slots"]["eco_level"][f"from_request_{before.level}"] == 4
    assert timing.recent(at + 0.351)["eco_level"]["action"] is None


def test_open_or_untimed_eco_slot_is_not_counted(timing):
    run(timing, 0, FIRST + 1, ECO2)
    assert timing.recent(_time(FIRST))["eco_level"]["status"] == "awaiting_close"
    run(timing, FIRST + 1, FOURTH + 2, ECO2, receipt=False)
    recent = timing.recent(_time(FOURTH + 1))
    assert recent["eco_level"]["action"] is None
    assert not any(recent["peak_closed_slots"]["eco_level"].values())
