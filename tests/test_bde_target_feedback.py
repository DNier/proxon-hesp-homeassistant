"""Verify the central HA temperature control independently of panel and room units."""

import asyncio
import struct
from dataclasses import replace

import pytest
from homeassistant.const import CONF_UNIT_OF_MEASUREMENT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from tests.test_bde_temperature_ha import ACK, READ
from tests.test_bde_temperature_ha import panel as panel
from tests.test_bde_transaction import COMFORT, COOLER, frame, reply
from tests.test_control_number_units import configure_unit


@pytest.mark.parametrize(("point", "value"), [(0x0226, 21.25), (0x0227, 21.0)])
async def test_target_never_uses_an_observation_from_the_future(panel, point, value):
    """Keep receiving, but suspend control if a prior sample is now in the future."""
    sample = frame("118000", point, struct.pack("<f", value))
    await panel.receive(101, sample)
    assert panel.state() == "21.0"
    await panel.receive(100.9, frame("224000", 0x006C, bytes.fromhex("25000000")))
    with pytest.raises(HomeAssistantError) as error:
        await panel.session.runtime.async_bde_control("target", 21.0)
    assert error.value.translation_key == "bde_control_unavailable"
    assert panel.state() == "unavailable"
    await panel.receive(102, sample)
    assert panel.state() == "21.0"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("unit", "displayed", "requested"), [("°F", 69.8, 68.9), ("K", 294.15, 293.65)]
)
async def test_display_unit_change_cannot_reinterpret_pending_target(
    hass, panel, unit, displayed, requested
):
    """The central setpoint is converted once. Room feedback remains distinct."""
    await configure_unit(hass, panel.entity, (unit, unit))
    assert float(panel.state()) == displayed
    with pytest.raises(HomeAssistantError):
        await panel.set_value(20.5)
    panel.writer.write.assert_not_called()
    async with panel.change(COMFORT, replace(COOLER, target=requested)) as task:
        await panel.cycle(COMFORT, READ, reply(0x0194, 21.0))
        er.async_get(hass).async_update_entity_options(
            panel.entity, "number", {CONF_UNIT_OF_MEASUREMENT: "°C"}
        )
        # Wait only for this registry update. The service is still running.
        await asyncio.sleep(0)
        attributes = hass.states.get(panel.entity).attributes
        assert attributes[CONF_UNIT_OF_MEASUREMENT] == "°C"
        assert panel.state() == "21.0"
        command = frame("314000", 0x0194, struct.pack("<f", 20.5))
        await panel.cycle(COOLER, command, ACK)
        assert not task.done()
        await panel.cycle(COOLER, READ, reply(0x0194, 20.5))
        await task
    assert panel.session.confirmed == panel.session.attempted == 1
    assert panel.state() == "20.5"
    assert panel.session.runtime.get("room_temperature").value == 21.25
    await configure_unit(hass, panel.entity, (unit, unit))
    assert float(panel.state()) == requested
    await panel.set_value(requested)
    assert panel.writer.write.call_args_list == panel.expected
