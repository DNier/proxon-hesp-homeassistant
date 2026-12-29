"""Registry revocations must reach HA clock actions through confirmation."""

import asyncio
from datetime import timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components import button, switch
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import (
    CONF_AUTO_CLOCK_SYNC,
    CONF_RECONNECT_CLOCK_SYNC,
    DOMAIN,
)
from tests.test_auto_clock_sync import (
    BERLIN_SPRING,
    calendar_response,
    configured_switch,
    fire_time,
    turn,
)
from tests.test_p2_control_registry import regrant
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


async def stale_call(hass, entity_id, action):
    """Run an old call after the registry edit, before HA notifies the entity."""
    tasks = []

    def while_stale():
        tasks.append(hass.async_create_task(action(), eager_start=True))

    regrant(hass, entity_id, while_stale)
    with pytest.raises(HomeAssistantError, match="state_changed"):
        await tasks[0]
    await hass.async_block_till_done()


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("key", [CONF_AUTO_CLOCK_SYNC, CONF_RECONNECT_CLOCK_SYNC])
async def test_old_clock_switch_cannot_change_a_saved_choice(
    hass, gateway, key, enabled
):
    entry = gateway.entry
    sid = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{entry.unique_id}_{key}"
    )
    if enabled:
        await turn(hass, sid, "turn_on")
    saved = dict(entry.options)
    original = hass.data[switch.DATA_COMPONENT].get_entity(sid)
    await stale_call(
        hass, sid, original.async_turn_off if enabled else original.async_turn_on
    )
    assert entry.options == saved
    assert entry.runtime_data.clock.journal.record is None
    gateway.assert_silent()
    await turn(hass, sid, "turn_off" if enabled else "turn_on")
    assert entry.options[key] is not enabled


@pytest.mark.parametrize("stage", ["first_sample", "queued"])
async def test_clock_regrant_during_recovery_needs_a_new_outage(
    hass, gateway, monkeypatch, stage
):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    clock = gateway.entry.runtime_data.clock
    if stage == "first_sample":
        regrant(hass, gateway.switch)
        await gateway.receive(305)
    else:
        with monkeypatch.context() as patch:
            delayed = MagicMock()
            patch.setattr(clock, "_schedule", delayed)
            await gateway.receive(305)
            delayed.assert_called_once()
        regrant(hass, gateway.switch)
        clock._schedule(*delayed.call_args.args)
        await hass.async_block_till_done()
    gateway.assert_silent()
    assert clock.journal.record is None
    assert gateway.entry.options[CONF_RECONNECT_CLOCK_SYNC] is True
    await gateway.receive(310)
    gateway.assert_silent()


@pytest.mark.parametrize("direct", [True, False])
async def test_old_clock_button_cannot_start_a_new_attempt(
    hass, freezer, hass_admin_user, tmp_path, direct
):
    hass.config.config_dir = str(tmp_path)
    local = BERLIN_SPRING.astimezone(ZoneInfo("Europe/Berlin"))
    async with configured_switch(
        hass,
        freezer,
        start=BERLIN_SPRING,
        calendar=local - timedelta(hours=1),
        clock_entities=True,
    ) as (entry, _, streams):
        bid = er.async_get(hass).async_get_entity_id(
            "button", DOMAIN, f"{entry.unique_id}_clock_sync"
        )
        original = hass.data[button.DATA_COMPONENT].get_entity(bid)
        original.async_set_context(
            Context(user_id=hass_admin_user.id) if direct else Context()
        )
        reader, writer = streams[0]
        writer.write.side_effect = lambda frame: reader.feed_data(
            calendar_response(frame[8:12])
        )
        await stale_call(hass, bid, original.async_press)
        assert entry.runtime_data.clock.journal.record is None
        writer.write.assert_not_called()


def revoke_trigger(hass, monkeypatch, runtime, entity_id, regrant, when):
    registry = er.async_get(hass)

    def revoke():
        registry.async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
        if regrant:
            registry.async_update_entity(entity_id, disabled_by=None)

    async def hold_drain():
        await asyncio.sleep(0)
        assert runtime._clock_pending.result() is True
        revoke()

    if when == "echo":
        runtime.writer.drain.side_effect = hold_drain
        return
    reserve = runtime.clock.journal.reserve

    async def interrupted(*args):
        await reserve(*args)
        revoke()

    monkeypatch.setattr(runtime.clock.journal, "reserve", interrupted)


def assert_revoked(runtime, writer, source, when):
    sent = when == "echo"
    expected = "unconfirmed" if sent else "aborted"
    assert writer.write.call_count == int(sent)
    assert runtime.clock_bytes_attempted == (14 if sent else 0)
    assert runtime.clock_bytes_confirmed == 0
    assert runtime.clock_sync_status == expected
    assert runtime.clock.journal.record.status == expected
    assert runtime.clock.journal.record.source == source
    assert runtime.clock.journal.blocked is sent
    if sent:
        assert runtime.clock.last_observation["status"] == "unconfirmed"
        assert runtime.clock.current_difference is None
        assert runtime.clock.last_comparison["device_minus_ha_minutes"] != 0


@pytest.mark.parametrize("when", ["reserve", "echo"])
@pytest.mark.parametrize("source", ["dst", "initial", "manual", "scheduled_button"])
@pytest.mark.parametrize("regrant", [False, True])
async def test_clock_entity_revoked_during_sync(
    hass, freezer, hass_admin_user, monkeypatch, tmp_path, source, regrant, when
):
    hass.config.config_dir = str(tmp_path)
    local = BERLIN_SPRING.astimezone(ZoneInfo("Europe/Berlin"))
    start = BERLIN_SPRING - timedelta(seconds=10 if source == "dst" else 0)
    async with configured_switch(
        hass,
        freezer,
        start=start,
        calendar=local - timedelta(hours=1),
        enabled=source == "dst",
        clock_entities=True,
    ) as (entry, switch, streams):
        runtime = entry.runtime_data
        reader, writer = streams[0]
        writer.write.side_effect = lambda frame: reader.feed_data(
            calendar_response(frame[8:12])
        )
        button = er.async_get(hass).async_get_entity_id(
            "button", DOMAIN, f"{entry.unique_id}_clock_sync"
        )
        by_switch = source in ("dst", "initial")
        revoke_trigger(
            hass, monkeypatch, runtime, switch if by_switch else button, regrant, when
        )
        if source == "dst":
            await fire_time(hass, freezer, BERLIN_SPRING)
        elif source == "initial":
            await turn(hass, switch, "turn_on")
        else:
            context = (
                Context(user_id=hass_admin_user.id) if source == "manual" else Context()
            )
            error = "unconfirmed" if when == "echo" else "state_changed"
            with pytest.raises(HomeAssistantError, match=error):
                await hass.services.async_call(
                    "button",
                    "press",
                    {"entity_id": button},
                    blocking=True,
                    context=context,
                )
        assert_revoked(runtime, writer, source, when)
        assert entry.options[CONF_AUTO_CLOCK_SYNC] is by_switch


@pytest.mark.parametrize("when", ["reserve", "echo"])
@pytest.mark.parametrize("regrant", [False, True])
async def test_reconnect_entity_revoked_during_sync(
    hass, gateway, monkeypatch, regrant, when
):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    runtime = gateway.entry.runtime_data
    revoke_trigger(hass, monkeypatch, runtime, gateway.switch, regrant, when)
    await gateway.receive(305)
    assert_revoked(runtime, gateway.writers[-1], "reconnect", when)
    assert gateway.entry.options[CONF_RECONNECT_CLOCK_SYNC] is True


@pytest.mark.parametrize("use_button", [False, True])
async def test_manual_clock_independent_of_disabled_schedule(
    hass, freezer, hass_admin_user, tmp_path, use_button
):
    """A disabled schedule does not revoke a separate explicit request."""
    hass.config.config_dir = str(tmp_path)
    local = BERLIN_SPRING.astimezone(ZoneInfo("Europe/Berlin"))
    async with configured_switch(
        hass,
        freezer,
        start=BERLIN_SPRING,
        calendar=local - timedelta(hours=1),
        enabled=True,
        clock_entities=use_button,
    ) as (entry, switch, streams):
        runtime = entry.runtime_data
        reader, writer = streams[0]
        writer.write.side_effect = lambda frame: reader.feed_data(
            calendar_response(frame[8:12])
        )
        registry = er.async_get(hass)
        registry.async_update_entity(switch, disabled_by=er.RegistryEntryDisabler.USER)
        await hass.async_block_till_done()
        assert hass.states.get(switch) is None
        assert entry.options[CONF_AUTO_CLOCK_SYNC] is True
        with pytest.raises(HomeAssistantError, match="state_changed"):
            await runtime.sync_clock(source="dst")
        assert runtime.clock.journal.record is None
        writer.write.assert_not_called()
        if use_button:
            button = registry.async_get_entity_id(
                "button", DOMAIN, f"{entry.unique_id}_clock_sync"
            )
            renamed = "button.renamed_clock_sync"
            registry.async_update_entity(button, new_entity_id=renamed)
            await hass.async_block_till_done()
            await hass.services.async_call(
                "button",
                "press",
                {"entity_id": renamed},
                blocking=True,
                context=Context(user_id=hass_admin_user.id),
            )
        else:
            await runtime.sync_clock()
        writer.write.assert_called_once()
        assert runtime.clock.journal.record.source == "manual"
        assert runtime.clock_sync_status == "confirmed"
