"""An options save racing the first T300 refresh or platform registration."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300 import T300Coordinator
from custom_components.proxon_hesp.t300_commands import CommandRejected
from tests.test_t300_control_setup import INTENT
from tests.test_t300_individual_setup import STARTUP, _controls, _request
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_inflight_permissions import _journal
from tests.test_t300_optin_setup import setup_state as setup_state


async def _change(hass, item, selection):
    assert item.state is ConfigEntryState.SETUP_IN_PROGRESS
    options = hass.config_entries.options
    fid = (await options.async_init(item.entry_id))["flow_id"]
    await options.async_configure(fid, {})
    review = await options.async_configure(fid, selection)
    assert review["step_id"] == "t300_controls"
    saved = await options.async_configure(fid, {"confirm": True})
    assert saved["type"] == "create_entry"


def _interrupt(hass, monkeypatch, phase, change):
    """Apply one reviewed change before the setup listener exists."""
    retired = []
    forward = hass.config_entries.async_forward_entry_setups
    refresh = T300Coordinator.async_config_entry_first_refresh

    async def once(runtime):
        if not retired:
            retired.append(runtime)
            await change(runtime)

    async def after_forward(item, platforms):
        await forward(item, platforms)
        await once(item.runtime_data)

    async def after_refresh(runtime):
        if phase == "reading":
            read = runtime.unit.read_input_registers

            async def first_word(*args):
                result = await read(*args)
                await once(runtime)
                return result

            monkeypatch.setattr(runtime.unit, "read_input_registers", first_word)
        await refresh(runtime)
        await once(runtime)

    if phase == "platforms":
        monkeypatch.setattr(
            hass.config_entries, "async_forward_entry_setups", after_forward
        )
    else:
        monkeypatch.setattr(
            T300Coordinator, "async_config_entry_first_refresh", after_refresh
        )
    return retired


async def _finish_setup(hass, item, phase):
    await hass.async_block_till_done()
    if phase != "platforms":
        assert item.state is ConfigEntryState.SETUP_RETRY
        async_fire_time_changed(hass, datetime.now(UTC) + timedelta(seconds=15))
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("phase", ["platforms", "refresh", "reading"])
async def test_basic_revoke_during_setup(hass, setup_state, monkeypatch, phase):
    item = setup_state.entry(enabled=True)

    async def revoke(runtime):
        await _change(hass, item, {"remove_legionella": True})

    retired = _interrupt(hass, monkeypatch, phase, revoke)
    await hass.config_entries.async_setup(item.entry_id)
    await _finish_setup(hass, item, phase)
    (old,) = retired
    assert old.closing and not old.unit.connected and old.commands.inhibited
    assert not item.options[c.CONF_T300_LEGIONELLA_CONTROL]
    assert item.state is ConfigEntryState.LOADED
    assert item.runtime_data is not old and not item.runtime_data.control_capabilities
    assert not _controls(hass, item)
    assert len(setup_state.ports) == 2
    assert [port.strict for port in setup_state.ports] == [True, False]
    assert all(port.writes == 0 for port in setup_state.ports)


@pytest.mark.parametrize("phase", ["platforms", "refresh", "reading"])
@pytest.mark.parametrize("rights", [[], ["boost_configured"]], ids=["read", "one"])
async def test_extended_revoke_during_setup(
    hass, entry, peer, monkeypatch, tmp_path, phase, rights
):
    registry = er.async_get(hass)
    saved = _journal(tmp_path)
    original = {
        key: (eid, registry.async_get(eid).id)
        for key, eid in _controls(hass, entry).items()
    }

    async def revoke(runtime):
        await _change(hass, entry, {c.CONF_T300_CONTROL_SETTINGS: rights})

    retired = _interrupt(hass, monkeypatch, phase, revoke)
    await hass.config_entries.async_reload(entry.entry_id)
    await _finish_setup(hass, entry, phase)
    (old,) = retired
    assert old.closing and not old.unit.connected and old.commands.inhibited
    assert c.CONF_T300_REFERENCE_STOPPED not in entry.options
    assert entry.state is ConfigEntryState.LOADED
    new = entry.runtime_data
    assert new is not old and new.control_capabilities == set(rights)
    assert _controls(hass, entry) == {key: original[key][0] for key in rights}
    assert all(registry.async_get(eid).id == rid for eid, rid in original.values())
    with pytest.raises(CommandRejected):
        await _request(old, "display_standby")
    with pytest.raises(CommandRejected):
        await _request(new, "display_standby")
    assert _journal(tmp_path) == saved
    assert peer.calls == (STARTUP[:1] if phase == "reading" else STARTUP) + STARTUP


async def test_revoke_with_open_journal_and_restore_grants(
    hass, entry, peer, monkeypatch, tmp_path
):
    guard = entry.runtime_data.reference_guard
    token = await guard.arm(INTENT)
    saved = _journal(tmp_path)

    async def revoke(runtime):
        await _change(hass, entry, {c.CONF_T300_CONTROL_SETTINGS: []})

    _interrupt(hass, monkeypatch, "platforms", revoke)
    await hass.config_entries.async_reload(entry.entry_id)
    await _finish_setup(hass, entry, "platforms")
    reader = entry.runtime_data
    assert reader.reference_read_only
    assert reader.reference_guard.pending["operation_id"] == token
    assert not _controls(hass, entry)
    assert peer.calls == STARTUP * 2
    # This second edit needs the normal listener on the replacement owner.
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {})
    await flow.async_configure(fid, {"t300_select_all": True})
    result = await flow.async_configure(fid, {"confirm": True})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    owner = entry.runtime_data
    assert owner is not reader and owner.commands.inhibited
    assert owner.reference_guard.pending == guard.pending
    assert not _controls(hass, entry)
    assert _journal(tmp_path) == saved
    assert peer.calls == STARTUP * 3


async def test_restored_connection_still_needs_a_new_owner(
    hass, entry, peer, monkeypatch, tmp_path
):
    """The final address matches, but the coordinator held the old data object."""
    saved = _journal(tmp_path)
    original = entry.data

    async def restore(runtime):
        for host in ("other.invalid", original["host"]):
            assert hass.config_entries.async_update_entry(
                entry, data={**original, "host": host}
            )
        assert entry.data == original and entry.data is not original

    retired = _interrupt(hass, monkeypatch, "platforms", restore)
    await hass.config_entries.async_reload(entry.entry_id)
    await _finish_setup(hass, entry, "platforms")
    (old,) = retired
    assert old.closing and old.commands.inhibited and not old.unit.connected
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not old and entry.runtime_data._control_owner_current()
    assert _journal(tmp_path) == saved
    assert peer.calls == STARTUP * 2


async def test_revoke_cannot_hide_failed_close(
    hass, entry, peer, monkeypatch, tmp_path
):
    """Do not open a second connection if cleanup is uncertain."""
    saved = _journal(tmp_path)

    async def revoke(runtime):
        await _change(hass, entry, {c.CONF_T300_CONTROL_SETTINGS: []})
        close = runtime.unit.close

        async def fail_close():
            await close()
            raise OSError("uncertain close")

        monkeypatch.setattr(runtime.unit, "close", fail_close)

    retired = _interrupt(hass, monkeypatch, "refresh", revoke)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    (old,) = retired
    assert old.closing and old.commands.inhibited
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.options[c.CONF_T300_REFERENCE_STOPPED] is True
    assert not _controls(hass, entry)
    assert _journal(tmp_path) == saved
    assert peer.calls == STARTUP
