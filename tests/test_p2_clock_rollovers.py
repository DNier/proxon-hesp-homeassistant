"""Successive calendar batches must fit a single running minute clock."""

import asyncio
from datetime import UTC, datetime

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_auto_clock_sync import fire_time, turn
from tests.test_reconnect_clock import (
    ZONE,
)
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


async def _batch(peer, seconds, *minutes):
    peer.move(seconds)
    peer.reader.feed_data(b"".join(peer.calendar(offset) for offset in minutes))
    await asyncio.sleep(0)
    await peer.hass.async_block_till_done()


@pytest.mark.parametrize("split", ["separate", "combined"])
async def test_two_minute_transitions_cannot_fit_in_five_seconds(hass, gateway, split):
    """Both the previous and current frame can contain a minute rollover."""
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    # HA stays at 04:15. The device reports 04:10, 04:11 and 04:12.
    if split == "separate":
        await _batch(gateway, 305, -5)
        await _batch(gateway, 306, -4)
        await _batch(gateway, 310, -3)
    else:
        await _batch(gateway, 305, -5, -4)
        await _batch(gateway, 310, -4, -3)
    gateway.assert_silent()
    clock = gateway.entry.runtime_data.clock
    assert clock.last_check["result"] == "inconsistent_samples"
    assert clock.journal.record is None
    await gateway.receive(315)
    await gateway.receive(320)
    gateway.assert_silent()


@pytest.mark.parametrize("elapsed", [60, 61])
async def test_two_transitions_across_leap_day_midnight(gateway, elapsed):
    """23:59 → 00:00 → 00:01 takes strictly more than 60 seconds."""
    gateway.start = datetime(2028, 3, 1, 0, 2, 55, tzinfo=ZONE).astimezone(UTC)
    await gateway.reconnect(0)
    clock = gateway.entry.runtime_data.clock
    await gateway.receive(0)
    assert clock.latest.device == datetime(2028, 2, 29, 23, 59)
    for at in (5, 25, 45):
        await gateway.receive(at)
        assert clock.latest.device == datetime(2028, 3, 1)
    await gateway.receive(elapsed, -2)
    if elapsed == 60:
        assert clock.latest is None
        assert clock.last_check["result"] == "inconsistent_samples"
    else:
        assert clock.latest.device == datetime(2028, 3, 1, 0, 1)
    gateway.assert_silent()


async def test_rapid_calendar_advances_cannot_release_a_pending_attempt(gateway):
    writer = gateway.writers[-1]
    writer.write.side_effect = None
    writer.drain.side_effect = OSError("Unconfirmed calendar")
    rt = gateway.entry.runtime_data
    with pytest.raises(HomeAssistantError, match="unconfirmed"):
        await rt.sync_clock()
    before = rt.clock.journal.record
    assert before.unresolved
    await gateway.receive(5, -2)
    await gateway.receive(6, -1)
    await gateway.receive(10, 0)
    assert rt.clock.journal.record == before
    assert rt.clock.diagnostics()["automatic_paused"]
    await gateway.receive(15, 0)
    assert rt.clock.journal.blocked
    await gateway.receive(20, 0)
    assert rt.clock.journal.record.resolved
    assert not rt.clock.diagnostics()["automatic_paused"]
    writer.write.assert_called_once()


@pytest.mark.parametrize("gateway", [True], indirect=True)
@pytest.mark.parametrize("elapsed", [59, 60])
async def test_stalled_calendar_cannot_authorize_spring_correction(
    hass, gateway, elapsed
):
    """Every delivery reports 03:15, but only 59 s fit in that minute."""
    await gateway.reconnect(305 - elapsed)
    for at in (305 - elapsed, 260, 280, 300):
        await gateway.receive(at, -59)
    await gateway.receive(305, -60)
    await fire_time(hass, gateway.freezer, gateway.now)
    rt = gateway.entry.runtime_data
    if elapsed == 59:
        gateway.writers[-1].write.assert_called_once()
        assert rt.clock_sync_status == "confirmed"
        return
    assert rt.clock.last_check["result"] == "stalled_calendar"
    await gateway.receive(310, -60)
    await gateway.receive(315, -60)
    with pytest.raises(HomeAssistantError, match="stalled_calendar"):
        await rt.sync_clock()
    await gateway.receive(320, -59)
    assert rt.clock._first is None
    await gateway.receive(325, -59)
    assert rt.clock._first.stamp == 320
    gateway.assert_silent()
