"""Disk failures, invalid records and cancellation cannot authorize a SET."""

import asyncio
import json
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import bde_journal, p2_journal
from custom_components.proxon_hesp.bde_journal import BdeJournal
from tests.test_bde_session import (
    begin,
    panel_fixture,  # noqa: F401
)


@pytest.mark.parametrize(
    "key,previous,requested,observed",
    [
        ("mode", "off", "stove", "eco_summer"),
        ("mode", "eco_winter", "eco_summer", "comfort"),
        ("target", 18.0, 30.0, 22.5),
        ("target", 29.5, 18.5, 20.5),
    ],
)
async def test_extended_panel_ranges_survive_restart(
    panel, key, previous, requested, observed
):
    rt, writer, entry, _ = panel
    journal = rt._bde_session.journal
    await journal.reserve(entry, key, requested, previous)
    original = journal.record
    await journal.resolve("passive", observed)
    reopened = BdeJournal()
    await reopened.open(rt.hass, entry)
    assert not reopened.blocked
    assert reopened.record == replace(original, resolution="passive", observed=observed)
    invalid_values = ("bad", 3) if key == "mode" else (17.5, 21, 21.25, 30.5)
    for invalid in invalid_values:
        with pytest.raises(ValueError):
            replace(original, requested=invalid).validate()
        with pytest.raises(ValueError):
            replace(reopened.record, observed=invalid).validate()
    writer.write.assert_not_called()


@pytest.mark.parametrize("key", ["ptc", "cooling"])
async def test_permission_requires_boolean_baseline_and_panel_reconciliation(
    panel, key
):
    rt, writer, entry, _ = panel
    journal = rt._bde_session.journal
    await journal.reserve(entry, key, True, None)
    with pytest.raises(ValueError):
        await journal.finish("confirmed", None)
    with pytest.raises(ValueError):
        await journal.finish("confirmed", None, permission_baseline=0)
    assert journal.blocked and journal.record.previous is None
    await journal.finish("confirmed", None, permission_baseline=False)
    reopened = BdeJournal()
    await reopened.open(rt.hass, entry)
    assert not reopened.blocked and reopened.record.previous is False
    assert reopened.record.status == "confirmed" and reopened.record.requested is True
    await reopened.reserve(entry, key, False, True)
    with pytest.raises(ValueError):
        await reopened.finish("confirmed", None, permission_baseline=False)
    for method in ("passive", "manual"):
        with pytest.raises(ValueError):
            replace(reopened.record, resolution=method, observed=False).validate()
    await reopened.resolve("panel", False)
    assert not reopened.blocked and reopened.record.status == "unconfirmed"
    assert reopened.record.observed is False
    await reopened.reserve(entry, key, False, None)
    await reopened.finish("unchanged", None, permission_baseline=False)
    assert reopened.record.previous is False and reopened.record.status == "unchanged"
    writer.write.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    [
        "truncated",
        "moved",
        "missing",
        "missing-marker",
        "legacy-file-only",
        "wrong-marker-version",
        "invalid",
        "duplicate",
        "extra",
        "incomplete",
        "bad-level",
        "nan",
        "bad-conflict",
        "confirmed-conflict",
    ],
)
async def test_damaged_journal_blocks_writes_after_restart(panel, fault):
    rt, writer, entry, _ = panel
    journal = rt._bde_session.journal
    await journal.reserve(entry, "target", 20.5, 21.0)
    path = journal._path

    def damage():
        data = json.loads(path.read_bytes())
        if fault == "missing":
            path.unlink()
            return
        if fault == "missing-marker":
            p2_journal.marker_path(path).unlink()
            return
        if fault == "legacy-file-only":
            del data["operation_marker"]
        if fault == "wrong-marker-version":
            data["operation_marker"] = True
        if fault == "truncated":
            path.write_bytes(b"{")
            return
        if fault == "duplicate":
            path.write_text('{"status":"confirmed",' + path.read_text()[1:])
            return
        if fault == "moved":
            data["entry_id"] = "another"
        if fault == "invalid":
            data["requested"] = True
        if fault == "extra":
            data["unknown"] = True
        if fault == "incomplete":
            del data["status"]
        if fault == "bad-level":
            data.update(
                key="eco_level",
                requested=2,
                previous=3,
                observed=99,
                resolution="manual",
            )
        if fault == "nan":
            data.update(observed=float("nan"), resolution="passive")
        if fault == "bad-conflict":
            data.update(conflict="unrecognised")
        if fault == "confirmed-conflict":
            data.update(status="confirmed", missing_confirmation=None, conflict="room")
        path.write_text(json.dumps(data))

    await rt.hass.async_add_executor_job(damage)
    reopened = BdeJournal()
    await reopened.open(rt.hass, entry)
    assert reopened.error and reopened.blocked
    rt._bde_session.journal = reopened
    with pytest.raises(HomeAssistantError):
        await rt.async_bde_control("target", 20.5)
    assert rt.get("target_temperature").value == 21.0
    writer.write.assert_not_called()


@pytest.mark.parametrize("outcome", ["aborted", "confirmed", "unconfirmed"])
async def test_pre_conflict_journal_keeps_original_outcome_without_rewrite(
    panel, outcome
):
    rt, writer, entry, _ = panel
    journal = rt._bde_session.journal
    await journal.reserve(entry, "target", 20.5, 21.0)
    if outcome != "unconfirmed":
        await journal.finish(outcome, None)
    path = journal._path
    marker = p2_journal.marker_path(path)

    def previous_format():
        data = json.loads(path.read_bytes())
        del data["conflict"]
        del data["operation_marker"]
        marker.unlink()
        path.write_text(json.dumps(data))
        return path.read_bytes()

    original = await rt.hass.async_add_executor_job(previous_format)
    reopened = BdeJournal()
    await reopened.open(rt.hass, entry)
    assert not reopened.error and reopened.record == journal.record
    assert reopened.blocked is (outcome == "unconfirmed")
    assert await rt.hass.async_add_executor_job(path.read_bytes) == original
    assert not await rt.hass.async_add_executor_job(marker.exists)
    if outcome == "unconfirmed":
        # A later resolution upgrades the record without changing its ID.
        await reopened.resolve("passive", 21.0)
        assert await rt.hass.async_add_executor_job(marker.read_text) == (
            journal.record.operation_id
        )
        migrated = BdeJournal()
        await migrated.open(rt.hass, entry)
        assert not migrated.blocked and migrated.record == reopened.record
    writer.write.assert_not_called()


@pytest.mark.parametrize("old_result", [False, True])
async def test_disk_full_during_reservation_never_starts_pre_read(
    panel, monkeypatch, old_result
):
    rt, writer, entry, simulate = panel
    session = rt._bde_session
    if old_result:
        await session.journal.reserve(entry, "boost", True, False)
        await session.journal.finish("confirmed", None)
    monkeypatch.setattr(
        p2_journal, "write_utf8_file_atomic", Mock(side_effect=OSError())
    )
    with pytest.raises(HomeAssistantError) as error:
        await rt.async_bde_control("target", 20.5)
    assert error.value.translation_key == "bde_control_storage"
    assert rt._bde_session.blocked
    assert rt._bde_session.command_status() == ("storage_error", "target")
    details = session.diagnostics()
    assert details["status"] == "aborted" and details["last_setting"] == "target"
    assert details["operation_id"] is None and details["requested"] is None
    simulate()
    writer.write.assert_not_called()


async def test_failed_outcome_storage_leaves_reservation_on_disk(panel, monkeypatch):
    rt, writer, entry, simulate = panel
    task = await begin(rt)
    monkeypatch.setattr(
        p2_journal, "write_utf8_file_atomic", Mock(side_effect=OSError())
    )
    simulate()
    with pytest.raises(HomeAssistantError) as error:
        await task
    assert error.value.translation_key == "bde_control_storage"
    assert rt._bde_session.blocked
    assert rt._bde_session.command_status() == ("storage_error", "target")
    reopened = BdeJournal()
    await reopened.open(rt.hass, entry)
    assert reopened.blocked and not reopened.error
    details = rt._bde_session.diagnostics()
    assert details["status"] == reopened.record.status == "unconfirmed"
    assert details["operation_id"] == reopened.record.operation_id
    assert details["missing_confirmation"] == "unknown"
    assert sum(c.args[0][0] == 0x31 for c in writer.write.call_args_list) == 1


async def test_cancel_during_reservation_drains_write_before_unload(panel, monkeypatch):
    rt, writer, entry, simulate = panel
    started = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    save = bde_journal._save

    def hold(*args):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        save(*args)

    monkeypatch.setattr(bde_journal, "_save", hold)
    task = asyncio.create_task(rt.async_bde_control("target", 20.5))
    async with asyncio.timeout(5):
        await started.wait()
        task.cancel()
        unload = asyncio.create_task(rt._bde_session.close())
        try:
            simulate()
            await asyncio.sleep(0)
            assert not unload.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await unload
    reopened = BdeJournal()
    await reopened.open(rt.hass, entry)
    assert not reopened.blocked
    assert reopened.record.status == "aborted"
    writer.write.assert_not_called()
