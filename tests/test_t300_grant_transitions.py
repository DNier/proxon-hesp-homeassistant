"""HA grant changes during T300 setup with the in-memory SDK."""

import asyncio
import json
from unittest.mock import Mock

import pytest
from homeassistant.config_entries import ConfigEntryState

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_control_setup import async_prepare_control_owner
from custom_components.proxon_hesp.t300_permissions import configured_permissions
from custom_components.proxon_hesp.t300_write_guard import (
    T300WriteGuard,
    WriteGuardError,
)
from tests.test_t300_individual_setup import CHANGES, STARTUP, _controls, _request
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_inflight_permissions import _journal
from tests.test_t300_read_recovery import NativeUnit
from tests.test_t300_reference_setup import reference_state as reference_state
from tests.test_t300_setup_permissions import _change, _finish_setup


@pytest.mark.parametrize("rights", [[], ["boost_configured"]], ids=["read", "one"])
async def test_revoke_while_verifying_journal(
    hass, entry, peer, monkeypatch, tmp_path, rights
):
    saved = _journal(tmp_path)
    verify = T300WriteGuard.verify_current

    async def revoke(guard):
        await verify(guard)
        monkeypatch.setattr(T300WriteGuard, "verify_current", verify)
        await _change(hass, entry, {c.CONF_T300_CONTROL_SETTINGS: rights})

    monkeypatch.setattr(T300WriteGuard, "verify_current", revoke)
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.options[c.CONF_T300_CONTROL_SETTINGS] == rights
    assert c.CONF_T300_REFERENCE_STOPPED not in entry.options
    assert not peer.calls
    await _finish_setup(hass, entry, "journal")
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.control_capabilities == set(rights)
    assert _controls(hass, entry).keys() == set(rights)
    assert _journal(tmp_path) == saved
    assert peer.calls == STARTUP


async def test_journal_failure_during_revoke_still_stops_reader(
    hass, entry, peer, monkeypatch, tmp_path
):
    saved = _journal(tmp_path)

    async def fail(guard):
        await _change(hass, entry, {c.CONF_T300_CONTROL_SETTINGS: []})
        raise WriteGuardError("guard_not_ready")

    monkeypatch.setattr(T300WriteGuard, "verify_current", fail)
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.options[c.CONF_T300_CONTROL_SETTINGS] == []
    assert entry.options[c.CONF_T300_REFERENCE_STOPPED] is True
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert _journal(tmp_path) == saved
    assert not peer.calls


@pytest.mark.parametrize(
    "reason", ["explicit_read_reconciliation", "not_sent_preflight"]
)
@pytest.mark.parametrize("ack", [True, False])
async def test_reference_reload_checks_the_recorded_resolution_before_io(
    hass, entry, peer, tmp_path, ack, reason
):
    await _request(entry.runtime_data, "boost_configured")
    assert (6, 1, 1) in peer.calls
    await hass.config_entries.async_unload(entry.entry_id)
    peer.calls.clear()
    path = tmp_path / c.DOMAIN / f"t300-writes-{entry.entry_id}.jsonl"
    records = path.read_bytes().splitlines(keepends=True)
    last = json.loads(records[-1])
    assert last["kind"] == "verified"
    last["kind"] = "reconciled"
    last["result"].update(error_code=reason, acknowledged=ack)
    path.write_bytes(b"".join(records[:-1]) + json.dumps(last).encode() + b"\n")
    saved = _journal(tmp_path)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if ack:
        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert entry.options[c.CONF_T300_REFERENCE_STOPPED] is True
        assert not peer.calls
    else:
        assert entry.state is ConfigEntryState.LOADED
        assert peer.calls == STARTUP
        assert not entry.runtime_data.reference_guard.pending
    assert _journal(tmp_path) == saved


async def test_basic_to_extended_select_all_during_guard_check(
    hass, entry, peer, monkeypatch, tmp_path
):
    saved = _journal(tmp_path)
    assert await hass.config_entries.async_unload(entry.entry_id)
    original = {
        c.CONF_T300_CONTROL_GUARD_CREATED: True,
        c.CONF_T300_LEGIONELLA_CONTROL: True,
        c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
    }
    hass.config_entries.async_update_entry(entry, options=original)
    verify = T300WriteGuard.verify_current

    async def select_all(guard):
        await verify(guard)
        monkeypatch.setattr(T300WriteGuard, "verify_current", verify)
        flow = hass.config_entries.options
        fid = (await flow.async_init(entry.entry_id))["flow_id"]
        details = await flow.async_configure(
            fid, {c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE}
        )
        field = next(
            key
            for key in details["data_schema"].schema
            if key == c.CONF_T300_CONTROL_SETTINGS
        )
        assert field.description["suggested_value"] == []
        review = await flow.async_configure(fid, {"t300_select_all": True})
        assert review["step_id"] == "t300_controls"
        assert review["description_placeholders"] == {
            key: "✓ → ✓" if key == "legionella_config" else "– → ✓" for key in CHANGES
        }
        assert entry.options == original
        result = await flow.async_configure(fid, {"confirm": True})
        assert result["type"] == "create_entry"

    monkeypatch.setattr(T300WriteGuard, "verify_current", select_all)
    await hass.config_entries.async_setup(entry.entry_id)
    assert not peer.calls
    assert entry.options[c.CONF_T300_CONTROL_SETTINGS] == sorted(CHANGES)
    assert not entry.options[c.CONF_T300_LEGIONELLA_CONTROL]
    assert not entry.options[c.CONF_T300_CLOCK_MINUTE_QUALIFICATION]
    await _finish_setup(hass, entry, "journal")
    assert entry.state is ConfigEntryState.LOADED
    rights = configured_permissions(entry.options)
    assert not rights.legacy_clock_minute and not rights.clock_sync
    assert rights.settings == entry.runtime_data.control_capabilities == CHANGES.keys()
    registers = entry.runtime_data.unit.runtime_proof["write_registers"]
    assert registers == [0, 1, 2, 3, 9, 10, 25]
    assert _controls(hass, entry).keys() == CHANGES.keys()
    assert _journal(tmp_path) == saved
    assert peer.calls == STARTUP


@pytest.mark.parametrize("keep_extended", [False, True])
async def test_remove_dormant_opt_ins_during_open(hass, reference_state, keep_extended):
    item = reference_state.entry()
    assert not configured_permissions(item.options).settings
    reference_state.hold_start = True
    reference_state.start_release.clear()
    task = asyncio.create_task(hass.config_entries.async_setup(item.entry_id))
    try:
        await asyncio.wait_for(reference_state.start_entered.wait(), 2)
        flow = hass.config_entries.options
        fid = (await flow.async_init(item.entry_id))["flow_id"]
        choice = (
            {"remove_clock_minute": True, "remove_inactive_legionella": True}
            if keep_extended
            else {c.CONF_T300_READ_STRATEGY: c.T300_READ_STANDARD}
        )
        result = await flow.async_configure(fid, choice)
        assert result["type"] == "create_entry"
    finally:
        reference_state.start_release.set()
        await task
    assert not item.options[c.CONF_T300_LEGIONELLA_CONTROL]
    assert not item.options[c.CONF_T300_CLOCK_MINUTE_QUALIFICATION]
    assert not configured_permissions(item.options).settings
    assert item.state is ConfigEntryState.SETUP_RETRY
    assert c.CONF_T300_REFERENCE_STOPPED not in item.options
    assert not reference_state.ports[0].calls
    assert not reference_state.ports[0].connected
    reference_state.prepare.assert_not_called()

    if keep_extended:
        await _finish_setup(hass, item, "opening")
        assert item.state is ConfigEntryState.LOADED
        assert item.runtime_data.reference_read_only
        assert not item.runtime_data.control_capabilities
        reference_state.prepare.assert_not_called()
        reference_state.native.assert_not_called()
        return

    basic = NativeUnit()
    basic.require_timeout = basic.set_message_spacing = Mock()
    reference_state.native.side_effect = None
    reference_state.native.return_value = basic
    reference_state.prepare.side_effect = async_prepare_control_owner
    await _finish_setup(hass, item, "opening")
    assert item.state is ConfigEntryState.LOADED
    assert item.runtime_data.control_owner is None
    assert not item.runtime_data.control_capabilities
    assert len(basic.calls) == 17 and (3, 25, 1) not in basic.calls
    assert not _controls(hass, item)
