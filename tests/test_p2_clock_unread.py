"""Calendar checks when bytes or EOF reach the socket before asyncio."""

import asyncio
import socket
from select import select

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.hesp import transport
from tests.test_p2_clock_continuity import _first_calendar
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


@pytest.fixture(params=["calendar", "eof", "closed"])
def interrupt(gateway, monkeypatch, request):
    """Expose the actual kernel queue without an external connection."""
    endpoint, peer = socket.socketpair(socket.AF_UNIX)
    with endpoint, peer:
        endpoint.setblocking(False)
        payload = gateway.calendar(-4)

        def intervene():
            monkeypatch.setattr(transport, "select", select)
            writer = gateway.writers[-1]
            writer.get_extra_info.return_value = endpoint
            if request.param == "calendar":
                peer.sendall(payload)
            elif request.param == "eof":
                peer.shutdown(socket.SHUT_WR)
            else:
                endpoint.close()
            rt = gateway.entry.runtime_data
            assert not rt.pending_input and not rt.receiver_closed
            if request.param != "closed":
                assert select([endpoint], [], [], 0)[0] == [endpoint]

        yield intervene
        if request.param == "calendar":
            assert endpoint.recv(64) == payload


@pytest.mark.parametrize("offset", [-3, 0], ids=["manual", "unchanged"])
async def test_unread_before_calendar_check(gateway, interrupt, offset):
    await gateway.receive(1, offset)
    rt = gateway.entry.runtime_data
    assert rt.clock.latest.difference == offset
    interrupt()
    with pytest.raises(HomeAssistantError, match="pending_input"):
        await rt.sync_clock()
    assert rt.clock.journal.record is None
    gateway.assert_silent()


async def test_unread_during_reconnect_reservation(
    hass, gateway, interrupt, monkeypatch
):
    await _first_calendar(hass, gateway)
    rt = gateway.entry.runtime_data
    reserve = rt.clock.journal.reserve

    async def intervene(*args):
        await reserve(*args)
        interrupt()

    monkeypatch.setattr(rt.clock.journal, "reserve", intervene)
    await gateway.receive(305)
    assert rt.clock_sync_status == rt.clock.journal.record.status == "aborted"
    gateway.assert_silent()


async def test_unread_after_last_calendar_check(gateway, interrupt, monkeypatch):
    rt = gateway.entry.runtime_data
    check = rt.clock._check

    def intervene(*args):
        reason = check(*args)
        if rt.clock.journal.record is not None:
            assert reason is None
            interrupt()
        return reason

    monkeypatch.setattr(rt.clock, "_check", intervene)
    with pytest.raises(HomeAssistantError, match="state_changed"):
        await rt.sync_clock()
    assert rt.clock_sync_status == rt.clock.journal.record.status == "aborted"
    gateway.assert_silent()


async def test_unread_after_clock_echo_before_drain(gateway, interrupt):
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]

    async def intervene():
        await asyncio.sleep(0)
        assert rt._clock_pending.done()
        interrupt()

    writer.drain.side_effect = intervene
    with pytest.raises(HomeAssistantError, match="unconfirmed"):
        await rt.sync_clock()
    writer.write.assert_called_once()
    assert rt.clock_bytes_confirmed == 0
    assert rt.clock.journal.blocked


async def test_unread_cannot_rearm_an_unconfirmed_clock(gateway, interrupt):
    rt = gateway.entry.runtime_data
    writer = gateway.writers[-1]
    writer.write.side_effect = None
    writer.drain.side_effect = OSError("Unconfirmed calendar")
    with pytest.raises(HomeAssistantError, match="unconfirmed"):
        await rt.sync_clock()
    original = rt.clock.journal.record
    assert original.unresolved
    await gateway.receive(10, 0)
    interrupt()
    await gateway.receive(14, 0)
    assert rt.clock.last_check["result"] == "waiting_for_calendar"
    assert rt.clock.journal.record == original
    assert rt.clock.journal.blocked
    writer.write.assert_called_once()
