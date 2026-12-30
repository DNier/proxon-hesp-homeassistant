"""Silence after a P2 receive must end only the outstanding operation."""

import asyncio
from unittest.mock import call

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import bde_session
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_receiver_latency import prepare, queued
from tests.test_bde_session import begin
from tests.test_bde_session import panel_fixture as panel_fixture
from tests.test_bde_transaction import NEXT, TRIGGER, reply


async def until_request(change, step):
    if step == "readback":
        await change.set_once()
    elif step == "set":
        await prepare(change)
    elif step == "initial":
        await change.rotation(change.before, PRESET, reply(0x195, 30))
    frames = {
        "preset": (PRESET, reply(0x195, 30)),
        "initial": (READ, reply(0x19A, change.before.boost)),
        "set": (change.command, ACK),
        "readback": (READ, reply(0x19A, change.after.boost)),
    }
    request, response = frames[step]
    at = 100 + change.turn * 4.9
    change.expected.append(call(request))
    await change.receive(at, TRIGGER)
    assert change.writer.write.call_args_list == change.expected
    return at, response


@pytest.mark.parametrize("step", ["preset", "initial", "set", "readback"])
@pytest.mark.parametrize("closing", [False, True])
async def test_reply_and_closing_deadlines_without_next_receive(
    change, monkeypatch, step, closing
):
    at, response = await until_request(change, step)
    session = change.session
    action = session._action
    timer = session._silence_timer
    assert timer is not None
    if closing:
        await change.receive(at + 0.021, response)
        # The missing 02DF deadline is relative to the trigger, not the ACK.
        last_valid = at + 0.100
    else:
        last_valid = at + 0.060 - 1e-9
    monkeypatch.setattr(bde_session.time, "monotonic", lambda: last_valid)
    session._watch_silence(action)
    assert timer.cancelled() and session._silence_timer is not None
    assert not session.pending.done()
    monkeypatch.setattr(bde_session.time, "monotonic", lambda: last_valid + 1e-9)
    session._watch_silence(action)
    await change.rejected({"set": "acknowledgement", "readback": "readback"}.get(step))
    assert session._silence_timer is None


async def test_regular_silence_after_02df_is_measured_from_latest_frame(
    change, monkeypatch
):
    at, response = await until_request(change, "set")
    await change.receive(at + 0.021, response)
    await change.receive(at + 0.100, NEXT)
    session = change.session
    action = session._action
    monkeypatch.setattr(bde_session.time, "monotonic", lambda: at + 0.450)
    session._watch_silence(action)
    change.assert_waiting()
    monkeypatch.setattr(bde_session.time, "monotonic", lambda: at + 0.450000001)
    session._watch_silence(action)
    await change.rejected("cyclic_values")
    assert session._silence_timer is None


async def test_timer_after_delayed_trigger_still_accepts_queued_reply(
    change, monkeypatch
):
    at = 100 + change.turn * 4.9
    await queued(change.receive, monkeypatch, at, TRIGGER, 0.001)
    change.expected.append(call(PRESET))
    session = change.session
    # A reply delivered at 59.5 ms can still reach the reader at 60.5 ms
    # because the trigger itself reached that reader at 1 ms.
    with monkeypatch.context() as patch:
        patch.setattr(bde_session.time, "monotonic", lambda: at + 0.060)
        session._watch_silence(session._action)
    assert not session.pending.done()
    await queued(change.receive, monkeypatch, at + 0.0595, reply(0x195, 30), 0.001)
    await change.receive(at + 0.080, NEXT)
    assert not session.pending.done()
    session.abort()
    await change.rejected()


async def test_event_loop_watchdog_does_not_close_receiver_or_recording(
    change, monkeypatch
):
    session = change.session
    capture = session.runtime.capture
    capture.start()
    try:
        at, _ = await until_request(change, "set")
        # Clock the silence from here in real time. No further receive,
        # disconnect or explicit invocation of the callback.
        loop = asyncio.get_running_loop()
        start = loop.time()
        with monkeypatch.context() as patch:
            patch.setattr(
                bde_session.time, "monotonic", lambda: at + (loop.time() - start)
            )
            await change.rejected("acknowledgement")
        assert session._silence_timer is None
        assert session.runtime.connected and capture.reason == "recording"
        count = len(capture.chunks)
        await change.receive(at + 1, ACK)
        assert len(capture.chunks) == count + 1
        assert session.blocked and session.confirmed == 0
        change.writer.close.assert_not_called()
    finally:
        capture.stop()


async def test_first_frame_starts_watch_and_old_callback_cannot_abort_new_action(panel):
    runtime, writer, _, _ = panel
    session = runtime._bde_session
    first = await begin(runtime)
    assert session._silence_timer is None
    old = session._action
    at = bde_session.time.monotonic()
    runtime._capture_data(TRIGGER, at)
    timer = session._silence_timer
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert timer.cancelled() and session._silence_timer is None
    second = await begin(runtime)
    runtime._capture_data(TRIGGER, at)
    current = session._silence_timer
    session._watch_silence(old)
    assert session._silence_timer is current and not current.cancelled()
    assert not session.pending.done()
    session.abort()
    with pytest.raises(HomeAssistantError):
        await second
    assert current.cancelled() and session._silence_timer is None
    writer.write.assert_not_called()


@pytest.mark.parametrize("remaining", [22.0, 21.9995])
async def test_socket_check_cannot_consume_the_set_reserve(
    change, monkeypatch, remaining
):
    at = await prepare(change)
    # Budget one millisecond for socket readiness and five for turnaround.
    ready = at + 0.001
    change.session._action.deadline = ready + 0.005 + remaining
    checks = 0

    def delay(*args):
        nonlocal checks
        checks += 1
        if checks == 1:
            monkeypatch.setattr(bde_session.time, "monotonic", lambda: ready)
        return [], args[1], []

    monkeypatch.setattr(bde_session, "select", delay)
    await change.receive(at, TRIGGER)
    assert checks == 2  # The final recheck must enforce the full reserve.
    if remaining == 22:
        change.expected.append(call(change.command))
        change.session.abort()
        await change.rejected("acknowledgement")
    else:
        await change.rejected()
