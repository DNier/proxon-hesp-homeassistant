"""Revoke T300 controls during real HA execution against the in-memory SDK."""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
)
from custom_components.proxon_hesp.t300_connection import async_unload_t300_entry
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_endpoint_ownership import configure
from tests.test_t300_control_setup import INTENT
from tests.test_t300_individual_setup import STARTUP, _controls, _request, _select
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_setup_flow import T300_PROBE


@pytest.mark.parametrize("change", ["reopen", "lost_firmware", "new_firmware"])
@pytest.mark.parametrize(
    "phase", ["queued", "firmware", "baseline", "dispatch", "echo", "readback"]
)
async def test_command_requires_one_continuous_source(
    entry, peer, monkeypatch, change, phase
):
    runtime = entry.runtime_data
    unit = runtime.unit
    read_input = unit.read_input_registers
    read = unit.read_holding_registers
    write = unit.write_register_once
    written = False

    def interrupt():
        if change == "reopen":
            unit.generation += 1
        else:
            unit._clock_firmware_epoch = None if change == "lost_firmware" else object()

    async def firmware(*args):
        reply = await read_input(*args)
        if phase == "firmware":
            interrupt()
        return reply

    async def block(*args):
        reply = await read(*args)
        if args == (9, 2) and phase == ("readback" if written else "baseline"):
            interrupt()
            reply[1] = 1  # H10 from the untrusted response must not be published.
        return reply

    async def dispatch(*args, before_dispatch):
        nonlocal written

        def verify():
            if phase == "dispatch":
                interrupt()
            before_dispatch()

        await write(*args, before_dispatch=verify)
        written = True
        if phase == "echo":
            interrupt()

    monkeypatch.setattr(unit, "read_input_registers", firmware)
    monkeypatch.setattr(unit, "read_holding_registers", block)
    monkeypatch.setattr(unit, "write_register_once", dispatch)
    async with runtime.operation_lock:
        task = asyncio.create_task(_request(runtime, "display_standby"))
        await asyncio.sleep(0)
        assert not task.done()
        if phase == "queued":
            interrupt()
    if phase in ("echo", "readback"):
        with pytest.raises(CommandUnconfirmed) as error:
            await task
        assert error.value.result.error_code == "t300_command_source_changed"
        assert runtime.reported_values["display_standby"] is None
    else:
        with pytest.raises(CommandRejected, match="t300_command_source_changed"):
            await task
    expected = [(4, 81, 1), (3, 39, 1), (3, 9, 2), (6, 9, 12), (3, 9, 2)]
    count = dict(queued=0, firmware=1, baseline=3, dispatch=3, echo=4, readback=5)
    assert peer.calls == expected[: count[phase]]
    assert runtime.reported_values["pv_priority_configured"] is False
    assert bool(runtime.reference_guard.pending) == (count[phase] >= 3)


def _disable_and_enable(hass, entity_id):
    registry = er.async_get(hass)
    registry.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    registry.async_update_entity(entity_id, disabled_by=None)


def _journal(tmp_path):
    files = list((tmp_path / c.DOMAIN).glob("t300-write*"))
    assert len(files) == 2
    return {path.name: path.read_bytes() for path in files}


async def test_reenabled_entity_cannot_inherit_a_queued_action(hass, entry, peer):
    runtime = entry.runtime_data
    key = "display_standby"
    entity_id = _controls(hass, entry)[key]
    async with runtime.operation_lock:
        request = asyncio.create_task(_request(runtime, key))
        await asyncio.sleep(0)
        assert not request.done()
        _disable_and_enable(hass, entity_id)
        await hass.async_block_till_done()
    with pytest.raises(CommandRejected, match="intent_revoked"):
        await request
    assert not peer.calls and not runtime.reference_guard.pending


async def test_reenabled_entity_cannot_pass_final_dispatch_check(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    key = "display_standby"
    entity_id = _controls(hass, entry)[key]
    dispatch = runtime.unit.write_register_once

    async def write(*args, before_dispatch):
        def recheck():
            _disable_and_enable(hass, entity_id)
            before_dispatch()

        await dispatch(*args, before_dispatch=recheck)

    monkeypatch.setattr(runtime.unit, "write_register_once", write)
    with pytest.raises(CommandRejected, match="intent_revoked"):
        await _request(runtime, key)
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2)]
    assert runtime.reference_guard.pending["intent"]["capability"] == key


@pytest.mark.parametrize(
    "change",
    [
        {"host": "other.invalid"},
        {"port": 4296},
        {"unit_id": 21},
        {"unique_id": "other"},
    ],
)
async def test_restored_binding_cannot_inherit_a_prepared_write(
    hass, entry, peer, monkeypatch, tmp_path, change
):
    runtime = entry.runtime_data
    dispatch = runtime.unit.write_register_once

    async def write(*args, before_dispatch):
        def recheck():
            if "unique_id" in change:
                hass.config_entries.async_update_entry(entry, **change)
            else:
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, **change}
                )
            before_dispatch()

        await dispatch(*args, before_dispatch=recheck)

    monkeypatch.setattr(runtime.unit, "write_register_once", write)
    with patch.object(
        hass.config_entries,
        "async_reload",
        side_effect=hass.config_entries.async_unload,
    ):
        with pytest.raises(CommandRejected, match="owner_unavailable"):
            await _request(runtime, "display_standby")
        saved = _journal(tmp_path)
        await hass.async_block_till_done()
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2)]
    assert runtime.reference_guard.pending["intent"]["capability"] == "display_standby"
    assert _journal(tmp_path) == saved


@pytest.mark.parametrize("phase", ["lost_echo", "acknowledged", "readback"])
async def test_revoke_after_dispatch_cannot_settle_or_retry(
    hass, entry, peer, monkeypatch, tmp_path, phase
):
    runtime = entry.runtime_data
    dispatch = runtime.unit.write_register_once
    read = runtime.unit.read_holding_registers
    peer.lose_echo = phase == "lost_echo"

    async def write(*args, **kwargs):
        try:
            await dispatch(*args, **kwargs)
        finally:
            if phase != "readback":
                _select(hass, entry, ["boost_configured"])

    async def readback(start, count):
        words = await read(start, count)
        if phase == "readback" and start == 9 and (6, 9, 12) in peer.calls:
            _select(hass, entry, ["boost_configured"])
        return words

    monkeypatch.setattr(runtime.unit, "write_register_once", write)
    monkeypatch.setattr(runtime.unit, "read_holding_registers", readback)
    with pytest.raises(CommandUnconfirmed) as error:
        await _request(runtime, "display_standby")
    result = error.value.result
    assert result.acknowledged is (phase != "lost_echo")
    assert result.after_raw is None and result.write_attempted
    pending = runtime.reference_guard.pending
    assert pending["operation_id"] == result.operation_id
    saved = _journal(tmp_path)
    await hass.async_block_till_done()
    expected = [(4, 81, 1), (3, 39, 1), (3, 9, 2), (6, 9, 12)]
    if phase == "readback":
        expected.append((3, 9, 2))
    assert peer.calls == [*expected, *STARTUP]
    assert entry.runtime_data is not runtime
    assert entry.runtime_data.data["display_standby"] == 12
    assert entry.runtime_data.reference_guard.pending == pending
    assert _journal(tmp_path) == saved
    assert not _controls(hass, entry)


async def test_revoke_during_writer_reconciliation_keeps_pending_intent(
    hass, entry, peer, monkeypatch, tmp_path
):
    runtime = entry.runtime_data
    token = await runtime.reference_guard.arm(INTENT)
    pending = runtime.reference_guard.pending
    saved = _journal(tmp_path)
    read = runtime.unit.read_holding_registers

    async def revoke(start, count):
        words = await read(start, count)
        _select(hass, entry, ["boost_configured"])
        return words

    monkeypatch.setattr(runtime.unit, "read_holding_registers", revoke)
    with pytest.raises(CommandRejected, match="owner_unavailable"):
        await runtime.async_reconcile_command(expected_raw=0, operation_id=token)
    await hass.async_block_till_done()
    assert peer.calls == [
        (4, 81, 1),
        (3, *SETTINGS["legionella_config"].block),
        *STARTUP,
    ]
    assert entry.runtime_data is not runtime
    assert entry.runtime_data.reference_guard.pending == pending
    assert _journal(tmp_path) == saved
    assert not _controls(hass, entry)


@pytest.mark.parametrize("change", ["grant", "unload", "refused", "endpoint", "unit"])
async def test_retired_reader_cannot_keep_a_reconciliation_waiting_for_a_poll(
    hass, entry, peer, monkeypatch, tmp_path, change
):
    token = await entry.runtime_data.reference_guard.arm(INTENT)
    _select(hass, entry, [])
    await hass.async_block_till_done()
    assert peer.calls == STARTUP
    peer.calls.clear()
    reader = entry.runtime_data
    assert reader.reference_read_only
    pending = reader.reference_guard.pending
    saved = _journal(tmp_path)
    ready = asyncio.Event()
    wait = reader._poll_finished.wait

    async def waiting():
        ready.set()
        return await wait()

    monkeypatch.setattr(reader._poll_finished, "wait", waiting)
    request = asyncio.create_task(
        reader.async_reconcile_command(expected_raw=0, operation_id=token)
    )
    try:
        await asyncio.wait_for(ready.wait(), 2)
        assert not request.done() and not peer.calls
        if change == "grant":
            _select(hass, entry, ["boost_configured"])
            await hass.async_block_till_done()
            assert peer.calls == STARTUP
            assert entry.runtime_data is not reader
            assert entry.runtime_data.reference_guard.pending == pending
            assert not _controls(hass, entry)
        elif change == "unload":
            assert await hass.config_entries.async_unload(entry.entry_id)
        elif change == "refused":
            with patch.object(
                hass.config_entries, "async_unload_platforms", return_value=False
            ):
                assert not await async_unload_t300_entry(hass, entry)
            assert not reader.closing
        else:
            data = {
                **entry.data,
                **({"port": 4296} if change == "endpoint" else {"unit_id": 21}),
            }
            with patch(T300_PROBE) as probe:
                result = await configure(hass, {**data, "name": entry.title}, entry)
                assert result["errors"] == {"base": "t300_binding_locked"}
                probe.assert_not_called()
            assert not request.done() and not peer.calls
            # Simulate a restore bypassing the UI. Stop after the old
            # receiver unloads. No connection to the new endpoint is allowed.
            with patch.object(
                hass.config_entries,
                "async_reload",
                side_effect=hass.config_entries.async_unload,
            ):
                hass.config_entries.async_update_entry(entry, data=data)
                await hass.async_block_till_done()
        with pytest.raises(CommandRejected, match="owner_unavailable"):
            await asyncio.wait_for(request, 0.5)
        assert peer.calls == (STARTUP if change == "grant" else [])
        assert reader.reference_guard.pending == pending
        assert _journal(tmp_path) == saved
    finally:
        request.cancel()
        await asyncio.gather(request, return_exceptions=True)
