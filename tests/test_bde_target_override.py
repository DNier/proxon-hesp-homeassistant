"""Follow a central setpoint change through a later BDE override on one HA link."""

import asyncio
import struct
from dataclasses import replace

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from tests.test_bde_control_entities import command_state
from tests.test_bde_result import _check
from tests.test_bde_temperature_ha import ACK, READ
from tests.test_bde_temperature_ha import panel as panel
from tests.test_bde_transaction import COMFORT, COOLER, TRIGGER, frame, reply


async def _change_and_echo(panel, before, after):
    await panel.cycle(before, READ, reply(0x0194, before.target))
    command = frame("314000", 0x0194, struct.pack("<f", after.target))
    await panel.cycle(after, command, ACK)
    assert panel.state() == str(after.target)
    assert command_state(panel.hass) == ("confirming", "target")
    context = panel.session.command_context
    assert context is not None
    return context


@pytest.mark.parametrize(
    ("before", "after", "manual", "control"),
    [
        (COMFORT, COOLER, COMFORT, "21.0"),
        (COOLER, COMFORT, COOLER, "20.5"),
        (COMFORT, COOLER, replace(COMFORT, target=22.0), "22.0"),
    ],
    ids=["return-to-21", "return-to-20.5", "new-target-22"],
)
async def test_manual_override_at_readback_resolves_passively_on_same_link(
    panel, before, after, manual, control
):
    """0194 vetoes the echo. Three new 0227 cycles restore the panel value."""
    await panel.cycle(before)
    session = panel.session
    sensor = er.async_get(panel.hass).async_get_entity_id(
        "sensor", DOMAIN, f"{session.entry.unique_id}_target_temperature"
    )
    async with panel.change(before, after) as task:
        context = await _change_and_echo(panel, before, after)
        await panel.cycle(manual, READ, reply(0x0194, manual.target))
        with pytest.raises(HomeAssistantError) as error:
            await task
    assert error.value.translation_key == "bde_control_unconfirmed"
    original = session.journal.record
    assert original.status == "unconfirmed" and original.conflict == "target"
    assert original.missing_confirmation == "readback"
    assert panel.hass.states.is_state(sensor, str(manual.target))
    for _ in range(3):
        await panel.cycle(manual)
        assert session.blocked and panel.state() == control
        assert panel.hass.states.get(panel.entity).attributes["write_blocked"]
    await panel.receive(100 + panel.turn * 4.9, TRIGGER)
    await panel.hass.async_block_till_done()
    assert not session.blocked and panel.state() == control
    assert panel.hass.states.is_state(sensor, str(manual.target))
    assert command_state(panel.hass) == ("reconciled", "target")
    assert session.journal.record == replace(
        original, resolution="passive", observed=manual.target
    )
    assert session.attempted == 1 and session.confirmed == 0
    with pytest.raises(HomeAssistantError) as error:
        await _check(panel.hass, context, "target", str(after.target))
    assert error.value.translation_key == "bde_result_missing"
    assert panel.writer.write.call_args_list == panel.expected


@pytest.mark.parametrize(("before", "after"), [(COMFORT, COOLER), (COOLER, COMFORT)])
@pytest.mark.parametrize("override", [True, False], ids=["manual-return", "unchanged"])
async def test_panel_override_while_recording_success_stops_next_step(
    panel, monkeypatch, before, after, override
):
    """A later panel change supersedes the result even if the target returns."""
    await panel.cycle(before)
    session = panel.session
    saving = asyncio.Event()
    release = asyncio.Event()
    finish = session.journal.finish

    async def hold(*args, **kwargs):
        saving.set()
        await release.wait()
        await finish(*args, **kwargs)

    monkeypatch.setattr(session.journal, "finish", hold)
    async with panel.change(before, after) as task:
        context = await _change_and_echo(panel, before, after)
        # 0194 and its closing boundary arrive before the next cyclic 0227.
        next_target = before if override else after
        await panel.cycle(next_target, READ, reply(0x0194, after.target))
        assert saving.is_set() and not task.done()
        assert panel.state() == str(next_target.target)
        await panel.cycle(after)
        release.set()
        await task
    assert panel.state() == str(after.target)
    assert session.journal.record.status == "confirmed"
    assert session.attempted == session.confirmed == 1
    if override:
        with pytest.raises(HomeAssistantError) as error:
            await _check(panel.hass, context, "target", str(after.target))
        assert error.value.translation_key == "bde_result_missing"
    else:
        result = await _check(panel.hass, context, "target", str(after.target))
        assert result["status"] == "confirmed"
    assert panel.writer.write.call_args_list == panel.expected
