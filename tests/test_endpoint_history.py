"""Unresolved work outlives removal, reconfiguration and partial restores."""

from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.const import (
    CONF_P2_BINDING,
    DOMAIN,
    PROFILE,
    PROFILE_T300,
)
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.endpoint import owns_endpoint
from custom_components.proxon_hesp.endpoint_history import async_foreign_history
from custom_components.proxon_hesp.hesp.transport import ReceiptReader
from custom_components.proxon_hesp.p2_binding import binding_for
from custom_components.proxon_hesp.p2_journal import load_record, marker_path
from custom_components.proxon_hesp.t300_commands import CommandRejected
from tests.test_bde_control_entities import DEFAULT, GRANTS, REF, create_entry, ids
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import COMFORT
from tests.test_clock_sync import OLD
from tests.test_config_flow import INPUT
from tests.test_endpoint_ownership import configure
from tests.test_p2_reconfigure import assert_storage_lock, reserve, stored
from tests.test_t300_control_setup import INTENT, prepare
from tests.test_t300_control_setup import context as context
from tests.test_t300_endpoint_ownership import _duplicate
from tests.test_t300_individual_setup import STARTUP, _controls, _request
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_setup_flow import HESP_PROBE, T300_PROBE


async def removed_panel(hass, kind, host="gateway.test", *, resolved=False):
    old = MockConfigEntry(
        domain=DOMAIN, unique_id="earlier", data={**DEFAULT, "host": host}
    )
    old.add_to_hass(hass)
    journal = await reserve(hass, old, kind)
    if resolved:
        if kind == "bde":
            await journal.resolve("passive", False)
        else:
            await journal.resolve()
    await hass.config_entries.async_remove(old.entry_id)
    assert hass.config_entries.async_get_entry(old.entry_id) is None
    return journal._path


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("target", [PROFILE, PROFILE_T300])
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("gateway.test", "GATEWAY.test."),
        ("::ffff:192.0.2.1", "192.0.2.1"),
        ("192.0.2.015", "192.0.2.13"),
    ],
)
async def test_removed_panel_blocks_new_probe_across_profiles(
    hass, kind, target, before, after
):
    path = await removed_panel(hass, kind, before)
    original = path.read_bytes()
    with patch(HESP_PROBE) as panel, patch(T300_PROBE) as tank:
        result = await configure(hass, {**INPUT, "profile": target, "host": after})
        assert result["reason"] == "endpoint_history"
        panel.assert_not_called()
        tank.assert_not_called()
    assert path.read_bytes() == original


def _renamed_journal(path, changed):
    marker = marker_path(path)
    if changed in ("pair", "marker"):
        marker = marker.rename(marker.with_name(marker.name.upper()))
    if changed in ("pair", "folder"):
        folder = path.parent.rename(path.parent.with_name(path.parent.name.upper()))
        path = folder / path.name
    if changed == "record":
        path = path.rename(path.with_name("LATEST.JSON"))
    return {p: p.read_bytes() for p in (path, marker)}


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("target", [PROFILE, PROFILE_T300])
async def test_case_changed_orphan_pair_stops_new_probe(hass, kind, target):
    path = await removed_panel(hass, kind)
    saved = await hass.async_add_executor_job(_renamed_journal, path, "pair")
    with (
        patch(HESP_PROBE) as panel,
        patch(T300_PROBE) as tank,
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await configure(hass, {**INPUT, "profile": target})
        panel.assert_not_called()
        tank.assert_not_called()
        assert result["reason"] == "endpoint_history"
    assert {p: p.read_bytes() for p in saved} == saved


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("changed", ["pair", "marker", "folder", "record"])
async def test_registered_owner_rejects_case_changed_journal(hass, kind, changed):
    item = stored(hass)
    path = (await reserve(hass, item, kind))._path
    saved = await hass.async_add_executor_job(_renamed_journal, path, changed)
    with pytest.raises((ValueError, FileNotFoundError)):
        await hass.async_add_executor_job(load_record, path)
    assert not await async_foreign_history(hass, ("gateway.test", 4197), None)
    with patch(HESP_PROBE) as probe:
        await assert_storage_lock(hass, item, kind, probe)
    assert {p: p.read_bytes() for p in saved} == saved


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("target", [PROFILE, PROFILE_T300])
async def test_orphan_marker_alone_stops_a_new_probe(hass, kind, target):
    path = await removed_panel(hass, kind)
    marker = marker_path(path)
    original = await hass.async_add_executor_job(marker.read_bytes)
    await hass.async_add_executor_job(path.unlink)
    await hass.async_add_executor_job(path.parent.rmdir)
    with patch(HESP_PROBE) as panel, patch(T300_PROBE) as tank:
        result = await configure(hass, {**INPUT, "profile": target})
        assert result["reason"] == "endpoint_history"
        panel.assert_not_called()
        tank.assert_not_called()
    assert await hass.async_add_executor_job(marker.read_bytes) == original
    assert not await hass.async_add_executor_job(path.parent.exists)


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("marker_only", [False, True])
async def test_restored_panel_can_observe_but_cannot_replace_the_owner(
    hass, monkeypatch, kind, marker_only
):
    path = await removed_panel(hass, kind)
    marker = marker_path(path)
    saved = await hass.async_add_executor_job(marker.read_bytes)
    original = await hass.async_add_executor_job(path.read_bytes)
    if marker_only:
        await hass.async_add_executor_job(path.unlink)
        await hass.async_add_executor_job(path.parent.rmdir)
    writer = Mock()
    writer.is_closing.return_value = False

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        writer_callback(writer)
        reader = ReceiptReader()
        reader.feed_data(b"".join(cycle(COMFORT)) + OLD)
        yield reader

    monkeypatch.setattr(coordinator, "open_receiver", receiver)
    options = {REF: True, GRANTS["boost"]: True}
    new = create_entry(hass, options)
    assert await hass.config_entries.async_setup(new.entry_id)
    try:
        await hass.async_block_till_done()
        rt = new.runtime_data
        assert rt.get("fan_level").value == 3 and rt.clock.latest is not None
        assert not owns_endpoint(hass, new)
        assert new.options == {**options, CONF_P2_BINDING: binding_for(new)}
        assert hass.states.is_state(ids(hass)["boost"], "unavailable")
        assert (
            ir.async_get(hass)
            .async_get_issue(DOMAIN, f"endpoint_history_{new.entry_id}")
            .translation_key
            == "endpoint_history"
        )
        report = await async_get_config_entry_diagnostics(hass, new)
        assert report["endpoint_history_blocked"] is True
        assert str(path) not in str(report)
        with pytest.raises(HomeAssistantError):
            await rt.async_bde_control("boost", True)
        with pytest.raises(HomeAssistantError, match="connection_changed"):
            await rt.sync_clock()
        assert rt._bde_session.journal.record is rt.clock.journal.record is None
        writer.write.assert_not_called()
    finally:
        await hass.config_entries.async_unload(new.entry_id)
    await hass.config_entries.async_remove(new.entry_id)
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"endpoint_history_{new.entry_id}"
    )
    assert issue is None
    assert await hass.async_add_executor_job(marker.read_bytes) == saved
    if marker_only:
        assert not await hass.async_add_executor_job(path.parent.exists)
    else:
        assert await hass.async_add_executor_job(path.read_bytes) == original


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize(
    "fault", ["marker", "ledger", "damaged_marker", "damaged_ledger"]
)
async def test_partial_tank_history_protects_only_its_identifiable_port(
    context, registered, fault
):
    hass, item, ledger, marker = context
    owner = await prepare(context)
    await owner.guard.arm(INTENT)
    if registered:
        hass.config_entries.async_update_entry(item, data={**item.data, "port": 4197})
    else:
        await hass.config_entries.async_remove(item.entry_id)
    path = marker if "marker" in fault else ledger
    if fault.startswith("damaged"):
        path.write_bytes(b"partial")
    else:
        path.unlink()
    before = {p: p.read_bytes() for p in (marker, ledger) if p.exists()}
    assert await async_foreign_history(hass, ("synthetic.test", 4196), None)
    assert not await async_foreign_history(hass, ("other.test", 4196), None)
    assert not await async_foreign_history(hass, ("synthetic.test", 4198), None)
    assert before == {p: p.read_bytes() for p in (marker, ledger) if p.exists()}


@pytest.mark.parametrize("host", ["192.0.2.1", "::ffff:192.0.2.1", "2001:db8::1"])
async def test_removed_tank_assignment_uses_normalized_ip_on_both_profiles(
    context, host
):
    hass, item, _, _ = context
    hass.config_entries.async_update_entry(item, data={**item.data, "host": host})
    owner = await prepare(context)
    await owner.guard.arm(INTENT)
    await hass.config_entries.async_remove(item.entry_id)
    canonical = "2001:db8::1" if host.startswith("2001") else "192.0.2.1"
    assert await async_foreign_history(hass, (canonical, 4196), None)
    assert not await async_foreign_history(hass, (canonical, 4197), None)


async def test_closed_tank_does_not_transfer_controls_or_inhibit_new_setup(context):
    hass, item, ledger, marker = context
    owner = await prepare(context)
    token = await owner.guard.arm(INTENT)
    await owner.guard.resolve(
        token, {"after_raw": 1, "acknowledged": True, "error_code": None}
    )
    saved = ledger.read_bytes(), marker.read_bytes()
    await hass.config_entries.async_remove(item.entry_id)
    with (
        patch(T300_PROBE) as probe,
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await configure(hass, {**item.data, "name": "New"})
        assert result["type"] == "create_entry"
        assert result["result"].entry_id != item.entry_id
        assert not result["result"].options
        probe.assert_awaited_once()
    assert (ledger.read_bytes(), marker.read_bytes()) == saved


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("resolved", [False, True])
async def test_different_port_or_already_reconciled_never_adopts_an_old_record(
    hass, kind, resolved
):
    path = await removed_panel(hass, kind, resolved=resolved)
    original = path.read_bytes()
    with (
        patch(HESP_PROBE) as probe,
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await configure(hass, {**INPUT, "port": 4196 if resolved else 4197})
        assert result["type"] == "create_entry"
        assert not result["result"].options
        probe.assert_awaited_once()
    assert path.read_bytes() == original


@pytest.mark.parametrize("reconfigure", [True, False])
async def test_journal_restored_while_probe_is_pending(hass, reconfigure):
    original = {**DEFAULT, "port": 4296}
    current = None
    if reconfigure:
        current = MockConfigEntry(domain=DOMAIN, unique_id="current", data=original)
        current.add_to_hass(hass)

    async def restore(*_):
        await removed_panel(hass, "bde")

    with patch(HESP_PROBE, side_effect=restore):
        assert (await configure(hass, INPUT, current))["reason"] == "endpoint_history"
    if current:
        assert current.data == original


@pytest.mark.parametrize("kind", ["bde", "clock"])
async def test_missing_record_in_orphan_directory_is_not_an_empty_install(hass, kind):
    path = await removed_panel(hass, kind)
    path.unlink()
    assert await async_foreign_history(hass, ("gateway.test", 4196), None)
    assert not path.exists()


async def test_deleted_tank_with_uncertain_pv_change_cannot_grant_new_boost(
    hass, entry, peer
):
    peer.lose_echo = True
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": _controls(hass, entry)["pv_priority_configured"]},
            blocking=True,
        )
    assert error.value.translation_key == "t300_register_pending"
    pending = entry.runtime_data.reference_guard.pending
    assert pending is not None
    peer.lose_echo = False
    root = Path(hass.config.path(DOMAIN))
    ledger = root / f"t300-writes-{entry.entry_id}.jsonl"
    marker = root / f"t300-write-guard-created-{entry.entry_id}.json"
    original = (ledger.read_bytes(), marker.read_bytes())
    await hass.config_entries.async_remove(entry.entry_id)
    assert hass.config_entries.async_get_entry(entry.entry_id) is None
    peer.calls.clear()
    with patch(HESP_PROBE) as p2, patch(T300_PROBE) as tank:
        for profile in (PROFILE, PROFILE_T300):
            data = {**entry.data, "name": "New", "unit_id": 21, "profile": profile}
            assert (await configure(hass, data))["reason"] == "endpoint_history"
        p2.assert_not_called()
        tank.assert_not_called()
    assert not await async_foreign_history(hass, ("synthetic.invalid", 4197), None)
    new = _duplicate(hass, entry)
    assert await hass.config_entries.async_setup(new.entry_id)
    try:
        assert peer.calls == STARTUP
        other = new.runtime_data
        assert other.reported_values["software"] == "0038"
        assert other.commands.inhibited and not _controls(hass, new)
        assert other.reference_guard.pending is None
        assert not owns_endpoint(hass, new)
        peer.calls.clear()
        with pytest.raises(CommandRejected):
            await _request(other, "boost_configured")
        assert not peer.calls
        assert (ledger.read_bytes(), marker.read_bytes()) == original
    finally:
        await hass.config_entries.async_unload(new.entry_id)
