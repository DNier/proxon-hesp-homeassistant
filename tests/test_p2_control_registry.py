"""Revoke the actual P2 entity while the next delivery is already queued."""

import asyncio
from unittest.mock import call

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.components import select
from homeassistant.core import Context, callback
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er

from tests.test_bde_control_entities import ids
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ, BoostChange
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import replay
from tests.test_bde_receiver_latency import prepare
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import BOOST, COMFORT, NEXT, TRIGGER, reply


def retire(registry, entity, operation):
    if operation == "remove":
        registry.async_remove(entity)
    else:
        registry.async_update_entity(entity, disabled_by=er.RegistryEntryDisabler.USER)
        if operation == "restore":
            registry.async_update_entity(entity, disabled_by=None)


@pytest.mark.parametrize("operation", ["disable", "restore", "remove"])
@pytest.mark.parametrize("step", ["preset", "set", "readback"])
async def test_registry_change_at_next_trigger(
    hass, monkeypatch, change, step, operation
):
    session = change.session
    if step != "preset":
        await change.rotation(change.before, PRESET, reply(0x195, 30))
        await change.rotation(change.before, READ, reply(0x19A, change.before.boost))
    if step == "readback":
        await change.rotation(change.lagging, change.command, ACK)
    registry = er.async_get(hass)
    feed = session.feed

    def received(*args, **kwargs):
        # Retire the control in the same event-loop turn as the next 02D9.
        # Allow no separate scheduling step to complete the revocation.
        retire(registry, change.entity, operation)
        feed(*args, **kwargs)

    monkeypatch.setattr(session, "feed", received)
    await change.receive(100 + change.turn * 4.9, TRIGGER)
    assert change.writer.write.call_args_list == change.expected
    # After SET the controller still lags. The last cyclic values are
    # missing even though HA has already received the acknowledgement.
    await change.rejected("cyclic_values" if step == "readback" else None)


async def test_regrant_cannot_revalidate_a_previous_noop(hass, panel):
    context = Context()
    await _select_mode(hass, context)
    session = panel.session
    assert session.command_status() == ("unchanged", "mode")
    retire(er.async_get(hass), ids(hass)["mode"], "restore")
    assert session.consume_result(context, "mode", "eco_winter") is None
    panel.writer.write.assert_not_called()


def regrant(hass, control, before_listeners=None):
    """Consecutive edits inside one HA event can precede both listeners."""
    registry = er.async_get(hass)
    original = registry.async_get(control)

    @callback
    def update(_):
        registry.async_update_entity(control, disabled_by=er.RegistryEntryDisabler.USER)
        registry.async_update_entity(control, disabled_by=None)
        if before_listeners is not None:
            before_listeners()

    hass.bus.async_listen_once("test_proxon_edit", update)
    hass.bus.async_fire("test_proxon_edit")
    current = registry.async_get(control)
    assert current is not original and not current.disabled


@pytest.mark.parametrize("stage", ["first_read", "set", "readback", "confirm"])
async def test_reenabled_switch_does_not_resume_a_running_command(hass, change, stage):
    missing = None
    if stage != "first_read":
        await prepare(change)
    if stage in ("readback", "confirm"):
        await change.rotation(change.after, change.command, ACK)
        missing = "readback"
    at = 100 + change.turn * 4.9
    frame = TRIGGER
    if stage == "confirm":
        await change.receive(at, TRIGGER)
        change.expected.append(call(READ))
        await change.receive(at + 0.021, reply(0x19A, change.after.boost))
        at += 0.08
        frame = NEXT
        # The direct reply is provisional until the next regular telegram.
        missing = "readback"
    asyncio.get_running_loop().call_soon(regrant, hass, change.entity)
    await change.receive(at, frame)
    assert change.writer.write.call_args_list == change.expected
    await change.rejected(missing)


async def test_unchanged_result_expires_on_same_control_regrant(hass, panel):
    context = Context()
    await _select_mode(hass, context)
    regrant(hass, ids(hass)["mode"])
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, context)
    assert error.value.translation_key == "bde_result_missing"
    panel.writer.write.assert_not_called()


async def test_old_entity_cannot_authorize_after_immediate_regrant(hass, panel):
    control = ids(hass)["mode"]
    original = hass.data[select.DATA_COMPONENT].get_entity(control)
    tasks = []

    def while_stale():
        assert original.registry_entry is not er.async_get(hass).async_get(control)
        tasks.append(
            hass.async_create_task(
                original.async_select_option("eco_winter"), eager_start=True
            )
        )

    regrant(hass, control, while_stale)
    with pytest.raises(HomeAssistantError) as error:
        await tasks[0]
    assert error.value.translation_key == "bde_control_unavailable"
    fresh = Context()
    await _select_mode(hass, fresh)
    assert (await _check(hass, fresh))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_inactive_account_cannot_consume_result(
    hass, panel, hass_admin_user, monkeypatch
):
    context = Context(user_id=hass_admin_user.id)
    await _select_mode(hass, context)
    monkeypatch.setattr(hass_admin_user, "is_active", False)
    with pytest.raises(Unauthorized):
        await _check(hass, context)
    panel.writer.write.assert_not_called()


@pytest.fixture
async def operator(hass, hass_admin_user):
    return await hass.auth.async_create_user("Operator", group_ids=[GROUP_ID_USER])


async def test_switch_regrant_during_reservation(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        reserve = session.journal.reserve
        control = ids(hass)["boost"]

        async def change_while_saving(*args):
            await reserve(*args)
            regrant(hass, control)

        monkeypatch.setattr(session.journal, "reserve", change_while_saving)
        async with asyncio.timeout(3):
            with pytest.raises(HomeAssistantError) as error:
                await hass.services.async_call(
                    "switch", "turn_on", {"entity_id": control}, blocking=True
                )
        assert error.value.translation_key == "bde_control_aborted"
        assert session.journal.record.status == "aborted"
        assert not session.blocked
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    "event",
    [
        "disabled",
        "demoted",
        "removed",
        "restored",
        "unrelated",
        "after_ack",
        "after_readback",
    ],
)
async def test_user_change_during_command(hass, monkeypatch, tmp_path, operator, event):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as peer:
        action = BoostChange(
            hass, *peer, COMFORT, BOOST, context=Context(user_id=operator.id)
        )
        try:
            async with asyncio.timeout(4):
                while not action.session._action:
                    if action.task.done():
                        await action.task
                        pytest.fail("No switch action started")
                    await asyncio.sleep(0)
                for _ in range(4):
                    await action.rotation(COMFORT)
                if event in ("after_ack", "after_readback"):
                    if event == "after_ack":
                        await action.set_once()
                    else:
                        await action.early_readback()
                    await hass.auth.async_update_user(
                        operator, group_ids=[GROUP_ID_READ_ONLY]
                    )
                    await hass.auth.async_update_user(
                        operator, group_ids=[GROUP_ID_USER]
                    )
                    await action.rotation(BOOST)
                    # The controller is still one stage behind in both cases.
                    await action.rejected("cyclic_values")
                    return
                at = await prepare(action)
                if event == "unrelated":
                    other = await hass.auth.async_create_user("Other")
                    await hass.auth.async_remove_user(other)
                    await action.rotation(BOOST, action.command, ACK)
                    await action.rotation(BOOST, READ, reply(0x19A, True))
                    await action.confirmed()
                    return
                if event == "removed":
                    await hass.auth.async_remove_user(operator)
                elif event == "demoted":
                    await hass.auth.async_update_user(
                        operator, group_ids=[GROUP_ID_READ_ONLY]
                    )
                elif event == "restored":
                    await hass.auth.async_update_user(operator, is_active=False)
                    await hass.auth.async_update_user(operator, is_active=True)
                else:
                    await hass.auth.async_deactivate_user(operator)
                await action.receive(at, TRIGGER)
                assert action.writer.write.call_args_list == action.expected
                await action.rejected()
        finally:
            action.task.cancel()
            await asyncio.gather(action.task, return_exceptions=True)


async def test_user_regrant_invalidates_old_result_only(hass, panel, operator):
    context = Context(user_id=operator.id)
    await _select_mode(hass, context)
    await hass.auth.async_update_user(operator, group_ids=[GROUP_ID_READ_ONLY])
    await hass.auth.async_update_user(operator, group_ids=[GROUP_ID_USER])
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, context)
    assert error.value.translation_key == "bde_result_missing"
    fresh = Context(user_id=operator.id)
    await _select_mode(hass, fresh)
    assert (await _check(hass, fresh))["status"] == "unchanged"
    panel.writer.write.assert_not_called()
