"""Cancellation may end the HA call without undoing a timely confirmation."""

import asyncio
from threading import Event
from unittest.mock import call

import pytest

from custom_components.proxon_hesp import bde_journal
from tests.test_bde_control_entities import GRANTS
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import cycle
from tests.test_bde_receiver_latency import prepare
from tests.test_bde_transaction import TRIGGER
from tests.test_bde_window import _time
from tests.test_p2_inflight_permissions import revoke_and_restore


@pytest.mark.parametrize(
    ("boundary", "status", "missing"),
    [
        ("before_set", "aborted", None),
        ("after_set", "unconfirmed", "acknowledgement"),
        ("before_echo", "unconfirmed", "cyclic_values"),
        ("after_echo", "confirmed", None),
        ("echo_then_disconnect", "confirmed", None),
        ("echo_then_revoke", "confirmed", None),
        ("echo_then_disk_error", "confirmed", None),
    ],
)
async def test_cancel_before_service_resumes_and_again_during_save(
    change, hass, monkeypatch, boundary, status, missing
):
    session = change.session
    context = session.command_context
    assert context is not None
    original = session.journal.record
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()
    save = bde_journal._save

    def hold(*args):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        if boundary == "echo_then_disk_error":
            raise OSError("disk full")
        save(*args)

    monkeypatch.setattr(bde_journal, "_save", hold)
    try:
        if boundary in ("before_set", "after_set"):
            at = await prepare(change)
            if boundary == "after_set":
                await change.receive(at, TRIGGER)
                change.expected.append(call(change.command))
        else:
            await change.early_readback()
            # 00D7 at index 76 completes the last outstanding check. The
            # receiver has run, but the service task has not resumed yet.
            end = 77 if status == "confirmed" else 76
            for index, raw in enumerate(cycle(change.after)[:end]):
                await change.receive(_time(change.turn * 98 + index), raw)
        if status == "confirmed":
            assert session.pending.result() is True
        else:
            assert not session.pending.done()
        assert change.task.cancel()
        await asyncio.wait_for(started.wait(), 3)
        if boundary in ("after_set", "echo_then_disconnect"):
            session.runtime._set_writer(None)
            session.runtime._set_writer(change.writer)
        if boundary == "echo_then_revoke":
            revoke_and_restore(hass, session.entry, GRANTS["boost"])
        assert change.task.cancel()
        await asyncio.sleep(0)
        assert not session._idle.is_set()
        assert session.journal.record == original
        pending = session.diagnostics()
        assert pending["status"] == "pending" and pending["operation_id"] is None
    finally:
        release.set()

    async with asyncio.timeout(3):
        with pytest.raises(asyncio.CancelledError):
            await change.task
        await session._idle.wait()
    reopened = bde_journal.BdeJournal()
    await reopened.open(hass, session.entry)
    assert reopened.record == session.journal.record
    assert reopened.record.operation_id == original.operation_id
    saved = session.diagnostics()
    assert saved["operation_id"] == original.operation_id
    assert saved["status"] == reopened.record.status
    assert saved["missing_confirmation"] == reopened.record.missing_confirmation
    assert reopened.blocked is session.blocked
    if boundary == "echo_then_disk_error":
        assert saved["storage_error"] and saved["blocked"]
        assert reopened.record == original
    else:
        assert reopened.record.status == session.status == status
        assert reopened.record.missing_confirmation == missing
        assert reopened.blocked is (status == "unconfirmed")
    assert session.attempted == int(boundary != "before_set")
    assert session.confirmed == int(status == "confirmed")
    target = "on" if change.after.boost else "off"
    assert session.consume_result(context, "boost", target) is None
    operations = session.runtime.diagnostics()["bde_boost_operations"]
    if boundary == "after_echo":
        # A cancelled caller cannot continue a script, but the verified
        # run still belongs to this uninterrupted series and operation.
        assert operations is not None
        assert operations[target]["operation_id"] == original.operation_id
        assert session.runtime.boost_status()["remaining_minutes"] == (
            30 if change.after.boost else 0
        )
    else:
        assert operations is None
        assert session.runtime.boost_timing.expires_at is None
