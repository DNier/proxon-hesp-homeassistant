"""Do not confirm an earlier mode's 0227 as the new Comfort target."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_result import _check
from tests.test_bde_temperature_ha import panel as panel
from tests.test_bde_transaction import COMFORT, COOLER, ECO3, frame, reply

COMFORT_MODE = COMFORT.telemetry()[2][1]
ECO_MODE = ECO3.telemetry()[2][1]
OLD_TARGET = COMFORT.telemetry()[1][1]
NEW_TARGET = COOLER.telemetry()[1][1]


@pytest.mark.parametrize("combined", [False, True])
async def test_return_to_comfort_waits_for_current_target(panel, combined):
    runtime = panel.session.runtime
    if combined:
        await panel.receive(102, ECO_MODE + OLD_TARGET + COMFORT_MODE)
    else:
        await panel.receive(101, ECO_MODE + OLD_TARGET)
        # 0227 is valid in Eco, but cannot carry over into Comfort.
        assert panel.state() == "21.0"
        await panel.receive(102, COMFORT_MODE)

    ctx = Context()
    with pytest.raises(HomeAssistantError):
        await runtime.async_bde_control("target", 21.0, context=ctx)
    with pytest.raises(HomeAssistantError):
        await _check(panel.hass, ctx, "target", "21.0")
    assert panel.state() == "unavailable"
    assert runtime.get("target_temperature").value == 21.0
    await panel.receive(103, reply(0x0194, 20.5))
    assert panel.state() == "unavailable"
    await panel.receive(104, NEW_TARGET)
    assert panel.state() == "20.5"
    ctx = Context()
    await runtime.async_bde_control("target", 20.5, context=ctx)
    assert (await _check(panel.hass, ctx, "target", "20.5"))["status"] == "unchanged"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("mode", [0, 1, 2, 4], ids=["off", "summer", "winter", "stove"])
async def test_old_0227_cannot_authorize_new_change(panel, monkeypatch, mode):
    session = panel.session
    reserve = AsyncMock(side_effect=AssertionError("unexpected journal write"))
    monkeypatch.setattr(session.journal, "reserve", reserve)
    await panel.receive(101, frame("118000", 0x020A, bytes([mode, 0])))
    await panel.receive(102, OLD_TARGET + COMFORT_MODE)
    with pytest.raises(HomeAssistantError) as error:
        await session.runtime.async_bde_control("target", 20.5)
    assert error.value.translation_key == "bde_control_unavailable"
    reserve.assert_not_called()
    panel.writer.write.assert_not_called()
    await panel.receive(103, OLD_TARGET)
    assert panel.state() == "21.0"


async def test_direct_mode_conflict_then_comfort_needs_new_0227(panel):
    await panel.receive(101, reply(0x0191, 2))
    await panel.receive(102, OLD_TARGET)
    await panel.receive(103, COMFORT_MODE)
    assert panel.state() == "unavailable"
    await panel.receive(104, NEW_TARGET)
    assert panel.state() == "20.5"
    panel.writer.write.assert_not_called()


async def test_same_batch_new_report_in_wire_order_can_restore_control(panel):
    await panel.receive(101, ECO_MODE + OLD_TARGET + COMFORT_MODE + NEW_TARGET)
    assert panel.state() == "20.5"
    await panel.set_value(20.5)
    assert panel.session.command_status() == ("unchanged", "target")
    await panel.receive(102, COMFORT_MODE)
    assert panel.state() == "20.5"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [
        frame("118000", 0x020A, b"\xff\xff"),
        frame("124000", 0x0191, b"\xff\xff"),
        reply(0x0191, 2),
        reply(0x0191, 2) + reply(0x0191, 3),
    ],
    ids=["invalid-cycle", "invalid-direct", "direct-eco", "direct-reversal"],
)
async def test_uncertain_mode_cannot_restore_an_old_0227(panel, invalid):
    await panel.receive(101, ECO_MODE + COMFORT_MODE)
    assert panel.state() == "unavailable"
    await panel.receive(102, invalid + OLD_TARGET)
    assert panel.state() == "unavailable"
    await panel.receive(103, COMFORT_MODE)
    assert panel.state() == "unavailable"
    await panel.receive(104, NEW_TARGET)
    assert panel.state() == "20.5"
    panel.writer.write.assert_not_called()


async def test_invalid_mode_between_eco_and_comfort_cannot_hide_transition(panel):
    bad = frame("118000", 0x020A, b"\xff\xff")
    await panel.receive(101, ECO_MODE + bad + OLD_TARGET + COMFORT_MODE)
    assert panel.state() == "unavailable"
    await panel.receive(102, reply(0x0194, 21.0))
    assert panel.state() == "unavailable"
    await panel.receive(103, OLD_TARGET)
    assert panel.state() == "21.0"
    panel.writer.write.assert_not_called()
