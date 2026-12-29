"""Cross-check P2 clock progress across successive plausible minutes."""

import asyncio

import pytest

from tests.test_auto_clock_sync import fire_time
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


@pytest.mark.parametrize("gateway", [True], indirect=True)
@pytest.mark.parametrize("span", [120, 180])
@pytest.mark.parametrize("fast", [False, True])
@pytest.mark.parametrize("delta", [-1, 0, 1])
@pytest.mark.parametrize("combined", [False, True])
async def test_minute_span_before_spring_correction(
    hass, gateway, frames, span, fast, delta, combined
):
    """At 04:15 a fresh final pair alone cannot establish clock progress."""
    elapsed = span + delta
    advance = span // 60 + (1 if fast else -1)
    start = 305 - elapsed
    await gateway.reconnect(start)
    # End at 03:15 on the P2. Each adjacent pair and each two-transition
    # sequence is plausible, including across pauses in calendar data.
    if span == 180 and fast:
        samples = [(start, 11), (165, 12), (210, 13), (257, 14), (300, 14), (305, 15)]
    elif span == 180:
        samples = [
            (start, 13),
            (170, 13),
            (180, 13),
            (196, 14),
            (221, 14),
            (241, 14),
            (249, 15),
            (300, 15),
            (305, 15),
        ]
    elif not fast:
        samples = [(start, 14), (235, 14), (260, 15), (300, 15), (305, 15)]
    else:
        samples = [(start, 12), (230, 13), (269, 14), (300, 14), (305, 15)]
    for stamp, minute in samples:
        await gateway.telemetry_until(stamp, frames)
        host_minute = 15 + (stamp - 305) // 60
        offset = minute - host_minute - 60
        if combined and stamp == 305:
            # Include the following minute after the old one in the slow
            # case, or the preceding minute before the new one in the fast case.
            first = offset - 1 if fast else offset
            gateway.move(stamp)
            gateway.reader.feed_data(
                gateway.calendar(first) + gateway.calendar(first + 1)
            )
            await asyncio.sleep(0)
            await hass.async_block_till_done()
        else:
            await gateway.receive(stamp, offset)

    rt = gateway.entry.runtime_data
    plausible = abs(elapsed - 60 * advance) < 60
    before_timer = rt.clock.last_check
    await fire_time(hass, gateway.freezer, gateway.now)
    if plausible:
        gateway.writers[-1].write.assert_called_once()
        assert rt.clock_sync_status == "confirmed"
        return
    gateway.assert_silent()
    expected = "inconsistent_samples" if fast else "stalled_calendar"
    assert before_timer["result"] == expected
    assert rt.clock.journal.record is None
    if not combined and not fast:
        assert rt.clock.last_check["result"] == "stalled_calendar"
        for at in (310, 315, 320, 325):
            await gateway.receive(at, -60)
            assert rt.clock.last_check["result"] == "stalled_calendar"
            assert not rt.clock.blueprint_ready
        assert rt.clock._first is None
        await gateway.receive(330, -59)
        assert rt.clock._first is None
        await gateway.receive(335, -59)
        assert rt.clock._first.stamp == 330
        gateway.assert_silent()
    else:
        assert rt.clock.last_check["result"] == "invalid_calendar"
