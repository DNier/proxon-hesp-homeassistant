"""Cancellation during the durable completion of a T300 reconciliation."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import t300_write_guard
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_settings import SETTINGS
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
@pytest.mark.parametrize("phase", ["settled", "storage_error", "retired"])
async def test_cancel_during_explicit_t300_resolution(
    hass, entry, peer, monkeypatch, key, phase
):
    """The persisted result survives task cancellation. Never retry the write."""
    runtime = entry.runtime_data
    guard = runtime.reference_guard
    setting = SETTINGS[key]
    address, requested, target = CHANGES[key]
    controls = _controls(hass, entry)
    old = setting.encode(runtime.reported_values[setting.data_key])
    with monkeypatch.context() as local:
        _replace_words(runtime, local, {address: old})
        with pytest.raises(HomeAssistantError) as error:
            await _change(hass, key, controls[key])
    assert error.value.translation_key == "t300_register_pending"
    assert [call for call in peer.calls if call[0] == 6] == [(6, address, requested)]
    peer.calls.clear()
    pending = guard.pending
    previous = runtime.commands.last_result
    assert runtime.commands.inhibited and not _controls(hass, entry)
    assert runtime.reported_values[setting.data_key] is None
    executor = guard._executor
    saving = asyncio.Event()
    release = asyncio.Event()

    async def hold_append(function, *args):
        if function is t300_write_guard._append:
            saving.set()
            await release.wait()
            if phase == "storage_error":
                raise OSError("simulated journal failure")
        return await executor(function, *args)

    monkeypatch.setattr(guard, "_executor", hold_append)

    def reconcile():
        return runtime.async_reconcile_command(
            expected_raw=requested, operation_id=pending["operation_id"]
        )

    task = asyncio.create_task(reconcile())
    try:
        await asyncio.wait_for(saving.wait(), 3)
        if phase == "retired":
            runtime.commands.close()
        task.cancel()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert peer.calls == [(4, 81, 1), (3, *setting.block)]
    assert not runtime.commands.operation_lock.locked()
    if phase == "retired":
        assert guard.ready and guard.pending is None
        assert runtime.commands.last_result == previous
        assert runtime.reported_values[setting.data_key] is None
        assert runtime.commands.inhibited and not _controls(hass, entry)
        peer.calls.clear()
        _select(hass, entry, [key])
        await _check_reload(hass, entry, peer, [key])
        runtime = entry.runtime_data
        assert runtime.reference_guard.pending is None
        assert not runtime.commands.inhibited
        assert runtime.reported_values[setting.data_key] == target
        assert _controls(hass, entry) == {key: controls[key]}
        return
    if phase == "storage_error":
        assert not guard.ready
        assert guard.pending == pending and runtime.commands.inhibited
        assert runtime.commands.last_result == previous
        assert not _controls(hass, entry)
        monkeypatch.setattr(guard, "_executor", executor)
        await reconcile()
    assert guard.ready and guard.pending is None
    assert not runtime.commands.inhibited
    assert runtime.reported_values[setting.data_key] == target
    assert _controls(hass, entry) == controls
    result = runtime.commands.last_result
    assert result.status == "explicitly_reconciled"
    assert result.operation_id == pending["operation_id"]
    assert result.after_raw == requested and not result.write_attempted
    peer.calls.clear()
    with pytest.raises(CommandRejected, match="no_unconfirmed_t300_write"):
        await reconcile()
    assert not peer.calls
