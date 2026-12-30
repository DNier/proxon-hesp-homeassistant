"""A P2 request and its reply need a consistent, live dispatch window."""

from unittest.mock import call

import pytest

from custom_components.proxon_hesp import bde_session
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_receiver_latency import prepare, queued
from tests.test_bde_transaction import NEXT, TRIGGER, reply


@pytest.mark.parametrize("delay", [0.0015, 0.003])
async def test_set_budget_calculation_cannot_outlive_the_slot(
    change, monkeypatch, delay
):
    at = await prepare(change)
    action = change.session._action
    attempts = change.session.attempted
    clock = at

    original = action._send_limit

    def delayed_limit():
        nonlocal clock
        limit = original()
        clock = at + delay
        return limit

    def check(*args):
        monkeypatch.setattr(bde_session.time, "monotonic", lambda: clock)
        monkeypatch.setattr(action, "_send_limit", delayed_limit)
        return [], args[1], []

    monkeypatch.setattr(bde_session, "select", check)
    await change.receive(at, TRIGGER)
    assert change.writer.write.call_args_list == change.expected
    assert change.session.attempted == attempts
    await change.rejected()


@pytest.mark.parametrize("fault", ["clock", "abort"])
async def test_set_requires_a_current_window_after_socket_check(
    change, monkeypatch, fault
):
    at = await prepare(change)

    def check(*args):
        if fault == "abort":
            change.session.abort()
        else:
            # Still inside 1.5 ms of transport delivery, but earlier than
            # the reader's decision to use this slot.
            monkeypatch.setattr(bde_session.time, "monotonic", lambda: at + 0.0004)
        return [], args[1], []

    monkeypatch.setattr(bde_session, "select", check)
    await queued(change.receive, monkeypatch, at, TRIGGER, 0.0008)
    assert change.writer.write.call_args_list == change.expected
    await change.rejected()


@pytest.mark.parametrize("write", [False, True], ids=["pre-read", "set"])
@pytest.mark.parametrize("delay", [0.0005, 0.001])
async def test_reply_must_follow_socket_dispatch(change, monkeypatch, write, delay):
    at = await prepare(change) if write else 100 + change.turn * 4.9

    with monkeypatch.context() as patch:
        immediate = bde_session.select

        def check(*args):
            # Delay only the initial socket check. The timer checks it again.
            patch.setattr(bde_session, "select", immediate)
            patch.setattr(bde_session.time, "monotonic", lambda: at + 0.001)
            return [], args[1], []

        patch.setattr(bde_session, "select", check)
        await change.receive(at, TRIGGER)
    change.expected.append(call(change.command if write else PRESET))
    assert change.writer.write.call_args_list == change.expected
    # The bytes were delivered after the trigger but no later than dispatch.
    # A queueing delay makes the response look plausible to the reader.
    await queued(
        change.receive,
        monkeypatch,
        at + delay,
        ACK if write else reply(0x195, 30),
        0.02,
    )
    assert change.session.pending is None or change.session.pending.done()
    await change.rejected("acknowledgement" if write else None)


@pytest.mark.parametrize("reason", ["rollback", "expired"])
async def test_confirmation_needs_a_current_completion_time(
    change, monkeypatch, reason
):
    await prepare(change)
    await change.rotation(change.after, change.command, ACK)
    at = 100 + change.turn * 4.9
    await change.receive(at, TRIGGER)
    change.expected.append(call(READ))
    await change.receive(at + 0.021, reply(0x19A, change.after.boost))
    action = change.session._action
    feed = action.feed
    clock = bde_session.time.monotonic

    def finish(*args, **kwargs):
        result = feed(*args, **kwargs)
        assert action.confirmed
        invalid = at if reason == "rollback" else action.deadline

        def once():
            monkeypatch.setattr(bde_session.time, "monotonic", clock)
            return invalid

        monkeypatch.setattr(bde_session.time, "monotonic", once)
        return result

    monkeypatch.setattr(action, "feed", finish)
    await change.receive(at + 0.08, NEXT)
    await change.rejected("unknown")
