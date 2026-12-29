"""An undecodable 020A cannot assign an intermediate 0227 to Comfort."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.const import STALE_SECONDS
from tests.test_bde_result import _check
from tests.test_bde_temperature_ha import _cycle
from tests.test_bde_temperature_ha import panel as panel
from tests.test_bde_transaction import COOLER, frame, reply
from tests.test_p2_target_context import COMFORT_MODE, NEW_TARGET, OLD_TARGET

BAD_MODE = frame("118000", 0x020A, b"\xff\xff")


@pytest.mark.parametrize("combined", [False, True])
@pytest.mark.parametrize(
    "sample", [b"", OLD_TARGET, NEW_TARGET], ids=["none", "same", "different"]
)
async def test_unknown_mode_cannot_assign_intermediate_target_to_comfort(
    panel, monkeypatch, combined, sample
):
    """Treat the sensor as telemetry until a post-Comfort value arrives."""
    if combined:
        await panel.receive(101, BAD_MODE + sample + COMFORT_MODE)
    else:
        await panel.receive(101, BAD_MODE)
        if sample:
            await panel.receive(102, sample)
        await panel.receive(103, COMFORT_MODE)

    session = panel.session
    current = 20.5 if sample == NEW_TARGET else 21.0
    assert session.runtime.get("target_temperature").value == current
    assert panel.state() == "unavailable"
    reserve = AsyncMock(side_effect=AssertionError("unexpected reservation"))
    monkeypatch.setattr(session.journal, "reserve", reserve)
    for value in (20.5, 21.0):
        ctx = Context()
        with pytest.raises(HomeAssistantError) as error:
            await session.runtime.async_bde_control("target", value, context=ctx)
        assert error.value.translation_key == "bde_control_unavailable"
        with pytest.raises(HomeAssistantError):
            await _check(panel.hass, ctx, "target", str(value))
    reserve.assert_not_called()
    await panel.receive(104, reply(0x0194, current))
    assert panel.state() == "unavailable"
    await panel.receive(105, sample or OLD_TARGET)
    assert panel.state() == str(current)
    await panel.set_value(current)
    assert session.command_status() == ("unchanged", "target")
    panel.writer.write.assert_not_called()


async def test_new_target_after_valid_mode_recovers_within_same_read(panel):
    await panel.receive(101, BAD_MODE + OLD_TARGET + COMFORT_MODE + NEW_TARGET)
    assert panel.state() == "20.5"
    await panel.set_value(20.5)
    assert panel.session.command_status() == ("unchanged", "target")
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("age", [29.999, 30.0, 30.001])
async def test_target_after_a_gap_needs_a_current_mode(panel, age):
    """0227 comes before 020A in the next complete rotation."""
    await panel.receive(100 + age, b"".join(_cycle(COOLER)))
    if age < STALE_SECONDS:
        assert panel.state() == "20.5"
    else:
        assert panel.state() == "unavailable"
        await panel.receive(131, NEW_TARGET)
        assert panel.state() == "20.5"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("age", [29.999, 30.0, 30.001])
async def test_stale_mode_cannot_revalidate_a_younger_target(panel, age):
    """The cached 0227 and room value can be younger than the last 020A."""
    without_mode = b"".join(frame for frame in _cycle(COOLER) if frame != COMFORT_MODE)
    await panel.receive(125, without_mode)
    assert panel.state() == "20.5"
    await panel.receive(100 + age, COMFORT_MODE)
    if age < STALE_SECONDS:
        assert panel.state() == "20.5"
    else:
        assert panel.state() == "unavailable"
        await panel.receive(131, NEW_TARGET)
        assert panel.state() == "20.5"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("age", [29.999, 30.0, 30.001])
async def test_expired_mode_breaks_the_old_target_continuation(panel, age):
    """New evidence can restore the number, never a broken automation step."""
    without_mode = b"".join(frame for frame in _cycle(COOLER) if frame != COMFORT_MODE)
    await panel.receive(125, without_mode)
    ctx = Context()
    runtime = panel.session.runtime
    await runtime.async_bde_control("target", 20.5, context=ctx)
    assert panel.session.command_status() == ("unchanged", "target")
    await panel.receive(100 + age, COMFORT_MODE + NEW_TARGET)
    assert panel.state() == "20.5"
    if age < STALE_SECONDS:
        assert (await _check(panel.hass, ctx, "target", "20.5"))[
            "status"
        ] == "unchanged"
    else:
        with pytest.raises(HomeAssistantError) as error:
            await _check(panel.hass, ctx, "target", "20.5")
        assert error.value.translation_key == "bde_result_missing"
        fresh = Context()
        await runtime.async_bde_control("target", 20.5, context=fresh)
        assert (await _check(panel.hass, fresh, "target", "20.5"))[
            "status"
        ] == "unchanged"
    panel.writer.write.assert_not_called()
