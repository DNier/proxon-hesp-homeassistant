"""Regranting access must never resume an older P2 action."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.const import (
    CONF_AUTO_CLOCK_SYNC,
    CONF_RECONNECT_CLOCK_SYNC,
)
from tests.test_auto_clock_sync import BERLIN_SPRING, configured_switch, turn
from tests.test_bde_control_entities import GRANTS, REF, ids
from tests.test_bde_ha_boost_transitions import ACK, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import replay
from tests.test_bde_receiver_latency import prepare
from tests.test_bde_transaction import COMFORT, TRIGGER, reply
from tests.test_clock_button_automation import BEFORE
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


def revoke_and_restore(hass, entry, option):
    """HA replaces immutable mappings even if the net change is zero."""
    previous = entry.options
    update = hass.config_entries.async_update_entry
    assert previous[option] is True
    assert update(entry, options={**previous, option: False})
    assert update(entry, options=previous)
    assert entry.options == previous


@pytest.mark.parametrize("after_set", [False, True])
async def test_regrant_while_update_listeners_wait(hass, change, after_set):
    if after_set:
        await change.set_once()
    else:
        await prepare(change)
    entry = change.session.entry
    # Both listeners see the final granted state after an unrelated HA
    # configuration task releases the lock. The old action must still stop.
    async with change.session.runtime.config_update_lock:
        revoke_and_restore(hass, entry, GRANTS["boost"])
        await asyncio.sleep(0)
    await change.receive(100 + change.turn * 4.9, TRIGGER)
    assert change.writer.write.call_args_list == change.expected
    await change.rejected("cyclic_values" if after_set else None)


@pytest.mark.parametrize("field", ["reference", "endpoint"])
async def test_entry_changes_before_set(hass, change, field):
    at = await prepare(change)
    entry = change.session.entry
    update = hass.config_entries.async_update_entry
    async with change.session.runtime.config_update_lock:
        if field == "reference":
            revoke_and_restore(hass, entry, REF)
        else:
            original = entry.data
            assert update(entry, data={**original, "port": 4296})
            assert update(entry, data=original)
    await change.receive(at, TRIGGER)
    await change.rejected()


async def test_rename_alone_does_not_interrupt_a_command(hass, change):
    await prepare(change)
    assert hass.config_entries.async_update_entry(change.session.entry, title="Renamed")
    await change.rotation(change.after, change.command, ACK)
    await change.rotation(change.after, READ, reply(0x19A, change.after.boost))
    await change.confirmed()


async def test_regrant_while_reserving_panel_command(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        reserve = session.journal.reserve

        async def change_while_saving(*args):
            await reserve(*args)
            revoke_and_restore(hass, session.entry, GRANTS["boost"])

        monkeypatch.setattr(session.journal, "reserve", change_while_saving)
        async with asyncio.timeout(3):
            with pytest.raises(HomeAssistantError) as error:
                await hass.services.async_call(
                    "switch",
                    "turn_on",
                    {"entity_id": ids(hass)["boost"]},
                    blocking=True,
                )
        assert error.value.translation_key == "bde_control_aborted"
        assert session.journal.record.status == "aborted"
        assert not session.blocked
        writer.write.assert_not_called()


@pytest.mark.parametrize("source", ["manual", "dst"])
async def test_clock_regrant_during_reservation(hass, freezer, monkeypatch, source):
    async with configured_switch(
        hass, freezer, start=BERLIN_SPRING, calendar=BEFORE, enabled=True
    ) as (entry, _, streams):
        runtime = entry.runtime_data
        reserve = runtime.clock.journal.reserve

        async def change_while_saving(*args):
            await reserve(*args)
            option = REF if source == "manual" else CONF_AUTO_CLOCK_SYNC
            revoke_and_restore(hass, entry, option)

        monkeypatch.setattr(runtime.clock.journal, "reserve", change_while_saving)
        with pytest.raises(HomeAssistantError, match="state_changed"):
            await runtime.sync_clock(source=source)
        streams[0][1].write.assert_not_called()
        assert runtime.clock.journal.record.status == "aborted"


@pytest.mark.parametrize("when", ["waiting", "queued"])
async def test_regrant_does_not_restore_reconnect_window(
    hass, gateway, monkeypatch, when
):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    clock = gateway.entry.runtime_data.clock
    if when == "waiting":
        async with gateway.entry.runtime_data.config_update_lock:
            revoke_and_restore(hass, gateway.entry, CONF_RECONNECT_CLOCK_SYNC)
    else:
        schedule = clock._schedule

        def regrant_after_schedule(*args):
            schedule(*args)
            revoke_and_restore(hass, gateway.entry, CONF_RECONNECT_CLOCK_SYNC)

        monkeypatch.setattr(clock, "_schedule", regrant_after_schedule)

    await gateway.receive(305)
    await gateway.receive(310)
    gateway.assert_silent()
    assert clock.last_check["result"] == "state_changed"
    assert clock.journal.record is None
