"""Re-check unread input across asynchronous journal and recovery boundaries."""

import asyncio
import socket
from select import select

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import bde_session, coordinator
from custom_components.proxon_hesp.hesp import transport
from tests.test_bde_control_entities import ids
from tests.test_bde_eco_passive_recovery import _receiver
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_recovery import restart
from tests.test_bde_recovery import synthetic_cycle as synthetic_cycle
from tests.test_bde_transaction import COMFORT, ECO2, NEXT, TRIGGER, reply


@pytest.fixture
def pair():
    endpoint, peer = socket.socketpair(socket.AF_UNIX)
    with endpoint, peer:
        endpoint.setblocking(False)
        yield endpoint, peer


def interrupt(pair, fault, raw):
    endpoint, peer = pair
    if fault == "input":
        peer.sendall(raw)
    elif fault == "eof":
        peer.shutdown(socket.SHUT_WR)
    elif fault == "closed":
        endpoint.close()


@pytest.mark.parametrize("manual", [False, True], ids=["boost", "eco"])
@pytest.mark.parametrize("fault", ["input", "eof", "closed", "quiet"])
async def test_recovery_requires_quiet_input_at_release(
    hass, monkeypatch, tmp_path, pair, manual, fault
):
    args = ("eco_level", 2, 3) if manual else ("boost", True, False)
    async with restart(hass, monkeypatch, tmp_path, *args) as (
        session,
        feed,
        issue,
        clock,
    ):
        endpoint, _ = pair
        session.runtime.writer.get_extra_info.return_value = endpoint
        monkeypatch.setattr(transport, "select", select)
        record = session.journal.record
        contrary = reply(0x196, 3) if manual else reply(0x19A, True)
        feed(*(cycle(ECO2 if manual else COMFORT) * 3))
        if manual:
            feed(TRIGGER)
            assert session._recovery.stable(clock.now) is not None
        interrupt(pair, fault, contrary)
        assert not session.runtime.pending_input and not session.runtime.receiver_closed
        if not manual:
            feed(TRIGGER)
        elif fault == "quiet":
            await session.reconcile_eco(record.operation_id, 2)
        else:
            with pytest.raises(HomeAssistantError) as error:
                await session.reconcile_eco(record.operation_id, 2)
            assert error.value.translation_key == "bde_control_mismatch"
        await hass.async_block_till_done()
        if fault == "quiet":
            assert not session.blocked and issue() is None
            assert session.journal.record.resolution == (
                "manual" if manual else "passive"
            )
            return
        assert session.blocked and issue() is not None
        assert session.journal.record == record
        assert session._recovery.stable(clock.now) is None
        if fault == "input":
            assert endpoint.recv(256) == contrary
            # Draining the socket alone cannot restore the old evidence.
            if manual:
                with pytest.raises(HomeAssistantError):
                    await session.reconcile_eco(record.operation_id, 2)
            else:
                feed(cycle(COMFORT)[1])
            assert session.blocked


async def test_passive_eco_repair_needs_fresh_selection_after_unread_input(
    hass, monkeypatch, tmp_path, pair
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        endpoint, peer = pair
        session.runtime.writer.get_extra_info.return_value = endpoint
        monkeypatch.setattr(transport, "select", select)
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        original = session.journal.record
        receive = _receiver(session, feed, clock)
        frames = cycle(ECO2)

        def selection():
            receive(*frames, TRIGGER)
            receive(reply(0x196, 2), delay=0.022)
            receive(NEXT, delay=0.059)
            receive(*frames[2:], *frames, *frames)

        selection()
        peer.sendall(reply(0x196, 3))
        receive(TRIGGER)
        await hass.async_block_till_done()
        assert session.blocked and session.journal.record == original
        receive(endpoint.recv(256))
        receive(*(frames * 3), TRIGGER)
        assert session.blocked and issue() is not None
        receive(*frames[1:])
        selection()
        receive(TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked and issue() is None
        assert session.journal.record.resolution == "panel"
        assert session.journal.record.observed == 2
        assert session.journal.record.operation_id == original.operation_id


@pytest.mark.parametrize("fault", ["input", "eof", "closed", "reader", "partial"])
async def test_queued_input_during_reservation_prevents_arming(
    hass, monkeypatch, tmp_path, pair, fault
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        endpoint, _ = pair
        writer.get_extra_info.return_value = endpoint
        monkeypatch.setattr(transport, "select", select)
        reserve = session.journal.reserve
        armed = []

        def stop():
            armed.append(session._action is not None)
            session.abort()

        async def reserve_and_queue(*args):
            await reserve(*args)
            interrupt(pair, fault, TRIGGER)
            if fault == "reader":
                session.runtime._reader.feed_data(TRIGGER)
            if fault == "partial":
                await receive(100.1, TRIGGER[:6])
                assert session.runtime.decoder.incomplete_reading
            asyncio.get_running_loop().call_soon(stop)

        monkeypatch.setattr(session.journal, "reserve", reserve_and_queue)
        with pytest.raises(HomeAssistantError) as error:
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": ids(hass)["boost"]}, blocking=True
            )
        assert error.value.translation_key == "bde_control_aborted"
        assert armed == [False]
        assert session.journal.record.status == "aborted"
        assert not session.blocked and not session.attempted
        writer.write.assert_not_called()
        if fault == "input":
            assert endpoint.recv(256) == TRIGGER
