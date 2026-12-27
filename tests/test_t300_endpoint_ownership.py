"""Stored T300 entries cannot replace another entry's pending intent."""

import asyncio

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.t300_commands import CommandRejected
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_action import restore_pending_clock
from tests.test_t300_individual_setup import (
    CHANGES,
    STARTUP,
    _controls,
    _request,
)
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer


def _duplicate(hass, original, *, disabled=False):
    duplicate = MockConfigEntry(
        domain=c.DOMAIN,
        title="Second T300",
        unique_id="other-t300",
        data=dict(original.data),
        disabled_by=ConfigEntryDisabler.USER if disabled else None,
        options={
            c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
            c.CONF_T300_CONTROL_SETTINGS: ["boost_configured"],
        },
    )
    duplicate.add_to_hass(hass)
    return duplicate


@pytest.mark.parametrize("conflict", [False, True])
async def test_legacy_numeric_address_keeps_readings_but_not_write_access(
    hass, entry, peer, conflict
):
    assert await hass.config_entries.async_unload(entry.entry_id)
    restored = _duplicate(hass, entry)
    data = {**restored.data, "host": "192.0.2.015"}
    hass.config_entries.async_update_entry(restored, data=data)
    if conflict:
        MockConfigEntry(
            domain=c.DOMAIN,
            unique_id="other",
            data={**data, "host": "192.0.2.13"},
            disabled_by=ConfigEntryDisabler.USER,
        ).add_to_hass(hass)
    before = await async_get_config_entry_diagnostics(hass, restored)
    assert before["runtime_available"] is False
    assert await hass.config_entries.async_setup(restored.entry_id)
    try:
        assert peer.calls == STARTUP
        runtime = restored.runtime_data
        assert runtime.reported_values["software"] == "0038"
        assert runtime.control_capabilities == {"boost_configured"}
        assert restored.data == data and runtime.commands.inhibited
        assert not _controls(hass, restored)
        after = await async_get_config_entry_diagnostics(hass, restored)
        for diagnostic in (before, after):
            assert diagnostic["ambiguous_host"] is True
            if conflict:
                assert diagnostic["endpoint_conflict"] is True
            else:
                assert "endpoint_conflict" not in diagnostic
            assert data["host"] not in str(diagnostic)
            assert "192.0.2.13" not in str(diagnostic)
        peer.calls.clear()
        with pytest.raises(CommandRejected):
            await _request(runtime, "boost_configured")
        assert not peer.calls and runtime.reference_guard.pending is None
    finally:
        await hass.config_entries.async_unload(restored.entry_id)


async def test_unloaded_owner_keeps_its_pending_intent_across_entry_switch(
    hass, entry, peer
):
    original = entry.runtime_data
    grants_before = dict(entry.options)
    peer.lose_echo = True
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": _controls(hass, entry)["pv_priority_configured"]},
            blocking=True,
        )
    assert error.value.translation_key == "t300_register_pending"
    pending = original.reference_guard.pending
    assert pending is not None
    peer.lose_echo = False
    assert await hass.config_entries.async_unload(entry.entry_id)
    duplicate = _duplicate(hass, entry)
    peer.calls.clear()
    assert await hass.config_entries.async_setup(duplicate.entry_id)
    try:
        assert peer.calls == STARTUP
        other = duplicate.runtime_data
        assert other.reference_guard.pending is None
        assert other.control_capabilities == {"boost_configured"}
        peer.calls.clear()
        with pytest.raises(CommandRejected):
            await _request(other, "boost_configured")
        assert not peer.calls
        assert other.commands.inhibited and not _controls(hass, duplicate)
        diagnostic = await async_get_config_entry_diagnostics(hass, duplicate)
        assert diagnostic["endpoint_conflict"] is True
        assert "ambiguous_host" not in diagnostic
        assert diagnostic["controls"]["inhibited"] is True
        assert other.reference_guard.pending is None
    finally:
        assert await hass.config_entries.async_unload(duplicate.entry_id)

    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    assert runtime.reference_guard.pending == pending
    peer.calls.clear()
    reply = await hass.services.async_call(
        c.DOMAIN,
        "reconcile_t300_command",
        {
            "config_entry_id": entry.entry_id,
            "operation_id": pending["operation_id"],
            "expected_raw": 1,
        },
        blocking=True,
        return_response=True,
    )
    assert reply["status"] == "explicitly_reconciled"
    assert not reply["write_attempted"] and runtime.reference_guard.pending is None
    assert peer.calls == [(4, 81, 1), (3, 9, 2)]
    assert runtime.commands.inhibited and not _controls(hass, entry)
    assert entry.options == grants_before

    # Correcting the second entry restores the original grants, not a queued SET.
    peer.calls.clear()
    hass.config_entries.async_update_entry(
        duplicate, data={**duplicate.data, "port": 4197}
    )
    runtime.async_update_listeners()
    assert _controls(hass, entry).keys() == CHANGES.keys()
    diagnostic = await async_get_config_entry_diagnostics(hass, entry)
    assert "endpoint_conflict" not in diagnostic
    assert "ambiguous_host" not in diagnostic
    assert not peer.calls
    await _request(runtime, "boost_configured")
    assert [r for r in peer.calls if r[0] == 6] == [(6, 1, 1)]


@pytest.mark.parametrize("grants", [(key,) for key in CHANGES], ids=list(CHANGES))
async def test_disabled_duplicate_blocks_even_a_queued_individual_grant(
    hass, entry, grants, peer
):
    (key,) = grants
    runtime = entry.runtime_data
    assert _controls(hass, entry).keys() == {key}
    async with runtime.operation_lock:
        queued = asyncio.create_task(_request(runtime, key))
        await asyncio.sleep(0)
        assert not queued.done()
        _duplicate(hass, entry, disabled=True)
    with pytest.raises(CommandRejected):
        await queued
    runtime.async_update_listeners()
    assert not _controls(hass, entry)
    assert runtime.control_capabilities == {key}
    assert runtime.reference_guard.pending is None and not peer.calls


async def test_duplicate_after_preflight_prevents_dispatch(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    send = runtime.unit.write_register_once

    async def before_dispatch(*args, **kwargs):
        _duplicate(hass, entry)
        return await send(*args, **kwargs)

    monkeypatch.setattr(runtime.unit, "write_register_once", before_dispatch)
    with pytest.raises(CommandRejected):
        await _request(runtime, "boost_configured")
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 0, 4)]
    assert runtime.reference_guard.pending is not None


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
async def test_duplicate_does_not_prevent_read_only_legacy_clock_resolution(
    hass, calendar_entry
):
    original, calls, _, clock, _ = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    _duplicate(hass, original)
    result = await hass.services.async_call(
        c.DOMAIN,
        "reconcile_t300_clock_minute",
        {
            "config_entry_id": original.entry_id,
            "operation_id": pending["operation_id"],
            "expected_words": clock,
        },
        blocking=True,
        return_response=True,
    )
    assert result["status"] == "explicitly_reconciled"
    assert not result["write_attempted"]
    assert original.runtime_data.reference_guard.pending is None
    # This read-only connection already confirmed I81 during startup.
    assert calls == [(3, 200, 7), (3, 200, 7)]
