"""Calendar confirmation must survive all feedback before writer drain ends."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_p2_clock_continuity import _first_calendar
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


async def _deliver(peer, frame):
    peer.reader.feed_data(frame)
    await asyncio.sleep(0)
    assert not peer.entry.runtime_data.pending_input


@pytest.mark.parametrize(
    "change", ["different", "invalid", "split", "same_read", "early", "backwards"]
)
async def test_matching_again_cannot_hide_intervening_change(hass, gateway, change):
    """Match, conflict and match again before HA finishes the same operation."""
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]

    async def intervening_feedback():
        await asyncio.sleep(0)
        assert rt._clock_pending.done()
        gateway.move(1)
        if change == "different":
            await _deliver(gateway, gateway.calendar(-4))
        elif change == "invalid":
            await _deliver(gateway, gateway.calendar(wrong_day=True))
        elif change == "split":
            frame = gateway.calendar(0)
            await _deliver(gateway, frame[:-1])
            await _deliver(gateway, frame[-1:])
        elif change == "same_read":
            await _deliver(gateway, gateway.calendar(-1) + gateway.calendar(0))
        elif change == "early":
            # 04:10 is too early at 04:09:56, even if HA catches up by drain.
            await _deliver(gateway, gateway.calendar(1))
            gateway.move(6)
        else:
            gateway.move(6)
            await _deliver(gateway, gateway.calendar(0))
            await _deliver(gateway, gateway.calendar(-1))
        await _deliver(gateway, gateway.calendar(0))
        assert rt.clock.latest.difference == 0

    writer.drain.side_effect = intervening_feedback
    with pytest.raises(HomeAssistantError, match="unconfirmed"):
        await rt.sync_clock()
    assert rt.clock_bytes_confirmed == 0
    assert rt.clock.journal.blocked
    record = rt.clock.journal.record
    writer.write.assert_called_once()

    # Even though the latest value matched, require a fresh pair after reload.
    gateway.move(45)
    gateway.bootstrap = True
    assert await hass.config_entries.async_reload(gateway.entry.entry_id)
    await hass.async_block_till_done()
    rt = gateway.entry.runtime_data
    assert rt.clock.journal.blocked and rt.clock.journal.record == record
    await gateway.receive(49)
    assert rt.clock.journal.record.resolved
    assert rt.clock_sync_status == "unconfirmed"
    gateway.writers[-1].write.assert_not_called()


async def test_reconnect_conflict_needs_fresh_evidence_and_new_request(hass, gateway):
    await _first_calendar(hass, gateway)
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]

    async def intervening_feedback():
        await asyncio.sleep(0)
        assert rt._clock_pending.done()
        await _deliver(gateway, gateway.calendar(-1))
        await _deliver(gateway, gateway.calendar(0))

    writer.drain.side_effect = intervening_feedback
    await gateway.receive(305)
    assert rt.clock.journal.blocked
    assert rt.clock.journal.record.source == "reconnect"
    await gateway.receive(309)
    assert rt.clock.journal.blocked
    await gateway.receive(314)
    assert rt.clock.journal.record.resolved
    await gateway.receive(336)
    assert rt.clock_sync_status == "unconfirmed"
    writer.write.assert_called_once()

    # A separate, explicit action can still succeed on the same connection.
    writer.drain.side_effect = None
    await rt.sync_clock()
    assert rt.clock_sync_status == "confirmed"
    assert writer.write.call_count == 2
    assert rt.clock_bytes_confirmed * 2 == rt.clock_bytes_attempted


@pytest.mark.parametrize("second", [2, 6])
async def test_repeat_and_real_minute_rollover_are_valid(gateway, second):
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]

    async def matching_feedback():
        await asyncio.sleep(0)
        assert rt._clock_pending.done()
        gateway.move(second)
        await _deliver(gateway, gateway.calendar(0))

    writer.drain.side_effect = matching_feedback
    await rt.sync_clock()
    writer.write.assert_called_once()
    assert rt.clock_sync_status == "confirmed"
    assert not rt.clock.journal.blocked
