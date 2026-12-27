"""Resuming reception must not repeat a calendar command with no echo."""

import json
from datetime import timedelta

import pytest

from tests.test_auto_clock_sync import turn
from tests.test_clock_journal import WHEN, reopen
from tests.test_clock_journal import entry as entry
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


@pytest.mark.parametrize("restart", [False, True])
async def test_second_gap_cannot_replay_an_unconfirmed_correction(
    hass, gateway, restart
):
    """The same offset survives two outages, with no intervening confirmation."""
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect(301)
    await gateway.receive(301)
    writer = gateway.writers[-1]
    writer.write.side_effect = None
    writer.drain.side_effect = OSError("Unconfirmed calendar")
    await gateway.receive(305)
    writer.write.assert_called_once()
    initial = gateway.entry.runtime_data.clock.journal.record
    assert initial.unresolved

    if restart:
        gateway.move(308)
        gateway.bootstrap = True
        assert await hass.config_entries.async_reload(gateway.entry.entry_id)
        await hass.async_block_till_done()
    await gateway.receive(310)
    await gateway.receive(314)
    runtime = gateway.entry.runtime_data
    assert runtime.clock.journal.record.resolved
    assert runtime.clock_sync_status == "unconfirmed"
    await gateway.reconnect(614)
    await gateway.receive(614)
    await gateway.receive(618)
    gateway.writers[-1].write.assert_not_called()
    assert runtime.clock.journal.record.operation_id == initial.operation_id
    assert runtime.clock.journal.record.status == "unconfirmed"
    assert runtime.clock.last_check["result"] == "previous_attempt_not_confirmed"
    assert runtime.clock.diagnostics()["automatic_paused"] is True
    assert runtime.clock_sync_status == "unconfirmed"

    # A user corrects the device. Only the second agreeing receipt rearms
    # automatic changes, and neither receipt may itself trigger another SET.
    await gateway.receive(623, 0)
    assert runtime.clock.journal.automatic_paused
    await gateway.receive(628, 0)
    assert not runtime.clock.journal.automatic_paused
    assert runtime.clock.journal.record.operation_id == initial.operation_id
    assert runtime.clock.journal.record.status == "unconfirmed"
    gateway.writers[-1].write.assert_not_called()
    await gateway.reconnect(928)
    await gateway.receive(928)
    await gateway.receive(932)
    gateway.writers[-1].write.assert_called_once()
    assert runtime.clock.journal.record.status == "confirmed"
    assert runtime.clock.journal.record.operation_id != initial.operation_id


@pytest.mark.parametrize("source", ["manual", "reconnect", "dst"])
async def test_passive_offset_blocks_automatic_sources_across_days(hass, entry, source):
    journal = await reopen(hass, entry)
    await journal.reserve(entry, WHEN, source)
    await journal.resolve()
    later = WHEN + timedelta(days=1)
    restored = await reopen(hass, entry)
    assert not restored.blocked and restored.automatic_paused
    for automatic in ("initial", "dst", "reconnect", "scheduled_button"):
        with pytest.raises(ValueError, match="not confirmed"):
            await restored.reserve(entry, later, automatic)
    assert restored.record == journal.record

    # A cancelled replacement cannot erase the pause across a reload.
    await restored.reserve(entry, later, "manual")
    await restored.finish("aborted")
    restored = await reopen(hass, entry)
    assert restored.record.status == "aborted" and restored.automatic_paused
    with pytest.raises(ValueError, match="not confirmed"):
        await restored.reserve(entry, later, "reconnect")
    await restored.reserve(entry, later, "manual")
    await restored.finish("confirmed")
    restored = await reopen(hass, entry)
    assert not restored.blocked and not restored.automatic_paused
    await restored.reserve(entry, later, "reconnect")


@pytest.mark.parametrize("pause", [False, 1, None, "true"])
async def test_invalid_pause_cannot_release_an_open_operation(hass, entry, pause):
    journal = await reopen(hass, entry)
    await journal.reserve(entry, WHEN, "manual")

    def damage():
        path = journal._path
        path.write_text(
            json.dumps({**json.loads(path.read_bytes()), "automatic_paused": pause})
        )

    await hass.async_add_executor_job(damage)
    restored = await reopen(hass, entry)
    assert restored.error and restored.blocked and restored.automatic_paused
