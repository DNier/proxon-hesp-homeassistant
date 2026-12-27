"""Calendar safety with separate delivery, processing and journal timing."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.hesp import transport
from tests.test_auto_clock_sync import turn
from tests.test_p2_clock_continuity import _first_calendar
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


async def test_processing_delay_must_not_extend_the_outage(hass, gateway):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect(300)
    gateway.reader.feed_data(gateway.calendar())  # gap of 299 s
    gateway.move(301)
    await hass.async_block_till_done()
    await gateway.receive(306)
    gateway.assert_silent()


@pytest.mark.parametrize("delay", [0, 3])
async def test_two_receipts_one_second_apart_are_not_a_pair(hass, gateway, delay):
    await _first_calendar(hass, gateway)
    gateway.move(302)
    gateway.reader.feed_data(gateway.calendar())
    gateway.move(302 + delay)
    await hass.async_block_till_done()
    rt = gateway.entry.runtime_data
    assert rt.clock.latest.stamp == 302
    assert rt.clock.latest.difference == -3
    gateway.assert_silent()
    # This one really is four seconds after the last delivery.
    await gateway.receive(306)
    assert rt.clock_sync_status == "confirmed"
    gateway.writers[-1].write.assert_called_once()


@pytest.mark.parametrize("fault", ["multiple", "backlog", "split", "unknown"])
async def test_untimed_calendar_never_arms_a_correction(hass, gateway, fault):
    await _first_calendar(hass, gateway)
    gateway.move(305)
    raw = gateway.calendar()
    if fault == "multiple":
        gateway.reader.feed_data(raw[:3])
        gateway.reader.feed_data(raw[3:])
    elif fault == "backlog":
        gateway.reader.feed_data(raw + bytes(4100))
    elif fault == "split":
        gateway.reader.feed_data(raw[:-1])
        await hass.async_block_till_done()
        gateway.reader.feed_data(raw[-1:])
    else:
        # A non-timestamped stream is never a substitute for the live receiver.
        gateway.entry.runtime_data.clock.received(None, True, True)
    await hass.async_block_till_done()
    rt = gateway.entry.runtime_data
    assert rt.get("device_datetime") is not None
    assert rt.clock.latest is None
    assert rt.clock.last_check["result"] == "uncertain_delivery"
    await gateway.receive(310)
    await gateway.receive(315)
    gateway.assert_silent()


@pytest.mark.parametrize("cut", range(1, 14))
async def test_partial_panel_change_before_dispatch_vetoes_write(hass, gateway, cut):
    rt = gateway.entry.runtime_data
    current = gateway.calendar(0)
    gateway.reader.feed_data(current[:cut])
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="pending_input"):
        await rt.sync_clock()
    assert rt.clock.journal.record is None
    gateway.reader.feed_data(current[cut:])
    await hass.async_block_till_done()
    assert rt.clock.latest is None
    gateway.assert_silent()


@pytest.mark.parametrize("change", ["queued", "partial", "eof", "error"])
async def test_change_during_reservation_vetoes_dispatch(
    hass, gateway, monkeypatch, change
):
    await _first_calendar(hass, gateway)
    rt = gateway.entry.runtime_data
    reserve = rt.clock.journal.reserve

    async def intervene(*args):
        await reserve(*args)
        if change == "eof":
            gateway.reader.feed_eof()
        elif change == "error":
            gateway.reader.set_exception(ConnectionResetError())
        elif change == "queued":
            gateway.reader.feed_data(gateway.calendar(0))
            assert rt.pending_input
        else:
            gateway.reader.feed_data(gateway.calendar(0)[:-1])
            await asyncio.sleep(0)
            assert not rt.pending_input and rt.decoder.buffer

    monkeypatch.setattr(rt.clock.journal, "reserve", intervene)
    await gateway.receive(305)
    assert rt.clock_sync_status == rt.clock.journal.record.status == "aborted"
    gateway.assert_silent()


@pytest.mark.parametrize("fault", ["old", "split", "next_minute", "backlog"])
async def test_ambiguous_receipt_cannot_confirm_a_clock_write(
    hass, gateway, monkeypatch, fault
):
    gateway.move(2)  # 04:09:57 local time
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]
    reply = gateway.calendar(1 if fault == "next_minute" else 0)
    sent = asyncio.Event()
    writer.write.side_effect = lambda _: sent.set()
    task = asyncio.create_task(rt.sync_clock())
    try:
        await asyncio.wait_for(sent.wait(), 2)
        if fault == "old":
            with monkeypatch.context() as patch:
                patch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: 1))
                gateway.reader.feed_data(reply)
        elif fault == "split":
            gateway.reader.feed_data(reply[:-1])
            await asyncio.sleep(0)
            gateway.reader.feed_data(reply[-1:])
        elif fault == "next_minute":
            gateway.reader.feed_data(reply)
            gateway.move(6)  # host reaches 04:10 only after delivery
        else:
            gateway.reader.feed_data(reply + bytes(4100))
        for _ in range(5):
            await asyncio.sleep(0)
        assert not task.done() and not rt._clock_pending.done()
        gateway.reader.feed_eof()
        with pytest.raises(HomeAssistantError, match="unconfirmed"):
            await task
        writer.write.assert_called_once()
        assert rt.clock_bytes_confirmed == 0
        assert rt.clock.journal.blocked
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_pending_panel_change_during_drain_vetoes_confirmation(gateway):
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]

    async def late_panel_change():
        await asyncio.sleep(0)
        assert rt._clock_pending.done()
        gateway.reader.feed_data(gateway.calendar(-4))
        assert rt.pending_input

    writer.drain.side_effect = late_panel_change
    with pytest.raises(HomeAssistantError, match="unconfirmed"):
        await rt.sync_clock()
    writer.write.assert_called_once()
    assert rt.clock_bytes_confirmed == 0
    assert rt.clock.journal.blocked
