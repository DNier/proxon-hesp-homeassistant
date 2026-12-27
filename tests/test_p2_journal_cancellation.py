"""Cancellation must drain journal I/O without leaking errors to HA's loop."""

import asyncio
from threading import Event

import pytest

from custom_components.proxon_hesp import bde_journal, clock_journal
from tests.test_clock_journal import WHEN
from tests.test_clock_journal import entry as entry


@pytest.mark.parametrize("calendar", [False, True], ids=["eco", "clock"])
@pytest.mark.parametrize("failure", [False, True], ids=["saved", "storage_error"])
async def test_cancel_during_passive_resolution(
    hass, entry, monkeypatch, calendar, failure
):
    module = clock_journal if calendar else bde_journal
    journal = clock_journal.ClockJournal() if calendar else bde_journal.BdeJournal()
    await journal.open(hass, entry)
    if calendar:
        await journal.reserve(entry, WHEN, "initial")
    else:
        await journal.reserve(entry, "eco_level", 2, 3)
    pending = journal.record
    assert journal.blocked and pending.unresolved

    save = module._save
    started = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()

    def hold_save(*args):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        if failure:
            raise OSError("simulated journal failure")
        save(*args)

    monkeypatch.setattr(module, "_save", hold_save)
    task = asyncio.create_task(
        journal.resolve() if calendar else journal.resolve("panel", 2)
    )
    try:
        await asyncio.wait_for(started.wait(), 3)
        # Both cancellations reach the waiter before the worker finishes.
        # HA's exception handler must see no unhandled executor failure.
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert journal.blocked and journal.record == pending
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert journal.error is failure and journal.blocked is failure

    reopened = type(journal)()
    await reopened.open(hass, entry)
    assert not reopened.error and reopened.blocked is failure
    assert reopened.record == journal.record
    assert reopened.record.operation_id == pending.operation_id
    assert reopened.record.status == "unconfirmed"
    if failure:
        assert reopened.record == pending
    elif calendar:
        assert reopened.record.resolved and reopened.automatic_attempted(WHEN)
    else:
        assert reopened.record.resolution == "panel" and reopened.record.observed == 2
