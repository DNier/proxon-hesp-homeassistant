"""Verify the central HA temperature control independently of panel and room units."""

import asyncio
import struct
from dataclasses import replace

import pytest
from homeassistant.const import CONF_UNIT_OF_MEASUREMENT
from homeassistant.core import Context, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from tests.test_bde_result import _check
from tests.test_bde_temperature_ha import ACK, READ, _cycle
from tests.test_bde_temperature_ha import panel as panel
from tests.test_bde_transaction import COMFORT, COOLER, NEXT, TRIGGER, frame, reply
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
    if point == 0x0227:
        assert panel.state() == "unavailable"
    else:
        assert panel.state() == "21.0"
        assert panel.hass.states.get(panel.entity).attributes["write_blocked"]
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


@pytest.mark.parametrize("unit_first", [False, True])
async def test_unit_edit_cannot_mask_regrant_inside_one_event(hass, panel, unit_first):
    registry = er.async_get(hass)

    def fahrenheit():
        registry.async_update_entity_options(
            panel.entity, "number", {CONF_UNIT_OF_MEASUREMENT: "°F"}
        )

    @callback
    def edit(_):
        if unit_first:
            fahrenheit()
        registry.async_update_entity(
            panel.entity, disabled_by=er.RegistryEntryDisabler.USER
        )
        registry.async_update_entity(panel.entity, disabled_by=None)
        if not unit_first:
            fahrenheit()

    async with panel.change(COMFORT, COOLER) as task:
        await panel.cycle(COMFORT, READ, reply(0x0194, 21.0))
        hass.bus.async_listen_once("test_proxon_regrant_target", edit)
        hass.bus.async_fire("test_proxon_regrant_target")
        await asyncio.sleep(0)
        assert float(panel.state()) == 69.8
        await panel.receive(100 + panel.turn * 4.9, TRIGGER)
        with pytest.raises(HomeAssistantError) as error:
            await task
        assert error.value.translation_key == "bde_control_aborted"
        assert panel.session.attempted == 0
        assert panel.writer.write.call_args_list == panel.expected


async def test_unit_edit_keeps_confirmed_native_value_for_next_action(hass, panel):
    context = Context()
    await panel.session.runtime.async_bde_control("target", 21.0, context=context)
    await configure_unit(hass, panel.entity, ("°F", "°F"))
    assert float(panel.state()) == 69.8
    result = await _check(hass, context, "target", "21.0")
    assert result["status"] == "unchanged" and result["value"] == "21.0"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "index",
    [31, 34, 51, 53, 66, 67, 69, 76],
    ids=["valves", "rpm", "room", "target", "stage", "boost", "level", "drives"],
)
@pytest.mark.parametrize("at", [129.999, 130.0])
async def test_matching_report_cannot_revive_expired_target_evidence(panel, index, at):
    # One prerequisite dates back to t=100. Refresh it without a timer tick
    # or other packet between expiry and the matching replacement.
    frames = _cycle(COMFORT)
    await panel.receive(124, b"".join(f for i, f in enumerate(frames) if i != index))
    runtime = panel.session.runtime
    ctx = Context()
    await runtime.async_bde_control("target", 21.0, context=ctx)
    await panel.receive(at, frames[index])
    assert panel.state() == "21.0"
    if at == 130:
        with pytest.raises(HomeAssistantError) as error:
            await _check(panel.hass, ctx, "target", "21.0")
        assert error.value.translation_key == "bde_result_missing"
        ctx = Context()
        await runtime.async_bde_control("target", 21.0, context=ctx)
    assert (await _check(panel.hass, ctx, "target", "21.0"))["status"] == "unchanged"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("pause", [26, 28])
async def test_expired_echo_revokes_only_continuation_after_confirmed_set(panel, pause):
    session = panel.session
    async with panel.change(COMFORT, COOLER) as task:
        ctx = session.command_context
        await panel.cycle(COMFORT, READ, reply(0x0194, 21.0))
        command = frame("314000", 0x0194, struct.pack("<f", 20.5))
        await panel.cycle(COOLER, command, ACK)
        # Stop just after the direct readback, before the next cyclic 0227.
        at = 100 + panel.turn * 4.9
        await panel.receive(at, TRIGGER)
        await panel.receive(at + 0.021, reply(0x0194, 20.5))
        await panel.receive(at + 0.080, NEXT)
        await task
    original = session.journal.record
    assert original.status == "confirmed"
    frames = _cycle(COOLER)
    await panel.receive(at + 20, b"".join(f for i, f in enumerate(frames) if i != 53))
    # The cyclic echo predates the confirmation by over two seconds.
    await panel.receive(at + pause, frames[53])
    assert panel.state() == "20.5"
    if pause == 28:
        with pytest.raises(HomeAssistantError) as error:
            await _check(panel.hass, ctx, "target", "20.5")
        assert error.value.translation_key == "bde_result_missing"
    else:
        assert (await _check(panel.hass, ctx, "target", "20.5"))[
            "status"
        ] == "confirmed"
    assert session.journal.record == original
    assert session.confirmed == session.attempted == 1
    assert panel.writer.write.call_count == 3
