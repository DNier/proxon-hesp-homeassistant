"""HA reconfiguration must not detach the T300 command history from its unit."""

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_control_setup import async_load_control_guard
from tests.test_endpoint_ownership import configure
from tests.test_t300_control_setup import INTENT, prepare
from tests.test_t300_control_setup import context as context
from tests.test_t300_individual_setup import _controls
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_setup_flow import T300_PROBE

LOCKED = {"base": "t300_binding_locked"}
CHANGES = [{"port": 4197}, {"host": "other.invalid"}, {"unit_id": 21}]


async def _revoke(hass, item):
    flow = hass.config_entries.options
    fid = (await flow.async_init(item.entry_id))["flow_id"]
    await flow.async_configure(
        fid, {c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE}
    )
    await flow.async_configure(fid, {c.CONF_T300_CONTROL_SETTINGS: []})
    result = await flow.async_configure(fid, {"confirm": True})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()


@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("revoke", [False, True])
async def test_guarded_entry_cannot_release_its_gateway(
    hass, entry, peer, tmp_path, change, pending, revoke
):
    guard = entry.runtime_data.reference_guard
    if pending:
        peer.lose_echo = True
        entity = _controls(hass, entry)["pv_priority_configured"]
        with pytest.raises(HomeAssistantError) as err:
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": entity}, blocking=True
            )
        assert err.value.translation_key == "t300_register_pending"
        peer.lose_echo = False
    if revoke:
        await _revoke(hass, entry)
    peer.calls.clear()
    runtime = entry.runtime_data
    before = dict(entry.data)
    options = dict(entry.options)
    files = list((tmp_path / c.DOMAIN).glob("t300-write*"))
    assert len(files) == 2
    saved = [p.read_bytes() for p in files]
    with patch(T300_PROBE) as probe:
        result = await configure(hass, {**before, **change, "name": "Changed"}, entry)
        assert result["errors"] == LOCKED
        assert entry.data == before and entry.options == options
        assert entry.runtime_data is runtime and entry.state is ConfigEntryState.LOADED
        assert (guard.pending is not None) is pending
        assert runtime.reference_guard.pending == guard.pending
        duplicate = await configure(hass, {**before, "name": "Second"})
        assert duplicate["reason"] == "already_configured"
        probe.assert_not_called()
    assert [p.read_bytes() for p in files] == saved
    assert not peer.calls


@pytest.mark.parametrize("disabled", [False, True])
@pytest.mark.parametrize("missing", ["none", "option", "ledger", "marker", "both"])
async def test_unloaded_history_cannot_be_moved(context, disabled, missing):
    hass, item, ledger, marker = context
    await prepare(context)
    options = {} if missing == "option" else {c.CONF_T300_CONTROL_GUARD_CREATED: True}
    hass.config_entries.async_update_entry(item, options=options)
    if disabled:
        await hass.config_entries.async_set_disabled_by(
            item.entry_id, ConfigEntryDisabler.USER
        )
    if missing in ("ledger", "both"):
        ledger.unlink()
    if missing in ("marker", "both"):
        marker.unlink()
    before = dict(item.data)
    with (
        patch(T300_PROBE) as probe,
        patch.object(hass.config_entries, "async_schedule_reload") as reload,
    ):
        result = await configure(hass, {**before, "port": 4197, "name": "New"}, item)
        assert result["errors"] == LOCKED
        probe.assert_not_called()
        reload.assert_not_called()
    assert item.data == before and item.options == options
    assert ledger.exists() == (missing not in ("ledger", "both"))
    assert marker.exists() == (missing not in ("marker", "both"))


@pytest.mark.parametrize("change", CHANGES)
async def test_restoring_exact_original_binding_keeps_stop_and_pending(context, change):
    hass, item, ledger, marker = context
    owner = await prepare(context)
    await owner.guard.arm(INTENT)
    saved = ledger.read_bytes(), marker.read_bytes()
    original = {**item.data, "host": item.data["host"].lower()}
    options = {**item.options, c.CONF_T300_REFERENCE_STOPPED: True}
    hass.config_entries.async_update_entry(
        item, data={**original, **change}, options=options
    )
    await hass.config_entries.async_set_disabled_by(
        item.entry_id, ConfigEntryDisabler.USER
    )
    with (
        patch(T300_PROBE) as probe,
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await configure(hass, {**original, "name": "Original"}, item)
        assert result["reason"] == "reconfigure_successful"
        assert probe.await_count == int("unit_id" not in change)
    assert item.data == original and item.options == options
    assert item.disabled_by is ConfigEntryDisabler.USER
    guard = await async_load_control_guard(hass, item)
    assert guard.pending == owner.guard.pending
    assert (ledger.read_bytes(), marker.read_bytes()) == saved


@pytest.mark.parametrize(
    "grant",
    [
        {c.CONF_T300_LEGIONELLA_CONTROL: True},
        {c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True},
        {c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_COMBINED},
        {
            c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
            c.CONF_T300_CONTROL_SETTINGS: ["boost_configured"],
        },
    ],
)
async def test_uninitialized_grants_do_not_move_with_a_connection(context, grant):
    hass, item, ledger, marker = context
    hass.config_entries.async_update_entry(item, options=grant)
    before = dict(item.data)
    with patch(T300_PROBE) as probe:
        result = await configure(hass, {**before, "port": 4197, "name": "New"}, item)
        assert result["errors"] == {"base": "t300_revoke_before_move"}
        probe.assert_not_called()
    assert item.data == before and item.options == grant
    assert not ledger.exists() and not marker.exists()


@pytest.mark.parametrize("with_grant", [False, True])
async def test_stopped_unmarked_entry_retains_stop(context, with_grant):
    hass, item, ledger, marker = context
    before = dict(item.data)
    options = {
        c.CONF_T300_REFERENCE_STOPPED: True,
        c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
        c.CONF_T300_CONTROL_SETTINGS: ["boost_configured"] if with_grant else [],
    }
    hass.config_entries.async_update_entry(item, options=options)
    with (
        patch(T300_PROBE) as probe,
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await configure(hass, {**before, "port": 4197, "name": "New"}, item)
        if with_grant:
            assert result["errors"] == {"base": "t300_revoke_before_move"}
            assert item.data == before
            probe.assert_not_called()
        else:
            assert result["reason"] == "reconfigure_successful"
            assert item.data["port"] == 4197
            probe.assert_awaited_once()
    assert item.options == options
    assert not ledger.exists() and not marker.exists()


@pytest.mark.parametrize(
    "during", ["grant", "journal", "disabled", "title", "unchanged"]
)
async def test_recheck_while_probe_is_in_progress(context, during):
    hass, item, ledger, marker = context
    hass.config_entries.async_update_entry(item, options={})
    before = dict(item.data)

    async def probe(*args):
        if during == "unchanged":
            return
        if during == "disabled":
            await hass.config_entries.async_set_disabled_by(
                item.entry_id, ConfigEntryDisabler.USER
            )
            return
        if during == "title":
            hass.config_entries.async_update_entry(item, title="Concurrent rename")
            return
        hass.config_entries.async_update_entry(
            item, options={c.CONF_T300_LEGIONELLA_CONTROL: True}
        )
        if during == "journal":
            # Simulate creation before HA persisted the flag in its options.
            await prepare(context)
            hass.config_entries.async_update_entry(item, options={})

    with (
        patch(T300_PROBE, side_effect=probe) as request,
        patch.object(hass.config_entries, "async_schedule_reload") as reload,
    ):
        result = await configure(hass, {**before, "port": 4197, "name": "New"}, item)
        request.assert_awaited_once()
        if during == "unchanged":
            assert result["reason"] == "reconfigure_successful"
            assert item.data["port"] == 4197
            reload.assert_called_once()
        else:
            assert item.data == before
            reload.assert_not_called()
            if during == "journal":
                assert result["errors"] == LOCKED
            else:
                assert result["errors"] == {"base": "t300_binding_changed"}
                if during == "grant":
                    assert item.options[c.CONF_T300_LEGIONELLA_CONTROL] is True
                elif during == "title":
                    assert item.title == "Concurrent rename"
                else:
                    assert item.disabled_by is ConfigEntryDisabler.USER
    assert (ledger.exists(), marker.exists()) == (during == "journal",) * 2
