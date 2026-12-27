"""Verify individual T300 grants through HA and a fully synthetic SDK peer."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.components import number
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300_commands as commands
from custom_components.proxon_hesp import t300_strict_port as strict
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_connection import MENU_B_0038
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from custom_components.proxon_hesp.t300_settings import SETTINGS
from custom_components.proxon_hesp.t300_strict_port import StrictPortError
from tests.test_t300_combined_setup import peer as peer
from tools.check_t300_strict_port import peer_scope

# Independent expected holding register, wire word and HA value for each change.
CHANGES = {
    "target_temperature": (0, 501, 50.1),
    "boost_configured": (1, 1, True),
    "operation_enabled": (2, 0, False),
    "heat_rod_target": (3, 431, 43.1),
    "display_standby": (9, 12, 12),
    "pv_priority_configured": (10, 1, True),
    "legionella_config": (25, 1, True),
}
STARTUP = [(4, 81, 1), *REFERENCE_RANGES]


@pytest.fixture
def grants():
    return tuple(CHANGES)


@pytest.fixture
def entry(hass, tmp_path, grants):
    hass.config.config_dir = str(tmp_path)
    item = MockConfigEntry(
        domain=c.DOMAIN,
        title="Synthetic T300",
        unique_id="synthetic-t300",
        data={
            c.CONF_PROFILE: c.PROFILE_T300,
            "host": "synthetic.invalid",
            "port": 4196,
            "unit_id": 20,
        },
        options={
            c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
            c.CONF_T300_CONTROL_SETTINGS: list(grants),
        },
    )
    item.add_to_hass(hass)
    return item


def _controls(hass, entry):
    registry = er.async_get(hass)
    ids = {}
    for key, (address, _, value) in CHANGES.items():
        domain = "switch" if type(value) is bool else "number"
        suffix = "" if address in {0, 25} else "_control"
        entity_id = registry.async_get_entity_id(
            domain, c.DOMAIN, f"{entry.unique_id}_{key}{suffix}"
        )
        if (
            entity_id
            and hass.states.get(entity_id)
            and not hass.states.is_state(entity_id, "unavailable")
        ):
            ids[key] = entity_id
    return ids


def _request(runtime, key):
    value = CHANGES[key][2]
    if key == "target_temperature":
        return runtime.async_set_target_temperature(value)
    if key == "legionella_config":
        return runtime.async_set_legionella(value)
    return runtime.async_set_setting(key, value)


def _select(hass, entry, keys):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, c.CONF_T300_CONTROL_SETTINGS: sorted(keys)}
    )


async def _check_reload(hass, entry, peer, keys):
    await hass.async_block_till_done()
    assert peer.calls == STARTUP
    peer.calls.clear()
    assert entry.options[c.CONF_T300_CONTROL_GUARD_CREATED] is True
    assert entry.options[c.CONF_T300_READ_STRATEGY] == c.T300_READ_ESPHOME_REFERENCE
    assert entry.runtime_data.control_capabilities == set(keys)
    proof = entry.runtime_data.unit.runtime_proof
    assert proof.get("write_registers", []) == sorted(CHANGES[k][0] for k in keys)


@pytest.mark.parametrize("grants", [(key,) for key in CHANGES], ids=list(CHANGES))
async def test_one_control_authorizes_exactly_one_register(hass, entry, grants, peer):
    (key,) = grants
    address = CHANGES[key][0]
    runtime = entry.runtime_data
    owner = runtime.control_owner
    assert owner.port is runtime.unit
    assert runtime.control_capabilities == owner.policy.allowed_capabilities == {key}
    assert owner.policy.temperature_range == (MENU_B_0038 if address == 0 else None)
    assert owner.port.runtime_proof["write_registers"] == [address]
    controls = _controls(hass, entry)
    assert controls.keys() == {key}
    for denied in CHANGES.keys() - {key}:
        with pytest.raises(CommandRejected):
            await _request(runtime, denied)
        with pytest.raises(StrictPortError):
            await owner.port.write_register_once(
                *CHANGES[denied][:2],
                before_dispatch=lambda: pytest.fail("unauthorized"),
            )
    assert not peer.calls

    await _change_and_check(hass, runtime, peer, key, controls[key])


async def _change(hass, key, entity_id):
    value = CHANGES[key][2]
    data = {"entity_id": entity_id}
    if type(value) is bool:
        service = "turn_on" if value else "turn_off"
    else:
        service = "set_value"
        data["value"] = value
    await hass.services.async_call(
        entity_id.split(".")[0], service, data, blocking=True
    )


async def _change_and_check(hass, runtime, peer, key, entity_id):
    address, raw, value = CHANGES[key]
    peer.calls.clear()
    await _change(hass, key, entity_id)
    block = (3, *SETTINGS[key].block)
    assert peer.calls == [(4, 81, 1), (3, 39, 1), block, (6, address, raw), block]
    assert runtime.reference_guard.pending is None
    assert runtime.data[SETTINGS[key].data_key] == value
    state = hass.states.get(entity_id).state
    if type(value) is bool:
        assert state == ("on" if value else "off")
    else:
        assert float(state) == value


@pytest.mark.parametrize("key", CHANGES)
async def test_stalled_after_target_read_rejects_all_settings_at_dispatch(
    hass, entry, peer, key, monkeypatch
):
    runtime = entry.runtime_data
    before = dict(runtime.reported_values)
    entity_id = _controls(hass, entry)[key]
    target_read = (3, *SETTINGS[key].block)
    now = 0

    async def stalled(seconds):
        nonlocal now
        assert seconds == 0.1
        assert runtime.unit._lock.locked() and runtime.operation_lock.locked()
        assert peer.calls == [(4, 81, 1), (3, 39, 1), target_read]
        assert runtime.reference_guard.pending["intent"]["capability"] == key
        now += 200_000_000

    with monkeypatch.context() as local:
        local.setattr(commands, "time", SimpleNamespace(monotonic_ns=lambda: now))
        local.setattr(strict, "asyncio", SimpleNamespace(sleep=stalled))
        with pytest.raises(HomeAssistantError) as caught:
            await _change(hass, key, entity_id)
    assert caught.value.translation_key == "t300_register_pending"
    assert now == 200_000_000
    assert peer.calls == [(4, 81, 1), (3, 39, 1), target_read]
    assert runtime.reference_guard.pending["intent"]["capability"] == key
    assert runtime.commands.inhibited and runtime.commands.last_result is None
    assert runtime.reported_values == before
    assert not _controls(hass, entry)


@pytest.mark.parametrize("key", CHANGES)
async def test_device_change_wins_before_write_and_updates_ha(
    hass, entry, peer, key, monkeypatch
):
    """A fresh device value wins even when it coincides with the request."""
    runtime = entry.runtime_data
    entity_id = _controls(hass, entry)[key]
    address, raw, value = CHANGES[key]
    if type(value) is not bool:
        raw += 1
    setting = SETTINGS[key]
    read = runtime.unit.read_holding_registers

    async def device_change(start, count):
        words = await read(start, count)
        if (start, count) == setting.block:
            words[address - start] = raw
        return words

    monkeypatch.setattr(runtime.unit, "read_holding_registers", device_change)
    poll = runtime.last_poll
    with pytest.raises(HomeAssistantError) as error:
        await _change(hass, key, entity_id)
    assert error.value.translation_key == "t300_before_value_changed"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, *setting.block)]
    assert runtime.reference_guard.pending is None
    assert runtime.commands.last_result is None and runtime.last_poll == poll
    assert runtime.data[setting.data_key] == setting.decode(raw)
    state = hass.states.get(entity_id).state
    if type(value) is bool:
        assert state == ("on" if value else "off")
    else:
        assert float(state) == setting.decode(raw)


async def test_disabled_entity_cannot_finish_queued_or_start_new_write(
    hass, entry, peer
):
    runtime = entry.runtime_data
    ids = _controls(hass, entry)
    entity_id = ids["display_standby"]
    entity = hass.data[number.DATA_COMPONENT].get_entity(entity_id)
    async with runtime.operation_lock:
        queued = asyncio.create_task(entity.async_set_native_value(12))
        await asyncio.sleep(0)
        assert not queued.done()
        er.async_get(hass).async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
        await hass.async_block_till_done()
        assert hass.states.get(entity_id) is None
    with pytest.raises(HomeAssistantError):
        await queued
    with pytest.raises(HomeAssistantError):
        await entity.async_set_native_value(12)
    with pytest.raises(CommandRejected, match="intent_revoked"):
        await _request(runtime, "display_standby")
    assert not peer.calls and runtime.reference_guard.pending is None
    await _change_and_check(
        hass, runtime, peer, "boost_configured", ids["boost_configured"]
    )


@pytest.mark.parametrize("key", CHANGES)
async def test_device_change_during_guard_save_wins(
    hass, entry, peer, monkeypatch, key
):
    runtime = entry.runtime_data
    address, raw, value = CHANGES[key]
    changed = raw if type(value) is bool else raw + 1
    setting = SETTINGS[key]
    entity_id = _controls(hass, entry)[key]
    guard = runtime.reference_guard
    arm = guard.arm
    read = runtime.unit.read_holding_registers
    at_device = None

    async def persist(intent):
        nonlocal at_device
        token = await arm(intent)
        at_device = changed
        return token

    async def observe(start, count):
        words = await read(start, count)
        if at_device is not None and (start, count) == setting.block:
            words[address - start] = at_device
        return words

    monkeypatch.setattr(guard, "arm", persist)
    monkeypatch.setattr(runtime.unit, "read_holding_registers", observe)
    with pytest.raises(HomeAssistantError) as error:
        await _change(hass, key, entity_id)
    assert error.value.translation_key == "t300_before_value_changed"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, *setting.block)]
    assert not guard.pending and runtime.commands.last_result is None
    assert runtime.data[setting.data_key] == setting.decode(changed)
    assert _controls(hass, entry).keys() == CHANGES.keys()
    await guard.reload()
    assert not guard.pending


@pytest.mark.parametrize("failure", ["cancel", "invalid", "save"])
async def test_interrupted_reservation_never_dispatches_or_retries(
    hass, entry, peer, monkeypatch, failure
):
    runtime = entry.runtime_data
    guard = runtime.reference_guard
    read = runtime.unit.read_holding_registers

    async def incomplete(start, count):
        words = await read(start, count)
        if start == 9:
            assert guard.pending["intent"]["before_raw"] == 10
            if failure == "cancel":
                raise asyncio.CancelledError
            words[0] = 0xFFFF if failure == "invalid" else 25
        return words

    async def failed_save(*args, **kwargs):
        assert kwargs["kind"] == "reconciled"
        assert args[1] == {
            "after_raw": 25,
            "acknowledged": False,
            "error_code": "not_sent_preflight",
        }
        raise OSError

    monkeypatch.setattr(runtime.unit, "read_holding_registers", incomplete)
    if failure == "save":
        monkeypatch.setattr(guard, "resolve", failed_save)
    with pytest.raises(
        asyncio.CancelledError if failure == "cancel" else CommandRejected
    ):
        await _request(runtime, "display_standby")
    pending = guard.pending
    assert pending and runtime.commands.inhibited
    await guard.reload()
    assert guard.pending == pending
    with pytest.raises(CommandRejected, match="unconfirmed"):
        await _request(runtime, "boost_configured")
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2)]


@pytest.mark.parametrize("when", ["preflight", "dispatch", "readback", "other"])
async def test_disable_while_in_progress_stops_only_unsent_commands(
    hass, entry, peer, monkeypatch, when
):
    runtime = entry.runtime_data
    key = "display_standby"
    entity_id = _controls(hass, entry)[key]
    disabled_id = (
        _controls(hass, entry)["boost_configured"] if when == "other" else entity_id
    )
    registry = er.async_get(hass)
    read = runtime.unit.read_holding_registers
    dispatch = runtime.unit.write_register_once

    def disable():
        registry.async_update_entity(
            disabled_id, disabled_by=er.RegistryEntryDisabler.USER
        )

    async def preflight(start, count):
        words = await read(start, count)
        if start == 9:
            words[0] = 11
            disable()
        return words

    async def change(*args, **kwargs):
        if when in {"dispatch", "other"}:
            # Do not let the registry event run before port admission.
            disable()
        await dispatch(*args, **kwargs)
        if when == "readback":
            disable()

    if when == "preflight":
        monkeypatch.setattr(runtime.unit, "read_holding_registers", preflight)
    else:
        monkeypatch.setattr(runtime.unit, "write_register_once", change)
    expected = [(4, 81, 1), (3, 39, 1), (3, 9, 2)]
    if when in {"readback", "other"}:
        await _change(hass, key, entity_id)
        assert peer.calls == [*expected, (6, 9, 12), (3, 9, 2)]
        assert runtime.data[key] == 12
    else:
        with pytest.raises(HomeAssistantError) as error:
            await _change(hass, key, entity_id)
        assert error.value.translation_key == (
            "t300_control_unavailable"
            if when == "preflight"
            else "t300_register_pending"
        )
        assert peer.calls == expected
    await hass.async_block_till_done()
    assert hass.states.get(disabled_id) is None
    if when == "preflight":
        sensor = registry.async_get_entity_id(
            "sensor", c.DOMAIN, f"{entry.unique_id}_{key}"
        )
        assert runtime.data[key] == 11 and float(hass.states.get(sensor).state) == 11
        assert runtime.commands.last_result is None
    assert (runtime.reference_guard.pending is not None) == (when == "dispatch")
    assert bool(_controls(hass, entry)) == (when != "dispatch")


async def test_old_owner_cannot_publish_after_closing_unsent_reservation(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    key = "display_standby"
    entity_id = _controls(hass, entry)[key]
    guard = runtime.reference_guard
    read = runtime.unit.read_holding_registers
    resolve = guard.resolve

    async def preflight(start, count):
        words = await read(start, count)
        if start == 9:
            words[0] = 11
        return words

    async def revoke_and_close(*args, **kwargs):
        _select(hass, entry, ["boost_configured"])
        await resolve(*args, **kwargs)

    monkeypatch.setattr(runtime.unit, "read_holding_registers", preflight)
    monkeypatch.setattr(guard, "resolve", revoke_and_close)
    with pytest.raises(HomeAssistantError) as error:
        await _change(hass, key, entity_id)
    assert error.value.translation_key == "t300_control_unavailable"
    await hass.async_block_till_done()
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2), *STARTUP]
    assert not guard.pending and not entry.runtime_data.reference_guard.pending
    assert entry.runtime_data is not runtime
    assert runtime.data[key] == entry.runtime_data.data[key] == 10
    assert _controls(hass, entry).keys() == {"boost_configured"}


async def test_conflicting_readback_blocks_followups_without_repeating_write(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    key = "display_standby"
    entity_id = _controls(hass, entry)[key]
    read = runtime.unit.read_holding_registers

    async def conflicting_readback(start, count):
        words = await read(start, count)
        if start == 9 and (6, 9, 12) in peer.calls:
            words[0] = 11
        return words

    monkeypatch.setattr(runtime.unit, "read_holding_registers", conflicting_readback)
    with pytest.raises(HomeAssistantError) as error:
        await _change(hass, key, entity_id)
    assert error.value.translation_key == "t300_register_pending"
    assert runtime.reference_guard.pending["intent"]["capability"] == key
    assert runtime.commands.last_result.error_code == "readback_mismatch"
    assert runtime.reported_values[key] is None
    assert not _controls(hass, entry)
    with pytest.raises(CommandRejected):
        await _request(runtime, "boost_configured")
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2), (6, 9, 12), (3, 9, 2)]


@pytest.mark.parametrize("grants", [()])
@pytest.mark.parametrize("revoked", CHANGES)
async def test_grant_all_then_use_only_six_after_review_and_reload(
    hass, entry, peer, revoked
):
    """Go through the options dialog, entity setup and the actual HA services."""
    keep = CHANGES.keys() - {revoked}
    flow = hass.config_entries.options
    for selection, expected in (
        ({"t300_select_all": True}, CHANGES.keys()),
        ({c.CONF_T300_CONTROL_SETTINGS: sorted(keep)}, keep),
    ):
        previous = entry.runtime_data
        fid = (await flow.async_init(entry.entry_id))["flow_id"]
        await flow.async_configure(fid, {})
        review = await flow.async_configure(fid, selection)
        assert review["step_id"] == "t300_controls"
        assert entry.runtime_data is previous and not peer.calls
        saved = await flow.async_configure(fid, {"confirm": True})
        assert saved["type"] == "create_entry"
        await _check_reload(hass, entry, peer, expected)
        assert entry.options[c.CONF_T300_CONTROL_SETTINGS] == sorted(expected)
        assert _controls(hass, entry).keys() == expected

    runtime = entry.runtime_data
    with pytest.raises(CommandRejected):
        await _request(runtime, revoked)
    assert not peer.calls
    for key, entity_id in _controls(hass, entry).items():
        await _change_and_check(hass, runtime, peer, key, entity_id)


async def test_mutating_an_existing_selection_cannot_keep_a_stale_writer(entry, peer):
    """The entry freezes the mapping, but a nested list may still change."""
    runtime = entry.runtime_data
    selected = entry.options[c.CONF_T300_CONTROL_SETTINGS]
    selected.remove("boost_configured")
    with pytest.raises(CommandRejected):
        await _request(runtime, "boost_configured")
    assert not peer.calls
    assert runtime.reference_guard.pending is None


@pytest.mark.parametrize("revoked", CHANGES)
async def test_revoke_queued_action_and_restore_stable_ids(hass, entry, peer, revoked):
    original = entry.runtime_data
    ids = _controls(hass, entry)
    assert ids.keys() == CHANGES.keys()
    keep = CHANGES.keys() - {revoked}
    async with original.operation_lock:
        queued = asyncio.create_task(_request(original, revoked))
        await asyncio.sleep(0)
        assert not queued.done()
        _select(hass, entry, keep)
    with pytest.raises(CommandRejected):
        await queued
    await _check_reload(hass, entry, peer, keep)
    assert entry.runtime_data is not original
    assert _controls(hass, entry) == {key: ids[key] for key in keep}
    with pytest.raises(CommandRejected):
        await _request(entry.runtime_data, revoked)
    _select(hass, entry, CHANGES)
    await _check_reload(hass, entry, peer, CHANGES)
    assert _controls(hass, entry) == ids
    with pytest.raises(CommandRejected):
        await _request(original, revoked)
    assert not peer.calls


@pytest.mark.parametrize("grants", [()])
async def test_empty_selection_remains_read_only(hass, entry, peer):
    runtime = entry.runtime_data
    assert runtime.control_owner is None
    assert not runtime.control_capabilities
    assert runtime.unit.reference_read_only
    assert runtime.unit.runtime_proof["writes_allowed"] is False
    assert not _controls(hass, entry)
    assert c.CONF_T300_CONTROL_GUARD_CREATED not in entry.options
    for key in CHANGES:
        with pytest.raises(CommandRejected):
            await _request(runtime, key)
    assert not peer.calls


@pytest.mark.parametrize("grants", [("boost_configured",)])
async def test_real_sdk_transmits_only_the_permitted_word_on_loopback(
    hass, entry, socket_enabled
):
    """Use the production transport and a socket restricted to this local peer."""
    async with peer_scope() as wire:
        wire.words = {0: 495, 1: 0, 2: 1, 3: 430, 9: 10, 10: 0, 25: 0, 39: 1}
        wire.input_words = {
            81: 38,
            11: 1110,
            12: 1080,
            13: 1440,
            14: 1460,
            15: 1520,
            16: 1260,
            23: 2,
            24: 1,
            25: 0,
            26: 0,
            27: 1,
            28: 0,
            38: 37,
            59: 100,
            60: 20,
        }
        wire.read_blocks = set(STARTUP)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "host": "127.0.0.1", "port": wire.port}
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        try:
            await hass.async_block_till_done()
            runtime = entry.runtime_data
            assert _controls(hass, entry).keys() == {"boost_configured"}
            for key in CHANGES.keys() - {"boost_configured"}:
                with pytest.raises(CommandRejected):
                    await _request(runtime, key)
            assert len(wire.requests) == len(STARTUP)
            await hass.services.async_call(
                "switch",
                "turn_on",
                {"entity_id": _controls(hass, entry)["boost_configured"]},
                blocking=True,
            )
            assert [
                (r["function"], r["address"], r["argument"]) for r in wire.requests
            ] == [*STARTUP, (4, 81, 1), (3, 39, 1), (3, 0, 4), (6, 1, 1), (3, 0, 4)]
            assert runtime.reference_guard.pending is None
            assert runtime.data["boost_configured"] is True
            assert wire.connections == 1 and not wire.faults
        finally:
            await hass.config_entries.async_unload(entry.entry_id)


async def test_revocation_after_guard_persistence_prevents_dispatch(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    dispatch = runtime.unit.write_register_once
    keep = CHANGES.keys() - {"display_standby"}

    async def revoke_and_dispatch(*args, **kwargs):
        # Revoke after preflight and durable intent, before port admission.
        _select(hass, entry, keep)
        await dispatch(*args, **kwargs)

    monkeypatch.setattr(runtime.unit, "write_register_once", revoke_and_dispatch)
    with pytest.raises(CommandRejected):
        await _request(runtime, "display_standby")
    pending = runtime.reference_guard.pending
    assert pending["intent"]["capability"] == "display_standby"
    await hass.async_block_till_done()
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2), *STARTUP]
    assert entry.runtime_data.control_capabilities == keep
    assert entry.runtime_data.reference_guard.pending == pending
    assert not _controls(hass, entry)


@pytest.mark.parametrize("grants", [("pv_priority_configured",)])
@pytest.mark.parametrize("phase", ["reservation", "lost_echo"])
async def test_uncertain_write_survives_revocation_and_new_grant(
    hass, entry, peer, monkeypatch, phase
):
    key = "pv_priority_configured"
    entity_id = _controls(hass, entry)[key]
    expected = [(4, 81, 1), (3, 39, 1)]
    if phase == "reservation":
        guard = entry.runtime_data.reference_guard
        arm = guard.arm

        async def disable_after_save(intent):
            token = await arm(intent)
            er.async_get(hass).async_update_entity(
                entity_id, disabled_by=er.RegistryEntryDisabler.USER
            )
            return token

        monkeypatch.setattr(guard, "arm", disable_after_save)
    else:
        peer.lose_echo = True
        expected.extend([(3, 9, 2), (6, 10, 1)])
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entity_id}, blocking=True
        )
    assert error.value.translation_key == "t300_register_pending"
    assert peer.calls == expected
    pending = entry.runtime_data.reference_guard.pending
    assert pending is not None
    peer.lose_echo = False
    peer.calls.clear()

    # Neither seeing the old value nor seeing the requested value clears it.
    observed = phase == "lost_echo"
    for selection in ([], ["boost_configured"]):
        _select(hass, entry, selection)
        await _check_reload(hass, entry, peer, selection)
        runtime = entry.runtime_data
        assert runtime.unit.reference_read_only == (not selection)
        assert runtime.data[key] is observed
        assert runtime.reference_guard.pending == pending
        assert not _controls(hass, entry)
        with pytest.raises(CommandRejected):
            await _request(runtime, "boost_configured")
        assert not peer.calls

    # Explicitly reconcile the old PV intent with read access alone.
    result = await hass.services.async_call(
        c.DOMAIN,
        "reconcile_t300_command",
        {
            "config_entry_id": entry.entry_id,
            "operation_id": pending["operation_id"],
            "expected_raw": int(observed),
        },
        blocking=True,
        return_response=True,
    )
    assert result["status"] == "explicitly_reconciled"
    assert result["capability"] == key and result["after_raw"] == int(observed)
    assert not result["write_attempted"]
    assert runtime.reference_guard.pending is None
    assert _controls(hass, entry).keys() == {"boost_configured"}
    with pytest.raises(CommandRejected):
        await runtime.async_set_setting(key, False)
    assert peer.calls == [(4, 81, 1), (3, 9, 2)]
