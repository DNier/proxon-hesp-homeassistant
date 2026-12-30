"""One unused P2 rotation at 019A, never a repeated read or write."""

from unittest.mock import call

import pytest

from custom_components.proxon_hesp import bde_session
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import cycle
from tests.test_bde_local_delay import sample
from tests.test_bde_receiver_latency import queued
from tests.test_bde_transaction import NEXT, TRIGGER, reply


async def late_trigger(change, monkeypatch, *, before=0.001438042, delay=0.000065542):
    """The transport saw 02D9 in time. The HA reader woke after 1.503584 ms."""
    at = 100 + change.turn * 4.9
    sample(change.session._lead, monkeypatch, at - before)
    await queued(change.receive, monkeypatch, at, TRIGGER, delay)
    assert change.writer.write.call_args_list == change.expected
    return at


async def wait_one_turn(change, monkeypatch):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    session = change.session
    action = session._action
    first = action._first
    deadline = action.deadline
    at = await late_trigger(change, monkeypatch)
    assert session.pending is not None and not session.pending.done()
    assert session._action is action and action.deadline == deadline
    assert action._first == first == action._last and action._pre_read is None
    assert not action._gate.pending and action._response is None
    assert not action.write_attempted
    assert session.attempted == 0
    return at


async def finish_unused(change, at, state):
    for i, frame in enumerate(cycle(state)[1:], 1):
        await change.receive(at + (i // 2 * 100 + i % 2 * 80) / 1000, frame)
    change.turn += 1
    assert change.writer.write.call_args_list == change.expected


async def test_only_one_set_after_unused_019a_window(change, monkeypatch):
    at = await wait_one_turn(change, monkeypatch)
    await finish_unused(change, at, change.before)
    await change.rotation(change.before, READ, reply(0x19A, change.before.boost))
    await change.rotation(change.lagging, change.command, ACK)
    await change.rotation(change.lagging, READ, reply(0x19A, change.after.boost))
    change.assert_waiting()
    await change.rotation(change.after, converging=True)
    await change.confirmed()
    assert change.writer.write.call_args_list == [
        call(PRESET),
        call(READ),
        call(change.command),
        call(READ),
    ]
    assert change.session.reservations_started == 1
    details = change.session.diagnostics()
    assert details["handoff_rejections"] == {}
    assert details["boost_baseline_wait_us"] == {
        "before_delivery": 1438.042,
        "queue": 65.542,
    }
    details["boost_baseline_wait_us"].clear()
    assert change.session.diagnostics()["boost_baseline_wait_us"]["queue"] == 65.542


@pytest.mark.parametrize(
    "event", ["panel", "revoke", "second", "split", "extra", "late_close", "bad_lead"]
)
async def test_no_second_chance_after_change_or_next_miss(change, monkeypatch, event):
    at = await wait_one_turn(change, monkeypatch)
    if event == "revoke":
        change.session.configure(frozenset())
    if event == "split":
        await change.receive(at + 0.08, NEXT[:4])
    elif event == "late_close":
        await change.receive(at + 0.096, NEXT)
    elif event == "extra":
        await change.receive(at + 0.021, reply(0x19A, change.before.boost))
    elif event == "bad_lead":
        frames = cycle(change.before)
        for i, raw in enumerate(frames[1:], 1):
            t = at + (i // 2 * 100 + i % 2 * 80) / 1000
            await change.receive(t - (0.007 if i == 97 else 0), raw)
        await change.receive(at + 4.9, TRIGGER)
    else:
        await finish_unused(
            change, at, change.after if event == "panel" else change.before
        )
        if event == "second":
            await late_trigger(change, monkeypatch)
    await change.rejected()
    if event == "second":
        assert change.session.diagnostics()["abort_step"] == "baseline"
    assert change.writer.write.call_args_list == [call(PRESET)]


@pytest.mark.parametrize("intervention", [False, True])
async def test_stale_socket_sample_before_set(change, monkeypatch, intervention):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    await change.rotation(change.before, READ, reply(0x19A, change.before.boost))
    action = change.session._action
    before = action._pre_read, action.deadline
    at = await late_trigger(change, monkeypatch, before=0.00243822, delay=0.000198922)
    assert not action.write_attempted and not action._gate.pending
    await finish_unused(change, at, change.after if intervention else change.before)
    assert (action._pre_read, action.deadline) == before
    if intervention:
        await change.rejected()
        return
    await change.rotation(change.lagging, change.command, ACK)
    await change.rotation(change.lagging, READ, reply(0x19A, change.after.boost))
    await change.rotation(change.after, converging=True)
    await change.confirmed()


async def test_queue_delay_does_not_repeat_a_setting(change, monkeypatch):
    await change.set_once()
    await late_trigger(change, monkeypatch)
    await change.rejected("readback")
    assert "boost_baseline_wait_us" not in change.session.diagnostics()


@pytest.mark.parametrize(
    "fault", ["delivery", "queue", "expired", "previous", "transport", "closing"]
)
async def test_missed_baseline_requires_otherwise_usable_window(
    change, monkeypatch, fault
):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    session = change.session
    if fault == "expired":
        session._action.deadline = 100 + change.turn * 4.9 + 31
    if fault == "previous":
        session._previous_read_in_time = False
    if fault == "transport":
        monkeypatch.setattr(bde_session, "select", lambda *args: ([1], [], []))
    if fault == "closing":
        change.writer.is_closing.return_value = True
    await late_trigger(
        change,
        monkeypatch,
        before=0.0015 if fault == "delivery" else 0.001438042,
        delay=0.003 if fault == "queue" else 0.000065542,
    )
    await change.rejected()
    assert "boost_baseline_wait_us" not in session.diagnostics()
