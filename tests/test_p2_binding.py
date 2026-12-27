"""Exercise P2 identity changes through the HA entry lifecycle without sockets."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import Mock, patch

import pytest

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.bde_controls import bde_permissions
from custom_components.proxon_hesp.endpoint import owns_endpoint
from custom_components.proxon_hesp.p2_binding import binding_for
from tests.test_bde_control_entities import (
    ALL,
    DEFAULT,
    GRANTS,
    MENU,
    REF,
    create_entry,
    edit,
)
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import COMFORT
from tests.test_p2_reconfigure import completed

KEEP = {c.CONF_EVENT_CAPTURE: True, c.CONF_CAPTURE_DURATION: 60}
LEGACY = {
    **KEEP,
    REF: True,
    **ALL,
    c.CONF_AUTO_CLOCK_SYNC: True,
    c.CONF_RECONNECT_CLOCK_SYNC: True,
}
PIN = c.CONF_P2_BINDING


@pytest.fixture
async def panel(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, LEGACY)
    writers = []

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        writer = Mock()
        writer.is_closing.return_value = False
        writers.append(writer)
        writer_callback(writer)
        reader = asyncio.StreamReader()
        reader.feed_data(b"".join(cycle(COMFORT)))
        yield reader

    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        yield entry
        if entry.state.value == "loaded":
            assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert writers
        for writer in writers:
            writer.write.assert_not_called()


async def setup(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def assert_passive(entry):
    runtime = entry.runtime_data
    assert runtime.connected
    assert runtime.get("operating_mode").value == "comfort"
    assert entry.options == KEEP
    assert not runtime.bde_permissions
    assert not runtime.clock.control_available
    assert not runtime._bde_session.reference


@pytest.mark.parametrize("unloaded", [False, True])
@pytest.mark.parametrize("change", [{"port": 4296}, {"host": "second.test"}])
async def test_moving_directly_needs_new_selection_and_grants(
    hass, panel, unloaded, change
):
    """Cover both live HA updates and a changed address in a restored entry."""
    entry = panel
    record = (await completed(hass, entry, "bde")).record
    await setup(hass, entry)
    original = {**LEGACY, PIN: binding_for(entry)}
    assert entry.options == original
    assert entry.runtime_data.bde_permissions == set(GRANTS)
    assert hass.config_entries.async_update_entry(entry, title="Renamed")
    await hass.async_block_till_done()
    assert entry.options == original
    assert entry.runtime_data.clock.control_available
    lock = entry.runtime_data.config_update_lock
    if unloaded:
        assert await hass.config_entries.async_unload(entry.entry_id)
    async with lock:
        assert hass.config_entries.async_update_entry(entry, data={**DEFAULT, **change})
        # The listener has not yet been able to clear the original permissions.
        assert entry.options == original
        assert not bde_permissions(entry)
        assert not owns_endpoint(hass, entry)
    if unloaded:
        await setup(hass, entry)
    else:
        await hass.async_block_till_done()
    assert_passive(entry)
    assert entry.runtime_data._bde_session.journal.record == record
    await edit(hass, entry, {GRANTS["boost"]: True})
    assert entry.options[PIN] == binding_for(entry) != original[PIN]
    assert entry.runtime_data.bde_permissions == {"boost"}
    assert c.CONF_AUTO_CLOCK_SYNC not in entry.options
    assert c.CONF_RECONNECT_CLOCK_SYNC not in entry.options
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.bde_permissions == {"boost"}
    assert entry.runtime_data._bde_session.journal.record == record


async def test_old_unbound_selection_with_foreign_completed_operation(hass, panel):
    await completed(hass, panel, "bde")
    hass.config_entries.async_update_entry(panel, data={**DEFAULT, "port": 4296})
    await setup(hass, panel)
    assert_passive(panel)


async def test_unreadable_history_does_not_certify_an_old_selection(hass, panel):
    await completed(hass, panel, "bde")
    hass.config_entries.async_update_entry(panel, data={**DEFAULT, "port": 4296})
    with patch("custom_components.proxon_hesp.bde_journal._load", side_effect=OSError):
        await setup(hass, panel)
        assert panel.options == LEGACY
        assert panel.runtime_data._bde_session.blocked
    assert await hass.config_entries.async_reload(panel.entry_id)
    await hass.async_block_till_done()
    assert_passive(panel)


async def test_failed_calendar_check_defers_migration(hass, panel):
    with patch(
        "custom_components.proxon_hesp.clock_journal._load", side_effect=OSError
    ):
        await setup(hass, panel)
        assert panel.options == LEGACY
        assert panel.runtime_data.clock.journal.blocked
    assert await hass.config_entries.async_reload(panel.entry_id)
    await hass.async_block_till_done()
    assert panel.options == {**LEGACY, PIN: binding_for(panel)}


async def test_move_during_startup_requires_new_history_check(hass):
    entry = create_entry(hass, LEGACY)

    async def move(*_):
        hass.config_entries.async_update_entry(entry, data={**DEFAULT, "port": 4296})

    with (
        patch("custom_components.proxon_hesp.async_check_history", side_effect=move),
        patch("custom_components.proxon_hesp.coordinator.open_receiver") as receiver,
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        receiver.assert_not_called()
        assert entry.state.value == "setup_retry"
        assert entry.options == KEEP
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("invalid", [False, None, "malformed", "0" * 64])
async def test_broken_binding_never_migrates_as_legacy(hass, panel, invalid):
    hass.config_entries.async_update_entry(panel, options={**LEGACY, PIN: invalid})
    await setup(hass, panel)
    assert_passive(panel)


@pytest.mark.parametrize("legacy", [False, True])
async def test_capture_edit_before_setup_does_not_transfer_clock_or_controls(
    hass, panel, legacy
):
    """A disabled entry may be configured before opening its old journal."""
    await completed(hass, panel, "bde")
    if not legacy:
        hass.config_entries.async_update_entry(
            panel, options={**LEGACY, PIN: binding_for(panel)}
        )
    hass.config_entries.async_update_entry(panel, data={**DEFAULT, "port": 4296})
    flow = hass.config_entries.options
    form = await flow.async_init(panel.entry_id)
    assert form["data_schema"]({})[REF] is legacy
    result = await flow.async_configure(form["flow_id"], {c.CONF_CAPTURE_DURATION: 90})
    assert result["type"] == "create_entry"
    assert PIN not in panel.options
    await setup(hass, panel)
    assert not panel.options.get(REF)
    assert not panel.runtime_data.bde_permissions
    assert not panel.runtime_data.clock.control_available
    assert panel.options[c.CONF_CAPTURE_DURATION] == 90
    assert panel.options[c.CONF_EVENT_CAPTURE] is True
    assert PIN not in panel.options


async def test_stale_form_cannot_move_grants_to_a_different_identity(hass, panel):
    await setup(hass, panel)
    flow = hass.config_entries.options
    form = await flow.async_init(panel.entry_id)
    settings = await flow.async_configure(form["flow_id"], {REF: True, MENU: True})
    assert settings["step_id"] == "bde_controls"
    hass.config_entries.async_update_entry(panel, unique_id="replacement")
    result = await flow.async_configure(settings["flow_id"], ALL)
    assert result["reason"] == "options_changed"
    await hass.async_block_till_done()
    assert_passive(panel)
