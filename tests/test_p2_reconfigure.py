"""Reconfiguring a P2 must not strand a panel or clock reservation."""

import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from homeassistant import config_entries
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import coordinator, p2_journal
from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.clock_journal import ClockJournal
from custom_components.proxon_hesp.const import CONF_AUTO_CLOCK_SYNC, DOMAIN
from custom_components.proxon_hesp.hesp.transport import ReceiptReader
from tests.test_bde_control_entities import DEFAULT, GRANTS, REF
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import COMFORT
from tests.test_clock_journal import WHEN
from tests.test_clock_sync import OLD
from tests.test_config_flow import INPUT
from tests.test_endpoint_ownership import configure

MOVE = {**INPUT, "name": "Moved", "port": 4296}
PERMISSIONS = {REF: True, GRANTS["boost"]: True, CONF_AUTO_CLOCK_SYNC: True}
LOCKED = {"base": "p2_binding_locked"}


@pytest.fixture
def probe(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    with (
        patch("custom_components.proxon_hesp.config_flow.probe") as mocked,
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        yield mocked


def stored(hass, disabled=False):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=DEFAULT,
        title="Original",
        unique_id="stable",
        options=PERMISSIONS,
        disabled_by=config_entries.ConfigEntryDisabler.USER if disabled else None,
    )
    entry.add_to_hass(hass)
    return entry


async def reserve(hass, entry, kind):
    if kind == "bde":
        journal = BdeJournal()
        await journal.open(hass, entry)
        await journal.reserve(entry, "boost", True, False)
    else:
        journal = ClockJournal()
        await journal.open(hass, entry)
        await journal.reserve(entry, WHEN, "manual")
    return journal


async def completed(hass, entry, kind):
    journal = await reserve(hass, entry, kind)
    if kind == "bde":
        await journal.finish("confirmed", None)
    else:
        await journal.finish("confirmed")
    return journal


async def assert_storage_lock(hass, entry, kind, probe):
    """Restart from disk. Both write paths and a move stay closed."""
    writer = Mock()
    writer.is_closing.return_value = False

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        writer_callback(writer)
        reader = ReceiptReader()
        reader.feed_data(b"".join(cycle(COMFORT)) + OLD)
        yield reader

    with patch.object(coordinator, "open_receiver", receiver):
        assert await hass.config_entries.async_setup(entry.entry_id)
        try:
            await hass.async_block_till_done()
            rt = entry.runtime_data
            journal = rt._bde_session.journal if kind == "bde" else rt.clock.journal
            assert journal.error and journal.blocked
            assert rt.get("fan_level").value == 3 and rt.clock.latest is not None
            with pytest.raises(HomeAssistantError):
                await rt.async_bde_control("boost", True)
            with pytest.raises(HomeAssistantError):
                await rt.sync_clock()
            assert (await configure(hass, MOVE, entry))["errors"] == LOCKED
            assert entry.data == DEFAULT
            probe.assert_not_called()
            writer.write.assert_not_called()
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("fault", ["directory", "older-confirmation"])
async def test_partial_restore_cannot_discard_pending_operation(
    hass, probe, kind, fault
):
    entry = stored(hass)
    old = await completed(hass, entry, kind)
    path = old._path
    original = await hass.async_add_executor_job(path.read_bytes)
    pending = await reserve(hass, entry, kind)
    marker = p2_journal.marker_path(path)
    assert old.record.operation_id != pending.record.operation_id
    if fault == "directory":
        await hass.async_add_executor_job(path.unlink)
        await hass.async_add_executor_job(path.parent.rmdir)
    else:
        # A valid, closed journal is from the wrong operation.
        await hass.async_add_executor_job(path.write_bytes, original)
    await assert_storage_lock(hass, entry, kind, probe)
    assert await hass.async_add_executor_job(marker.read_text) == (
        pending.record.operation_id
    )
    if fault == "directory":
        assert not await hass.async_add_executor_job(path.parent.exists)
    else:
        assert await hass.async_add_executor_job(path.read_bytes) == original


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("previous", [False, True])
async def test_interruption_between_replacements_blocks_after_restart(
    hass, probe, kind, previous
):
    entry = stored(hass)
    old = await completed(hass, entry, kind) if previous else None
    atomic = p2_journal.write_utf8_file_atomic
    writes = []

    def interrupt(path, contents, *, private):
        writes.append(Path(path))
        if len(writes) == 2:
            raise OSError("Marker replacement interrupted")
        atomic(path, contents, private=private)

    with patch.object(p2_journal, "write_utf8_file_atomic", interrupt):
        with pytest.raises(ValueError):
            await reserve(hass, entry, kind)
    path, marker = writes
    assert marker == p2_journal.marker_path(path)
    original = await hass.async_add_executor_job(path.read_bytes)
    assert json.loads(original)["status"] == "unconfirmed"
    await assert_storage_lock(hass, entry, kind, probe)
    assert await hass.async_add_executor_job(path.read_bytes) == original
    if old:
        assert await hass.async_add_executor_job(marker.read_text) == (
            old.record.operation_id
        )
    else:
        assert not await hass.async_add_executor_job(marker.exists)


@pytest.mark.parametrize("disabled", [True, False])
@pytest.mark.parametrize("kind", ["bde", "clock"])
async def test_open_command_allows_only_a_rename(hass, probe, kind, disabled):
    entry = stored(hass, disabled)
    journal = await reserve(hass, entry, kind)
    before = await hass.async_add_executor_job(journal._path.read_bytes)
    result = await configure(hass, MOVE, entry)
    assert result["errors"] == LOCKED
    assert entry.data == DEFAULT and entry.title == "Original"
    renamed = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**INPUT, "name": "Renamed"}
    )
    assert renamed["reason"] == "reconfigure_successful"
    assert entry.title == "Renamed" and entry.unique_id == "stable"
    assert entry.options == PERMISSIONS and entry.data == DEFAULT
    assert await hass.async_add_executor_job(journal._path.read_bytes) == before
    probe.assert_not_called()


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("status", ["confirmed", "aborted", "resolved"])
async def test_only_completed_panel_record_can_move(hass, probe, kind, status):
    entry = stored(hass)
    journal = await reserve(hass, entry, kind)
    if kind == "clock":
        if status == "resolved":
            await journal.resolve()
        else:
            await journal.finish(status)
    elif status == "resolved":
        await journal.resolve("passive", True)
    else:
        await journal.finish(status, None)
    before = await hass.async_add_executor_job(journal._path.read_bytes)
    result = await configure(hass, MOVE, entry)
    if kind == "clock":
        assert result["errors"] == LOCKED
        assert entry.data == DEFAULT and entry.options == PERMISSIONS
        probe.assert_not_called()
    else:
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.data["port"] == MOVE["port"]
        assert entry.options == {}
        probe.assert_awaited_once()
    assert await hass.async_add_executor_job(journal._path.read_bytes) == before


@pytest.mark.parametrize("kind", ["bde", "clock"])
async def test_invalid_own_record_stops_probe(hass, probe, kind):
    entry = stored(hass)
    journal = await reserve(hass, entry, kind)
    await hass.async_add_executor_job(journal._path.write_bytes, b"{")
    result = await configure(hass, MOVE, entry)
    assert result["errors"] == LOCKED
    assert entry.data == DEFAULT and entry.options == PERMISSIONS
    assert await hass.async_add_executor_job(journal._path.read_bytes) == b"{"
    probe.assert_not_called()


@pytest.mark.parametrize("kind", ["bde", "clock"])
async def test_reservation_while_probing_prevents_save(hass, probe, kind):
    entry = stored(hass)

    async def intervene(*_):
        await reserve(hass, entry, kind)

    probe.side_effect = intervene
    result = await configure(hass, MOVE, entry)
    probe.assert_awaited_once()
    assert result["errors"] == LOCKED
    assert entry.data == DEFAULT and entry.options == PERMISSIONS


@pytest.mark.parametrize("event", ["reservation", "pending", "owner"])
async def test_last_disk_read_cannot_hide_a_concurrent_change(
    hass, monkeypatch, probe, event
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        entry = session.entry
        before = entry.options
        original = ClockJournal.open

        async def late_change(journal, hass, candidate):
            await original(journal, hass, candidate)
            if not probe.await_count:
                return
            if event == "reservation":
                # The disk reader already saw an empty BDE journal.
                await session.journal.reserve(entry, "boost", True, False)
            elif event == "pending":
                change.setattr(session, "pending", object())
            else:
                MockConfigEntry(
                    domain=DOMAIN,
                    data={**DEFAULT, "port": MOVE["port"]},
                    unique_id="restored",
                    disabled_by=config_entries.ConfigEntryDisabler.USER,
                ).add_to_hass(hass)

        with monkeypatch.context() as change:
            change.setattr(ClockJournal, "open", late_change)
            result = await configure(hass, MOVE, entry)
            if event == "owner":
                assert result["reason"] == "already_configured"
            else:
                assert result["errors"] == LOCKED
            assert entry.options == before and entry.data == DEFAULT
            probe.assert_awaited_once()
            writer.write.assert_not_called()


async def test_same_entry_changed_during_probe_is_not_overwritten(hass, probe):
    entry = stored(hass)

    async def concurrent_update(*_):
        hass.config_entries.async_update_entry(entry, data={**DEFAULT, "port": 5196})

    probe.side_effect = concurrent_update
    result = await configure(hass, MOVE, entry)
    assert result["errors"] == LOCKED
    assert entry.data["port"] == 5196 and entry.options == PERMISSIONS
    probe.assert_awaited_once()


@pytest.mark.parametrize("kind", ["bde", "settling", "clock", "worker"])
@pytest.mark.parametrize("during", [False, True])
async def test_running_command_blocks_before_and_after_probe(
    hass, monkeypatch, probe, kind, during
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        rt = session.runtime
        obj, field, value = {
            "bde": (session, "pending", object()),
            "settling": (session, "_settling", True),
            "clock": (rt, "_clock_pending", object()),
            "worker": (rt.clock, "_worker", object()),
        }[kind]
        entry = session.entry
        permissions = entry.options
        with monkeypatch.context() as change:

            async def begin(*_):
                change.setattr(obj, field, value)

            if during:
                probe.side_effect = begin
            else:
                await begin()
            result = await configure(hass, MOVE, entry)
            assert result["errors"] == LOCKED
            assert entry.options == permissions and entry.data == DEFAULT
            assert probe.await_count == int(during)
            writer.write.assert_not_called()


async def test_restore_original_binding_of_both_live_journals(hass, frames, probe):
    entry = stored(hass)
    panel = await reserve(hass, entry, "bde")
    clock = await reserve(hass, entry, "clock")
    await clock.finish("confirmed")
    hass.config_entries.async_update_entry(entry, data={**DEFAULT, "port": 4296})

    @asynccontextmanager
    async def receiver(*_):
        reader = ReceiptReader()
        reader.feed_data(frames["0xe1"])
        yield reader

    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data.clock.journal.error
        assert entry.runtime_data._bde_session.blocked
        wrong = await configure(hass, {**INPUT, "host": "different.test"}, entry)
        assert wrong["errors"] == LOCKED
        probe.assert_not_called()
        result = await hass.config_entries.flow.async_configure(wrong["flow_id"], INPUT)
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.data == DEFAULT
        assert entry.options == {}
        assert entry.runtime_data._bde_session.journal.record == panel.record
        assert entry.runtime_data._bde_session.blocked
        assert not entry.runtime_data.clock.journal.error
        assert entry.runtime_data.clock.journal.record == clock.record
        probe.assert_awaited_once()
        assert await hass.config_entries.async_unload(entry.entry_id)


def record(runtime, kind):
    if kind == "manual":
        runtime.capture.start()
        runtime.capture.feed(b"panel")
        runtime.capture.mark_observation("BDE", "Komfort")
        runtime.capture.stop()
        return
    event = runtime.event_capture
    event.configure(True)
    event.feed(b"passive")
    if kind == "event":
        event.trigger_diagnostic("Boost")
        event.capture.stop("duration_limit")


@pytest.mark.parametrize("kind", ["manual", "event", "ring"])
async def test_move_requires_explicit_review_without_storing_ack(
    hass, monkeypatch, probe, kind
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        rt = session.runtime
        entry = session.entry
        record(rt, kind)
        original = rt.capture.export(), rt.event_capture.export()
        result = await configure(hass, MOVE, entry)
        assert result["step_id"] == "p2_capture_backup"
        answer = hass.config_entries.flow.async_configure
        form = await answer(result["flow_id"], {"saved": False})
        assert form["step_id"] == "reconfigure" and entry.data == DEFAULT
        assert original == (rt.capture.export(), rt.event_capture.export())
        probe.assert_not_awaited()
        result = await answer(form["flow_id"], MOVE)
        assert result["step_id"] == "p2_capture_backup"
        rt.event_capture.feed(b"more passive bytes")
        result = await answer(result["flow_id"], {"saved": True})
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.data["port"] == MOVE["port"]
        assert "saved" not in entry.data and "saved" not in entry.options
        probe.assert_awaited_once()
        writer.write.assert_not_called()


@pytest.mark.parametrize("when", ["form", "probe"])
async def test_fresh_window_invalidates_backup_confirmation(
    hass, monkeypatch, probe, when
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        rt = session.runtime
        record(rt, "event")
        result = await configure(hass, MOVE, session.entry)
        assert result["step_id"] == "p2_capture_backup"
        if when == "form":
            record(rt, "event")
        else:
            probe.side_effect = lambda *_: record(rt, "event")
        retry = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"saved": True}
        )
        assert retry["step_id"] == "p2_capture_backup"
        assert retry["data_schema"]({}) == {"saved": False}
        assert session.entry.data == DEFAULT
        assert len(rt.event_capture.previous_captures) == 1
        assert probe.await_count == int(when == "probe")
        writer.write.assert_not_called()


async def test_repeated_timestamps_do_not_reuse_consent(
    hass, monkeypatch, probe, freezer
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        rt = session.runtime
        record(rt, "manual")
        original = rt.capture.started, rt.capture.stopped
        form = await configure(hass, MOVE, session.entry)
        assert form["step_id"] == "p2_capture_backup"
        record(rt, "manual")
        assert (rt.capture.started, rt.capture.stopped) == original
        retry = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"saved": True}
        )
        assert retry["step_id"] == "p2_capture_backup"
        assert session.entry.data == DEFAULT
        probe.assert_not_awaited()
        writer.write.assert_not_called()


async def test_unloaded_entry_still_requires_backup(hass, probe):
    from custom_components.proxon_hesp import p2_capture_retention as storage

    entry = stored(hass, disabled=True)
    rt = Mock()
    rt.hass = hass
    rt.p2_binding = storage.binding_for(entry)
    rt.capture = storage.Capture()
    rt.event_capture = storage.EventCapture()
    record(rt, "manual")
    storage.retain_captures(rt, entry)
    result = await configure(hass, MOVE, entry)
    assert result["step_id"] == "p2_capture_backup"
    probe.assert_not_awaited()
    assert storage.stored_captures(hass, entry)[0].observations
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"saved": True}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.entry_id not in hass.data.get(storage._RECORDINGS, {})
