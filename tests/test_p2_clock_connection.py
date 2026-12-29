"""Calendar ownership during connection changes and interrupted journal I/O."""

import asyncio
from threading import Event

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import clock_journal
from custom_components.proxon_hesp.const import CONF_P2_REFERENCE_DISPLAY
from tests.test_p2_inflight_permissions import revoke_and_restore
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


@pytest.mark.parametrize("event", ["disconnect", "regrant", "reference_disabled"])
@pytest.mark.parametrize("when", ["reserved", "echo"])
async def test_loss_of_owner_cannot_be_undone(hass, gateway, monkeypatch, event, when):
    """Even a matching clock must not finish an action on a new binding."""
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]
    journal = rt.clock.journal

    def interrupt():
        if event == "regrant":
            revoke_and_restore(hass, gateway.entry, CONF_P2_REFERENCE_DISPLAY)
        elif event == "reference_disabled":
            rt.configure_p2_reference_display(False)
        else:
            rt._set_writer(None)
            rt._set_writer(writer)

    reserve = journal.reserve

    async def hold_reservation(*args):
        await reserve(*args)
        interrupt()

    async def hold_drain():
        await asyncio.sleep(0)
        assert rt._clock_pending.result() is True
        interrupt()
        gateway.move(1)
        gateway.reader.feed_data(gateway.calendar(0))
        await asyncio.sleep(0)
        assert not rt.pending_input

    if when == "reserved":
        monkeypatch.setattr(journal, "reserve", hold_reservation)
    else:
        writer.drain.side_effect = hold_drain
    async with rt.config_update_lock:
        with pytest.raises(HomeAssistantError):
            await rt.sync_clock()
    assert rt._clock_pending is None
    assert rt.clock_bytes_confirmed == 0
    assert writer.write.call_count == int(when == "echo")
    assert journal.blocked is (when == "echo")
    assert (
        rt.clock_sync_status
        == journal.record.status
        == ("unconfirmed" if when == "echo" else "aborted")
    )


@pytest.mark.parametrize("when", ["reserved", "aborted", "confirmed"])
@pytest.mark.parametrize("fail", [False, True])
async def test_cancel_during_journal_io(hass, gateway, monkeypatch, when, fail):
    """Drain I/O despite repeated cancellation and honor only durable outcomes."""
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]
    journal = rt.clock.journal
    release = Event()
    started = asyncio.Event()
    loop = asyncio.get_running_loop()
    save = clock_journal._save

    def hold_save(path, previous, record):
        if record.status == ("unconfirmed" if when == "reserved" else when):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            if fail:
                raise OSError("disk full")
        save(path, previous, record)

    if when == "aborted":
        reserve = journal.reserve

        async def disconnect(*args):
            await reserve(*args)
            rt._set_writer(None)

        monkeypatch.setattr(journal, "reserve", disconnect)
    monkeypatch.setattr(clock_journal, "_save", hold_save)
    task = asyncio.create_task(rt.sync_clock())
    try:
        await asyncio.wait_for(started.wait(), 3)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert rt._clock_pending is not None and not rt.clock._idle.is_set()
            assert rt.clock_bytes_confirmed == 0
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    reopened = clock_journal.ClockJournal()
    await reopened.open(hass, gateway.entry)
    assert not reopened.error and reopened.record == journal.record
    assert journal.error is fail
    assert rt._clock_pending is None and rt.clock._idle.is_set()
    assert writer.write.call_count == int(when == "confirmed")
    assert rt.clock_bytes_confirmed == (14 if when == "confirmed" and not fail else 0)
    if fail:
        assert journal.blocked
        if when == "reserved":
            assert reopened.record is None and rt.clock_sync_status == "not_sent"
        else:
            assert reopened.blocked and rt.clock_sync_status == "unconfirmed"
    else:
        assert not journal.blocked
        assert (
            rt.clock_sync_status
            == reopened.record.status
            == ("confirmed" if when == "confirmed" else "aborted")
        )
