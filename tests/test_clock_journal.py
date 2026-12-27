"""Offline interlocks for calendar adjustments, including restarts and I/O races."""

import asyncio
import json
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from custom_components.proxon_hesp import clock_journal, p2_journal
from custom_components.proxon_hesp.clock_journal import ClockJournal
from custom_components.proxon_hesp.const import CONF_PROFILE, PROFILE

WHEN = datetime(2027, 3, 28, 4, 15, 12, 345678, tzinfo=ZoneInfo("Europe/Berlin"))


@pytest.fixture
def entry(hass, tmp_path, monkeypatch):
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    return SimpleNamespace(
        entry_id="test-clock",
        unique_id="panel-1",
        data={"host": "panel.test", "port": 4196, CONF_PROFILE: PROFILE},
    )


async def reopen(hass, entry):
    journal = ClockJournal()
    await journal.open(hass, entry)
    return journal


async def test_restart_blocks_replay_and_preserves_passive_resolution(hass, entry):
    journal = await reopen(hass, entry)
    assert not journal.blocked and journal.record is None
    await journal.reserve(entry, WHEN, "manual")
    pending = journal.record
    assert pending.matches(entry)
    assert pending.target == "2027-03-28T04:15:12.345678+02:00"
    assert pending.status == "unconfirmed" and not pending.resolved
    journal = await reopen(hass, entry)
    assert journal.blocked and not journal.error and journal.record == pending
    for source in ("manual", "reconnect", "initial", "dst"):
        with pytest.raises(ValueError):
            await journal.reserve(entry, WHEN + timedelta(days=1), source)
    with pytest.raises(ValueError):
        await journal.finish("confirmed")
    await journal.resolve()
    journal = await reopen(hass, entry)
    assert not journal.blocked
    assert journal.record.resolved and journal.record.status == "unconfirmed"
    assert journal.record.operation_id == pending.operation_id
    with pytest.raises(ValueError):
        await journal.resolve()
    await journal.reserve(entry, WHEN, "manual")
    assert journal.record.operation_id != pending.operation_id


@pytest.mark.parametrize("source", ["dst", "initial", "scheduled_button", "reconnect"])
@pytest.mark.parametrize("status", ["confirmed", "aborted"])
async def test_daily_limit_survives_other_actions_and_restart(
    hass, entry, source, status
):
    journal = await reopen(hass, entry)
    assert not journal.automatic_attempted(WHEN)
    await journal.reserve(entry, WHEN, source)
    await journal.finish(status)
    journal = await reopen(hass, entry)
    assert journal.record.status == status and not journal.record.resolved
    assert not journal.blocked and journal.automatic_attempted(WHEN)
    for other in ("reconnect", "reconnect", "manual"):
        await journal.reserve(entry, WHEN + timedelta(hours=1), other)
        await journal.finish("confirmed")
    journal = await reopen(hass, entry)
    for same_day in ("initial", "dst", "scheduled_button"):
        with pytest.raises(ValueError):
            await journal.reserve(entry, WHEN.replace(hour=23), same_day)
    midnight = WHEN.replace(day=29, hour=0, minute=0)
    assert not journal.automatic_attempted(midnight)
    await journal.reserve(entry, midnight, "initial")


@pytest.mark.parametrize("saved_day", [None, "2027-03-27", "2027-03-29"])
async def test_old_reconnect_keeps_daily_limit_without_rewriting_history(
    hass, entry, saved_day
):
    journal = await reopen(hass, entry)
    await journal.reserve(entry, WHEN, "reconnect")
    path = journal._path
    marker = p2_journal.marker_path(path)

    def old_format():
        data = json.loads(path.read_bytes())
        data["automatic_day"] = saved_day
        del data["operation_marker"]
        marker.unlink()
        contents = json.dumps(data).encode()
        path.write_bytes(contents)
        return contents

    original = await hass.async_add_executor_job(old_format)
    journal = await reopen(hass, entry)
    assert journal.blocked and journal.record.automatic_day == saved_day
    assert journal.automatic_attempted(WHEN)
    assert await hass.async_add_executor_job(path.read_bytes) == original
    assert not await hass.async_add_executor_job(marker.exists)
    operation = journal.record.operation_id
    await journal.resolve()
    assert await hass.async_add_executor_job(marker.read_text) == operation
    journal = await reopen(hass, entry)
    assert not journal.blocked and journal.record.operation_id == operation
    with pytest.raises(ValueError, match="already attempted"):
        await journal.reserve(entry, WHEN, "dst")
    await journal.reserve(entry, WHEN + timedelta(minutes=1), "manual")
    await journal.finish("confirmed")
    restored = await reopen(hass, entry)
    assert restored.automatic_attempted(WHEN)
    assert restored.automatic_attempted(WHEN + timedelta(days=1)) == (
        saved_day == "2027-03-29"
    )


async def test_manual_correction_alone_does_not_consume_the_schedule(hass, entry):
    journal = await reopen(hass, entry)
    await journal.reserve(entry, WHEN, "manual")
    await journal.finish("confirmed")
    assert not (await reopen(hass, entry)).automatic_attempted(WHEN)


async def test_invalid_requests_do_not_overwrite_pending_state(hass, entry):
    journal = await reopen(hass, entry)
    for target, source in (
        (WHEN, "other"),
        (WHEN.replace(tzinfo=None), "manual"),
        (WHEN.replace(year=1999), "dst"),
        (None, "initial"),
    ):
        with pytest.raises(ValueError):
            await journal.reserve(entry, target, source)
    assert journal.record is None
    await journal.reserve(entry, WHEN, "dst")
    with pytest.raises(ValueError):
        await journal.finish("unconfirmed")
    assert journal.blocked
    await journal.finish("aborted")
    with pytest.raises(ValueError):
        await journal.finish("confirmed")
    assert (await reopen(hass, entry)).record.status == "aborted"


@pytest.mark.parametrize(
    ("key", "different"),
    [
        ("unique_id", "panel-2"),
        ("host", "other"),
        ("port", 4197),
        (CONF_PROFILE, "t300"),
        ("port", True),
    ],
)
async def test_endpoint_changes_prevent_confirmation_and_passive_resolution(
    hass, entry, key, different
):
    journal = await reopen(hass, entry)
    await journal.reserve(entry, WHEN, "manual")
    if key == "unique_id":
        entry.unique_id = different
    else:
        entry.data[key] = different
    assert not journal.record.matches(entry)
    with pytest.raises(ValueError):
        await journal.finish("confirmed")
    assert journal.error and journal.blocked
    journal = await reopen(hass, entry)
    assert journal.error and journal.blocked
    with pytest.raises(ValueError):
        await journal.resolve()


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "missing-marker",
        "legacy-file-only",
        "wrong-marker-version",
        "truncated",
        "duplicate",
        "moved",
        "extra",
        "day",
        "target",
        "resolved",
        "status",
        "port",
    ],
)
async def test_invalid_record_blocks_even_manual_update(hass, entry, fault):
    journal = await reopen(hass, entry)
    await journal.reserve(entry, WHEN, "initial")
    path = journal._path

    def damage():
        data = json.loads(path.read_bytes())
        if fault == "missing":
            path.unlink()
        elif fault == "missing-marker":
            p2_journal.marker_path(path).unlink()
        elif fault == "legacy-file-only":
            del data["operation_marker"]
            path.write_text(json.dumps(data))
        elif fault == "truncated":
            path.write_bytes(b"{")
        elif fault == "duplicate":
            path.write_text('{"status":"confirmed",' + path.read_text()[1:])
        else:
            data.update(
                {
                    "wrong-marker-version": {"operation_marker": 2},
                    "moved": {"entry_id": "other"},
                    "extra": {"extra": True},
                    "day": {"automatic_day": None},
                    "target": {"target": "2027-03-28T04:15:00"},
                    "resolved": {"resolved": 1},
                    "status": {"status": "ok"},
                    "port": {"port": 4196.0},
                }[fault]
            )
            path.write_text(json.dumps(data))

    await hass.async_add_executor_job(damage)
    journal = await reopen(hass, entry)
    assert journal.error and journal.blocked
    with pytest.raises(ValueError):
        await journal.reserve(entry, WHEN, "manual")


@pytest.mark.parametrize("during", ["reserve", "finish", "resolve"])
async def test_write_failures_leave_closed_interlock(hass, entry, monkeypatch, during):
    journal = await reopen(hass, entry)
    if during != "reserve":
        await journal.reserve(entry, WHEN, "manual")
    monkeypatch.setattr(
        p2_journal, "write_utf8_file_atomic", Mock(side_effect=OSError())
    )
    with pytest.raises(ValueError):
        if during == "reserve":
            await journal.reserve(entry, WHEN, "manual")
        elif during == "resolve":
            await journal.resolve()
        else:
            await journal.finish("confirmed")
    assert journal.error and journal.blocked
    journal = await reopen(hass, entry)
    assert journal.blocked
    if during == "reserve":
        assert journal.error
    else:
        assert not journal.error and journal.record.unresolved


async def test_stale_session_cannot_replace_newer_state(hass, entry):
    current = await reopen(hass, entry)
    stale = await reopen(hass, entry)
    await current.reserve(entry, WHEN, "manual")
    await current.finish("confirmed")
    with pytest.raises(ValueError):
        await stale.reserve(entry, WHEN, "manual")
    assert stale.error and stale.blocked
    assert (await reopen(hass, entry)).record == current.record


async def test_cancel_during_reservation_drains_write_before_reload(
    hass, entry, monkeypatch
):
    journal = await reopen(hass, entry)
    started = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    save = clock_journal._save

    def hold(*args):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        save(*args)

    monkeypatch.setattr(clock_journal, "_save", hold)
    task = asyncio.create_task(journal.reserve(entry, WHEN, "manual"))
    async with asyncio.timeout(5):
        try:
            await started.wait()
            task.cancel()
            reload_task = asyncio.create_task(reopen(hass, entry))
            await asyncio.sleep(0)
            assert not task.done() and not reload_task.done()
            with pytest.raises(ValueError):
                await journal.reserve(entry, WHEN, "manual")
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        reopened = await reload_task
    assert reopened.record == journal.record
    assert reopened.blocked and not reopened.error


async def test_reopening_same_instance_drops_confirmation_authority(hass, entry):
    journal = await reopen(hass, entry)
    await journal.reserve(entry, WHEN, "manual")
    await journal.open(hass, entry)
    assert journal.blocked and not journal.error
    with pytest.raises(ValueError):
        await journal.finish("confirmed")
    await journal.resolve()
    assert not journal.blocked


async def test_oversized_binding_cannot_create_unreadable_record(hass, entry):
    entry.unique_id = "x" * 8192
    journal = await reopen(hass, entry)
    with pytest.raises(ValueError):
        await journal.reserve(entry, WHEN, "manual")
    assert journal.error and journal.blocked
    assert (await reopen(hass, entry)).record is None
