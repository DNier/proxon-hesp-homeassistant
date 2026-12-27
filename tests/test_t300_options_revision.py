"""A reviewed T300 grant applies only to the same HA entry revision."""

from datetime import timedelta

import pytest
from homeassistant import config_entries
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_permissions import SETTING_KEYS
from tests.test_diagnostic_options import entry_for
from tests.test_t300_control_setup import INTENT
from tests.test_t300_individual_setup import STARTUP, _controls, _select
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer

SETTINGS = c.CONF_T300_CONTROL_SETTINGS
MARKER = c.CONF_T300_CONTROL_GUARD_CREATED


async def _review(hass, item, selection):
    flow = hass.config_entries.options
    fid = (await flow.async_init(item.entry_id))["flow_id"]
    await flow.async_configure(fid, {})
    review = await flow.async_configure(fid, selection)
    assert review["step_id"] == "t300_controls"
    return fid


@pytest.mark.parametrize("change", ["options", "data", "unique_id", "none"])
async def test_restoring_values_does_not_restore_an_open_grant(
    hass, monkeypatch, change
):
    original = {
        c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
        SETTINGS: ["display_standby"],
        MARKER: True,
    }
    item = entry_for(hass, original)
    entries = hass.config_entries
    fid = await _review(hass, item, {"t300_select_all": True})
    if change in ("options", "data"):
        # A timestamp comparison alone would accept both edits at this instant.
        monkeypatch.setattr(config_entries, "utcnow", lambda: item.modified_at)
        old = dict(getattr(item, change))
        new = {**old, SETTINGS: []} if change == "options" else {**old, "port": 4296}
        assert entries.async_update_entry(item, **{change: new})
        assert entries.async_update_entry(item, **{change: old})
    elif change == "unique_id":
        uid = item.unique_id
        now = item.modified_at + timedelta(seconds=1)
        monkeypatch.setattr(config_entries, "utcnow", lambda: now)
        assert entries.async_update_entry(item, unique_id="replacement")
        assert entries.async_update_entry(item, unique_id=uid)
    else:
        assert not entries.async_update_entry(
            item, options=dict(item.options), data=dict(item.data)
        )
    saved = await entries.options.async_configure(fid, {"confirm": True})
    if change == "none":
        assert saved["type"] == "create_entry"
        assert item.options[SETTINGS] == sorted(SETTING_KEYS)
    else:
        assert saved["type"] == "abort" and saved["reason"] == "options_changed"
        assert item.options == original
    assert item.options[MARKER] is True


async def test_pending_action_survives_revocation_and_stale_review(hass, entry, peer):
    original = dict(entry.options)
    controls = _controls(hass, entry)
    fid = await _review(hass, entry, {SETTINGS: ["display_standby"]})
    guard = entry.runtime_data.reference_guard
    await guard.arm(INTENT)
    pending = guard.pending
    ledger = guard._path.read_bytes()
    _select(hass, entry, [])
    await hass.async_block_till_done()
    assert not entry.runtime_data.control_capabilities
    hass.config_entries.async_update_entry(entry, options=original)
    await hass.async_block_till_done()
    assert peer.calls == STARTUP * 2
    peer.calls.clear()
    restored = entry.runtime_data
    result = await hass.config_entries.options.async_configure(fid, {"confirm": True})
    await hass.async_block_till_done()
    assert result["type"] == "abort" and result["reason"] == "options_changed"
    assert not peer.calls and entry.runtime_data is restored
    assert entry.options == original and entry.options[MARKER] is True
    assert restored.reference_guard.pending == pending
    assert guard._path.read_bytes() == ledger
    assert not _controls(hass, entry)
    registry = er.async_get(hass)
    assert all(registry.async_get(eid) for eid in controls.values())


async def test_reenabled_owner_needs_a_new_review(hass, entry, peer):
    entries = hass.config_entries
    original = entry.options
    before = entry.runtime_data
    controls = _controls(hass, entry)
    selection = {SETTINGS: ["display_standby"]}
    fid = await _review(hass, entry, selection)
    await entries.async_set_disabled_by(
        entry.entry_id, config_entries.ConfigEntryDisabler.USER
    )
    await entries.async_set_disabled_by(entry.entry_id, None)
    await hass.async_block_till_done()
    assert entry.runtime_data is not before and entry.options is original
    assert peer.calls == STARTUP
    peer.calls.clear()
    result = await entries.options.async_configure(fid, {"confirm": True})
    await hass.async_block_till_done()
    assert result["type"] == "abort" and result["reason"] == "options_changed"
    assert not peer.calls and _controls(hass, entry) == controls
    new = await _review(hass, entry, selection)
    await entries.options.async_configure(new, {"confirm": True})
    await hass.async_block_till_done()
    assert peer.calls == STARTUP
    assert _controls(hass, entry) == {"display_standby": controls["display_standby"]}
