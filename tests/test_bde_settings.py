"""One real wire encoder/decoder round trip per new panel action."""

import struct
from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp.bde_settings import PanelChange
from custom_components.proxon_hesp.hesp.bde_transaction import FeedbackMismatch
from tests.test_bde_transaction import COMFORT, Trace, frame, query, reply
from tests.test_bde_transaction import slots as slots


def trace(key, requested, previous, *, retained=None):
    run = Trace.__new__(Trace)
    run.now = 100.0
    run.tx = PanelChange(
        key, requested, run.now, mode="comfort", previous=previous, retained=retained
    )
    return run


def flag(point, value):
    return frame("124000", point, bytes([value, 0]))


def test_central_setpoint_during_heating():
    run = trace("target", 22.5, 21.0)
    before = replace(COMFORT, rpm=4050.0)
    assert run.start(before) == query(0x194)
    run.answer(reply(0x194, 21.0))
    assert run.cycle(before) == frame("314000", 0x194, struct.pack("<f", 22.5))
    run.answer(frame("13c000", 0x194))
    assert run.cycle(replace(before, target=22.5)) == query(0x194)
    run.answer(reply(0x194, 22.5))
    assert run.tx.confirmed


@pytest.mark.parametrize("conflict", [True, False])
def test_combined_mode_compares_both_permissions_before_and_after_set(conflict):
    run = trace("mode", "eco_summer", "comfort", retained={})
    req = run.start(COMFORT)
    for dp, val in [(0x22A, 0), (0x23F, 1), (0x28F, 1), (0x191, 3)]:
        assert req == query(dp)
        run.answer(flag(dp, val))
        req = run.cycle(COMFORT)
    assert req == frame("314000", 0x191, b"\1\0")
    run.answer(frame("13c000", 0x191))
    for dp, val in [(0x191, 1), (0x22A, 0), (0x23F, 1), (0x28F, 1)]:
        assert run.cycle(replace(COMFORT, mode=1)) == query(dp)
        if conflict and dp == 0x28F:
            with pytest.raises(FeedbackMismatch):
                run.answer(flag(dp, 0))
            assert not run.tx.confirmed
            return
        run.answer(flag(dp, val))
    assert run.tx.confirmed and run.tx.choices == {"cooling": False, "ptc": True}


def test_cooling_does_not_change_heating():
    run = trace("cooling", False, True)

    class Cooling:
        def telemetry(self):
            return (
                *COMFORT.telemetry(),
                (4.1, frame("118000", 0x22C, bytes([not run.tx.write_attempted, 0]))),
            )

    state = Cooling()
    req = run.start(state)
    for dp, val in [(0x191, 3), (0x23F, 0), (0x28F, 0), (0x22A, 1)]:
        assert req == query(dp)
        run.answer(flag(dp, val))
        req = run.cycle(state)
    assert req == frame("314000", 0x22A, bytes(2))
    run.answer(frame("13c000", 0x22A))
    for dp in (0x22A, 0x23F, 0x28F):
        assert run.cycle(state) == query(dp)
        run.answer(flag(dp, 0))
    assert run.tx.confirmed and run.tx.choices == {"cooling": False, "ptc": False}
