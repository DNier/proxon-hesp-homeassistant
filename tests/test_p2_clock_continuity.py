"""P2 clock interruptions and contradictory batches on an isolated receiver."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.proxon_hesp import p2_clock
from tests.test_auto_clock_sync import BERLIN_FALL, turn
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


async def _first_calendar(hass, peer, offset=-3):
    await turn(hass, peer.switch, "turn_on")
    await peer.receive(1)
    await peer.reconnect()
    await peer.receive(301, offset)
    peer.assert_silent()


def _shift_wall_time(monkeypatch, peer, seconds):
    # Keep HA's scheduler and the monotonic receipt clock running normally.
    class ChangedClock(p2_clock.datetime):
        @classmethod
        def now(cls, tz):
            return (peer.now + timedelta(seconds=seconds)).astimezone(tz)

    monkeypatch.setattr(p2_clock, "datetime", ChangedClock)


@pytest.mark.parametrize(
    ("gateway", "offset"),
    [(False, -3), (True, -60), (True, 60)],
    ids=("normal", "spring", "fall"),
    indirect=["gateway"],
)
@pytest.mark.parametrize("minutes", [(10, 0), (1, 0), (-2, -1, 0), (0, 0), (-1, 0)])
async def test_one_calendar_batch_at_reconnect(hass, gateway, minutes, offset):
    if offset == 60:
        # Open the fixture's initial receiver on the autumn timeline before
        # arming it. Never stretch a live socket deadline across seven months.
        gateway.start = BERLIN_FALL - timedelta(seconds=305)
        await gateway.reconnect(0)
    await _first_calendar(hass, gateway, offset)
    gateway.move(305)
    gateway.reader.feed_data(b"".join(gateway.calendar(offset + m) for m in minutes))
    if abs(offset) == 60:
        async_fire_time_changed(hass, gateway.now)
    await asyncio.sleep(0)
    await hass.async_block_till_done()
    rt = gateway.entry.runtime_data
    if minutes in ((0, 0), (-1, 0)):
        gateway.writers[-1].write.assert_called_once()
        assert rt.clock_sync_status == "confirmed"
        return
    assert rt.clock.latest is None and rt.clock.journal.record is None
    assert rt.clock.last_check["result"] == "invalid_calendar"
    # A later clean pair cannot rearm the same outage.
    await gateway.receive(310, offset)
    await gateway.receive(315, offset)
    gateway.assert_silent()


async def test_minute_rollover_cannot_hide_a_backwards_step(hass, gateway):
    await _first_calendar(hass, gateway)
    # The first block already reported this minute. An internally ordered
    # block must not undo the previous observation and then catch up.
    gateway.move(306)
    gateway.reader.feed_data(gateway.calendar(-5) + gateway.calendar(-4))
    await asyncio.sleep(0)
    await hass.async_block_till_done()
    gateway.assert_silent()
    assert gateway.entry.runtime_data.clock.latest is None


@pytest.mark.parametrize(("jump", "elapsed"), [(-300, 0), (300, 0), (20, 20)])
async def test_wall_jump_between_dispatch_and_echo_is_not_confirmation(
    hass, gateway, monkeypatch, jump, elapsed
):
    await _first_calendar(hass, gateway)
    writer = gateway.writers[-1]
    echo = writer.write.side_effect

    def shifted_reply(frame):
        _shift_wall_time(monkeypatch, gateway, jump)
        gateway.seconds += elapsed
        echo(frame)

    writer.write.side_effect = shifted_reply
    await gateway.receive(305)
    rt = gateway.entry.runtime_data
    writer.write.assert_called_once()
    assert rt.clock_bytes_confirmed == 0
    assert rt.clock_sync_status == "unconfirmed"
    assert rt.clock.journal.blocked


@pytest.mark.parametrize("fault", ("first-stale", "both-stale", "backwards", "jump"))
async def test_deferred_resolution_needs_a_current_pair(
    hass, gateway, monkeypatch, fault
):
    await _first_calendar(hass, gateway)
    writer = gateway.writers[-1]
    writer.write.side_effect = OSError("Lost calendar")
    await gateway.receive(305)
    rt = gateway.entry.runtime_data
    assert rt.clock.journal.blocked
    handle = rt.clock._handle

    async def delayed(*args):
        with monkeypatch.context() as patch:
            if fault == "jump":
                _shift_wall_time(patch, gateway, -300)
            else:
                # Samples arrive at +309 and +314. Delay only the worker.
                stamp = {"first-stale": 339, "both-stale": 346, "backwards": 313}[fault]
                _shift_wall_time(patch, gateway, stamp - 314)
                patch.setattr(
                    p2_clock, "time", SimpleNamespace(monotonic=lambda: stamp)
                )
            await handle(*args)

    with monkeypatch.context() as patch:
        patch.setattr(rt.clock, "_handle", delayed)
        await gateway.receive(309)
        await gateway.receive(314)
    assert rt.clock.journal.blocked
    await gateway.receive(319)
    assert rt.clock.journal.blocked
    await gateway.receive(324)
    assert rt.clock.journal.record.resolved
    assert rt.clock_sync_status == "unconfirmed"
    writer.write.assert_called_once()
