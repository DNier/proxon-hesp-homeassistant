"""A fresh T300 observation is separate from releasing a pending write."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
)
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_t300_control_runtime import prepared as prepared
from tests.test_t300_individual_setup import (
    CHANGES,
    _change,
    _check_reload,
    _controls,
    _select,
)
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_invalid_preflight import _replace_words


@pytest.mark.parametrize("key", CHANGES)
@pytest.mark.parametrize("lost_echo", [False, True], ids=["readback", "lost_echo"])
async def test_display_changes_between_poll_and_explicit_reconciliation(
    hass, entry, peer, monkeypatch, key, lost_echo
):
    runtime = entry.runtime_data
    setting = SETTINGS[key]
    address, requested, target = CHANGES[key]
    block = (3, *setting.block)
    sensor = er.async_get(hass).async_get_entity_id(
        "binary_sensor" if setting.kind == "flag" else "sensor",
        c.DOMAIN,
        f"{entry.unique_id}_{setting.data_key}",
    )
    initial = hass.states.get(sensor).state
    old = setting.encode(runtime.reported_values[setting.data_key])
    assert old != requested
    peer.lose_echo = lost_echo
    with monkeypatch.context() as local:
        _replace_words(runtime, local, {address: old})
        with pytest.raises(HomeAssistantError) as error:
            await _change(hass, key, _controls(hass, entry)[key])
    assert error.value.translation_key == "t300_register_pending"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), block, (6, address, requested)] + (
        [] if lost_echo else [block]
    )
    pending = runtime.reference_guard.pending
    assert not _controls(hass, entry)
    assert hass.states.is_state(sensor, "unavailable")

    # A regular poll sees the request take effect but cannot settle the write.
    peer.calls.clear()
    if lost_echo:
        peer.lose_echo = False
        _select(hass, entry, [key])
        await _check_reload(hass, entry, peer, [key])
        runtime = entry.runtime_data
    else:
        await runtime.async_refresh()
        assert peer.calls == list(REFERENCE_RANGES)
        peer.calls.clear()
    assert runtime.reported_values[setting.data_key] == target
    assert hass.states.get(sensor).state not in ("unknown", "unavailable", initial)
    cache = dict(runtime.reported_values)
    poll = runtime.published_poll
    previous = runtime.commands.last_result

    async def check(expected):
        return await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_command",
            {
                "config_entry_id": entry.entry_id,
                "operation_id": pending["operation_id"],
                "expected_raw": expected,
            },
            blocking=True,
            return_response=True,
        )

    # The display changes back before the deliberate read. HA must not
    # report the previous poll as current or clear the pending operation.
    observed = {address: old}
    _replace_words(runtime, monkeypatch, observed)
    for word, expected, state, value in (
        (old, requested, initial, setting.decode(old)),
        (0xFFFF, old, "unavailable", None),
    ):
        observed[address] = word
        with pytest.raises(HomeAssistantError) as rejected:
            await check(expected)
        assert rejected.value.translation_key == "t300_reconciliation_failed"
        assert peer.calls == [(4, 81, 1), block]
        assert runtime.reference_guard.pending == pending
        assert runtime.commands.last_result == previous
        assert runtime.commands.inhibited and not _controls(hass, entry)
        assert runtime.published_poll is poll
        assert hass.states.get(sensor).state == state
        assert runtime.reported_values == {**cache, setting.data_key: value}
        peer.calls.clear()
    observed[address] = old
    result = await check(old)
    assert result["status"] == "explicitly_reconciled"
    assert result["after_raw"] == old and not result["write_attempted"]
    assert peer.calls == [(4, 81, 1), block]
    assert runtime.reference_guard.pending is None
    assert key in _controls(hass, entry)
    assert hass.states.get(sensor).state == initial


@pytest.mark.parametrize("retire", [False, True])
async def test_failed_journal_save_can_only_report_to_current_owner(
    prepared, monkeypatch, retire
):
    _, runtime, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await runtime.async_set_target_temperature(50)
    pending = guard.pending
    await runtime.async_refresh()
    assert runtime.reported_values["target_temperature"] == 50
    port.calls.clear()
    port.words[3, 0] = 490

    async def failed_save(*args, **kwargs):
        if retire:
            runtime.commands.close()
        raise OSError("simulated storage failure")

    monkeypatch.setattr(guard, "resolve", failed_save)
    code = "owner_unavailable" if retire else "reconciliation_not_saved"
    with pytest.raises(CommandRejected, match=code):
        await runtime.async_reconcile_command(
            operation_id=pending["operation_id"], expected_raw=490
        )
    assert runtime.reported_values["target_temperature"] == (50 if retire else 49)
    assert port.calls == [(4, 81), (3, 0)] and port.writes == 1
    assert guard.pending == pending and runtime.commands.inhibited


async def _seed_request(entry, key):
    runtime = entry.runtime_data
    setting = SETTINGS[key]
    address, requested, _ = CHANGES[key]
    raw = setting.encode(runtime.reported_values[setting.data_key])
    token = await runtime.reference_guard.arm(
        {
            "capability": key,
            "address": address,
            "before_raw": raw,
            "requested_raw": requested,
            "source_id": setting.source_id,
        }
    )
    return token, raw


@pytest.mark.parametrize("key", CHANGES)
@pytest.mark.parametrize("stage", ["firmware", "register"])
@pytest.mark.parametrize("change", ["reconnect", "lost_firmware", "new_firmware"])
async def test_register_reconciliation_keeps_one_source_after_grant_change(
    hass, entry, peer, monkeypatch, key, stage, change
):
    """I81 and the expected menu word must belong to one continuous source."""
    token, raw = await _seed_request(entry, key)
    setting = SETTINGS[key]
    remaining = CHANGES.keys() - {key}
    _select(hass, entry, remaining)
    await _check_reload(hass, entry, peer, remaining)
    runtime = entry.runtime_data
    unit = runtime.unit
    guard = runtime.reference_guard
    original = guard._path.read_bytes()
    method = "read_input_registers" if stage == "firmware" else "read_holding_registers"
    read = getattr(unit, method)

    async def replace_source(*args):
        reply = await read(*args)
        if change == "reconnect":
            await unit.reconnect()
        else:
            unit._clock_firmware_epoch = None if change == "lost_firmware" else object()
        return reply

    async def reconcile():
        return await runtime.async_reconcile_command(
            expected_raw=raw, operation_id=token
        )

    with monkeypatch.context() as local:
        local.setattr(unit, method, replace_source)
        with pytest.raises(CommandRejected, match="reconciliation_read_failed"):
            await reconcile()
    reads = [(4, 81, 1), (3, *setting.block)]
    assert peer.calls == (reads[:1] if stage == "firmware" else reads)
    assert (
        guard.pending["operation_id"] == token and guard._path.read_bytes() == original
    )
    assert runtime.commands.inhibited and not _controls(hass, entry)
    peer.calls.clear()
    result = await reconcile()
    assert result.status == "explicitly_reconciled" and not result.write_attempted
    assert peer.calls == reads and guard.pending is None
    assert _controls(hass, entry).keys() == remaining


@pytest.mark.parametrize("change", ["reconnect", "lost_firmware", "new_firmware"])
async def test_read_only_reconciliation_requires_continuous_poll_source(
    hass, entry, peer, monkeypatch, change
):
    """Removing all grants must preserve a pending ID through a broken poll."""
    token, raw = await _seed_request(entry, "display_standby")
    _select(hass, entry, [])
    await _check_reload(hass, entry, peer, [])
    runtime = entry.runtime_data
    unit = runtime.unit
    assert runtime.commands is None and unit.reference_read_only
    guard = runtime.reference_guard
    original = guard._path.read_bytes()
    waiting = asyncio.Event()
    wait = runtime._poll_finished.wait

    async def record_wait():
        waiting.set()
        return await wait()

    monkeypatch.setattr(runtime._poll_finished, "wait", record_wait)
    task = asyncio.create_task(
        runtime.async_reconcile_command(expected_raw=raw, operation_id=token)
    )
    await asyncio.wait_for(waiting.wait(), 2)
    if change == "reconnect":
        unit.generation += 1
    else:
        unit._clock_firmware_epoch = None if change == "lost_firmware" else object()
    await runtime.async_refresh()
    with pytest.raises(CommandRejected, match="reconciliation_read_failed"):
        await task
    assert peer.calls == list(REFERENCE_RANGES)
    assert (
        guard.pending["operation_id"] == token and guard._path.read_bytes() == original
    )
