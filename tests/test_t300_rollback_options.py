"""Reopen options after an older HA integration saved a different T300 profile."""

from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import InvalidData

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_permissions import (
    configured_permissions,
    counter_snapshot_allowed,
    reference_recovery_enabled,
    runtime_strategy,
)
from tests.test_diagnostic_options import entry_for
from tests.test_t300_clock_qualification import seed_clock
from tests.test_t300_combined_setup import entry as entry
from tests.test_t300_combined_setup import peer as peer
from tests.test_t300_individual_setup import STARTUP

PROFILE = c.CONF_T300_READ_STRATEGY
CHOICE = c.CONF_T300_CONTROL_SETTINGS
RETRY = c.CONF_T300_REFERENCE_RECOVERY
STOP = c.CONF_T300_REFERENCE_STOPPED
MARKER = c.CONF_T300_CONTROL_GUARD_CREATED
D04 = c.CONF_T300_LEGIONELLA_CONTROL
D06 = c.CONF_T300_CLOCK_MINUTE_QUALIFICATION
READ = c.T300_READ_ESPHOME_REFERENCE
BASIC = c.T300_READ_STANDARD
COMBINED = c.T300_READ_ESPHOME_COMBINED


@pytest.mark.parametrize(
    "profile",
    [
        BASIC,
        COMBINED,
        c.T300_READ_ESPHOME_TARGET,
        c.T300_READ_ESPHOME_D04,
        c.T300_READ_ESPHOME_CLOCK,
    ],
)
@pytest.mark.parametrize("old_choice", [[], ["boost_configured"]])
async def test_mixed_profiles_require_explicit_repair_without_grants(
    hass, profile, old_choice
):
    original = {
        PROFILE: profile,
        CHOICE: old_choice,
        D04: True,
        D06: True,
        RETRY: profile != COMBINED,
        MARKER: True,
        "unrelated": 42,
    }
    item = entry_for(hass, original)
    with pytest.raises(ValueError):
        runtime_strategy(item.options)
    flow = hass.config_entries.options
    result = await flow.async_init(item.entry_id)
    assert result["step_id"] == "t300_restore_readonly"
    fid = result["flow_id"]
    assert set(result["data_schema"].schema) == {"confirm"}
    with pytest.raises(InvalidData):
        await flow.async_configure(fid, {"confirm": True, CHOICE: ["display_standby"]})
    blank = await flow.async_configure(fid, {})
    assert blank["errors"]["base"] == "confirmation_required"
    assert item.options == original
    assert (await flow.async_configure(fid, {"confirm": True}))[
        "type"
    ] == "create_entry"
    assert item.options[PROFILE] == (BASIC if profile == BASIC else READ)
    assert (
        CHOICE not in item.options
        and D04 not in item.options
        and D06 not in item.options
    )
    assert item.options[MARKER] and item.options["unrelated"] == 42
    assert not configured_permissions(item.options).settings
    assert reference_recovery_enabled(item.options) is (profile == COMBINED)
    assert runtime_strategy(item.options) == item.options[PROFILE]
    assert counter_snapshot_allowed(item.options) is (
        profile not in (BASIC, c.T300_READ_ESPHOME_CLOCK)
    )


@pytest.mark.parametrize("old", [READ, c.T300_READ_ESPHOME_CLOCK])
async def test_basic_round_trip_preserves_legacy_counter_scope(hass, old):
    item = entry_for(hass, {PROFILE: old, D06: True})
    flow = hass.config_entries.options
    fid = (await flow.async_init(item.entry_id))["flow_id"]
    await flow.async_configure(fid, {PROFILE: BASIC})
    assert item.options[PROFILE] == BASIC
    assert not counter_snapshot_allowed(item.options)
    fid = (await flow.async_init(item.entry_id))["flow_id"]
    await flow.async_configure(fid, {PROFILE: READ})
    await flow.async_configure(fid, {})
    assert item.options[PROFILE] == READ
    assert not configured_permissions(item.options).settings
    assert counter_snapshot_allowed(item.options) is (old == READ)


@pytest.mark.parametrize(
    "options",
    [
        {CHOICE: []},
        {PROFILE: "unknown", CHOICE: []},
        {PROFILE: READ, D04: True, CHOICE: []},
        {PROFILE: c.T300_READ_ESPHOME_D04, CHOICE: []},
        {PROFILE: c.T300_READ_ESPHOME_CLOCK, D06: False, CHOICE: []},
        {PROFILE: COMBINED, CHOICE: None},
        {PROFILE: COMBINED, CHOICE: ["clock_minute_qualification"]},
        {PROFILE: BASIC, CHOICE: ["display_standby"] * 2},
        {PROFILE: COMBINED, MARKER: 1, CHOICE: []},
        {PROFILE: COMBINED, D04: 1, CHOICE: []},
        {PROFILE: BASIC, STOP: "true", CHOICE: []},
    ],
)
async def test_malformed_options_have_no_repair_shortcut(hass, options):
    item = entry_for(hass, options)
    result = await hass.config_entries.options.async_init(item.entry_id)
    assert result["reason"] == "invalid_t300_options"
    assert item.options == options


async def test_repair_keeps_stop_and_does_not_interrupt_a_capture(hass):
    original = {PROFILE: COMBINED, STOP: True, MARKER: True, CHOICE: []}
    item = entry_for(hass, original)
    flow = hass.config_entries.options
    fid = (await flow.async_init(item.entry_id))["flow_id"]
    item.runtime_data = SimpleNamespace(acquisition=SimpleNamespace(recording=True))
    blocked = await flow.async_configure(fid, {"confirm": True})
    assert blocked["errors"]["base"] == "t300_acquisition_active"
    assert item.options == original
    item.runtime_data.acquisition.recording = False
    await flow.async_configure(fid, {"confirm": True})
    assert item.options == {PROFILE: READ, STOP: True, MARKER: True, RETRY: True}
    with pytest.raises(ValueError, match="stopped"):
        configured_permissions(item.options)


async def test_repair_rejects_an_intervening_profile_edit(hass):
    item = entry_for(hass, {PROFILE: BASIC, CHOICE: []})
    flow = hass.config_entries.options
    fid = (await flow.async_init(item.entry_id))["flow_id"]
    item.options[CHOICE].append("display_standby")
    result = await flow.async_configure(fid, {"confirm": True})
    assert result["reason"] == "options_changed"
    assert item.options == {PROFILE: BASIC, CHOICE: ["display_standby"]}


@pytest.mark.parametrize("profile", [BASIC, COMBINED])
async def test_repair_cannot_replace_a_missing_journal(hass, entry, tmp_path, profile):
    entries = hass.config_entries
    entries.async_update_entry(
        entry, options={PROFILE: profile, CHOICE: [], MARKER: True}
    )
    assert not await entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flow = entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {"confirm": True})
    await hass.async_block_till_done()
    assert entry.options[MARKER] is True and CHOICE not in entry.options
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert not list((tmp_path / c.DOMAIN).glob("t300-*"))


async def test_failed_setup_repair_keeps_pending_legacy_clock(hass, entry, peer):
    """Run HA's setup, options and reload against the in-memory Modbus peer."""
    entries = hass.config_entries
    guard = entry.runtime_data.reference_guard
    token = await seed_clock(guard)
    ledger = guard._path.read_bytes()
    assert await entries.async_unload(entry.entry_id)
    mixed = {**entry.options, CHOICE: ["display_standby"]}
    entries.async_update_entry(entry, options=mixed)
    assert not await entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flow = entries.options
    repair = await flow.async_init(entry.entry_id)
    assert repair["step_id"] == "t300_restore_readonly"
    assert entry.options == mixed and not peer.calls
    await flow.async_configure(repair["flow_id"], {"confirm": True})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    runtime = entry.runtime_data
    assert peer.calls == STARTUP
    assert runtime.control_owner is None
    assert not runtime.control_capabilities
    assert runtime.unit.runtime_proof["writes_allowed"] is False
    assert entry.options[MARKER] is True
    assert runtime.reference_guard.pending["operation_id"] == token
    assert guard._path.read_bytes() == ledger

    # Opting in again is a second, independent confirmation. Even that
    # must leave all actions blocked by the original unconfirmed operation.
    peer.calls.clear()
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {})
    review = await flow.async_configure(fid, {CHOICE: ["boost_configured"]})
    assert review["step_id"] == "t300_controls"
    assert review["description_placeholders"]["display_standby"] == "– → –"
    assert CHOICE not in entry.options
    await flow.async_configure(fid, {"confirm": True})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    runtime = entry.runtime_data
    assert peer.calls == STARTUP
    assert runtime.control_capabilities == {"boost_configured"}
    assert runtime.commands.inhibited
    assert runtime.reference_guard.pending["operation_id"] == token
    assert guard._path.read_bytes() == ledger


async def test_invalid_legacy_grant_cannot_open_or_rewrite_a_pending_entry(
    hass, entry, peer
):
    """Preserve the previous version's clock lock across a rejected setup."""
    entries = hass.config_entries
    guard = entry.runtime_data.reference_guard
    token = await seed_clock(guard)
    ledger = guard._path.read_bytes()
    assert await entries.async_unload(entry.entry_id)

    valid = {PROFILE: c.T300_READ_ESPHOME_TARGET, MARKER: True, D04: False}
    ambiguous = {**valid, D04: "false"}
    entries.async_update_entry(entry, options=ambiguous)
    assert not await entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.options == ambiguous and not peer.calls
    assert guard._path.read_bytes() == ledger

    # Restore a known, valid menu B selection. It still cannot bypass D06.
    entries.async_update_entry(entry, options=valid)
    assert await entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert runtime.control_capabilities == {"target_temperature"}
    assert runtime.commands.inhibited
    assert runtime.reference_guard.pending["operation_id"] == token
    assert guard._path.read_bytes() == ledger
    assert peer.calls == STARTUP
