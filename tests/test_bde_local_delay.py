"""Delays before transport delivery must not extend a P2 slot."""

from unittest.mock import call

import pytest

from custom_components.proxon_hesp import bde_session
from custom_components.proxon_hesp.hesp import transport
from tests.test_bde_ha_boost_transitions import ACK
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_receiver_latency import prepare, queued
from tests.test_bde_transaction import NEXT, TRIGGER


def sample(lead, monkeypatch, at):
    """Run the actual timer at a virtual instant, suppress further samples."""
    lead.timer.cancel()
    with monkeypatch.context() as patch:
        patch.setattr(bde_session.time, "monotonic", lambda: at)
        lead.sample()
    lead.timer.cancel()
    monkeypatch.setattr(lead, "sample", lambda: None)


@pytest.mark.parametrize(
    ("age", "queue", "permitted"),
    [
        (0.001499, 0, True),
        (0.0015, 0, False),
        (0.005, 0, False),
        (0.001, 0.0007, False),
        (0.0007, 0.0007, True),
        (-0.0002, 0.0004, False),
    ],
)
async def test_time_before_callback_and_in_queue_share_one_budget(
    change, monkeypatch, age, queue, permitted
):
    at = await prepare(change)
    # Verify the handoff on the final possible SET opportunity.
    change.session._action.deadline = at + 23
    lead = change.session._lead
    sample(lead, monkeypatch, at - age)
    assert lead.empty_at == at - age
    await queued(change.receive, monkeypatch, at, TRIGGER, queue)
    assert change.session._lead is None
    if permitted:
        change.expected.append(call(change.command))
        change.session.abort()
    assert change.writer.write.call_args_list == change.expected
    await change.rejected("acknowledgement" if permitted else None)


@pytest.mark.parametrize("reason", ["missing", "socket", "reader", "replaced", "error"])
async def test_no_proof_for_queued_input_or_another_reader(change, monkeypatch, reason):
    at = await prepare(change)
    lead = change.session._lead
    runtime = change.session.runtime
    lead.timer.cancel()
    with monkeypatch.context() as patch:
        if reason == "socket":
            patch.setattr(transport, "select", lambda *args: ([1], [], []))
        elif reason == "reader":
            patch.setattr(transport.ReceiptReader, "has_pending_data", True)
        elif reason == "error":
            patch.setattr(transport.select, "side_effect", OSError)
        if reason == "missing":
            monkeypatch.setattr(lead, "sample", lambda: None)
        else:
            sample(lead, monkeypatch, at - 0.0002)
    if reason == "replaced":
        assert lead.empty_at is not None
        monkeypatch.setattr(runtime, "_reader", transport.ReceiptReader())
    else:
        assert lead.empty_at is None
    await change.receive(at, TRIGGER)
    await change.rejected()


async def test_readable_socket_keeps_the_earlier_sample(change, monkeypatch):
    at = await prepare(change)
    lead = change.session._lead
    lead.timer.cancel()
    with monkeypatch.context() as patch:
        patch.setattr(bde_session.time, "monotonic", lambda: at - 0.002)
        lead.sample()
        assert lead.empty_at == at - 0.002
        patch.setattr(transport, "select", lambda *args: ([1], [], []))
        sample(lead, monkeypatch, at - 0.0001)
        assert lead.empty_at == at - 0.002
    await change.receive(at, TRIGGER)
    assert change.writer.write.call_args_list == change.expected
    assert not change.session._action.write_attempted
    change.session.abort()
    await change.rejected()


async def test_readback_delay_keeps_the_uncertain_set_interlocked(change, monkeypatch):
    await change.set_once()
    lead = change.session._lead
    lead.timer.cancel()
    monkeypatch.setattr(lead, "sample", lambda: None)
    await change.receive(100 + change.turn * 4.9, TRIGGER)
    await change.rejected("readback")


async def test_abort_discards_timer_even_if_callback_is_already_due(change):
    await prepare(change)
    lead = change.session._lead
    timer = lead.timer
    change.session.abort()
    assert change.session._lead is None and timer.cancelled()
    lead.sample()
    assert lead.timer is timer and lead.empty_at is None
    await change.rejected()


@pytest.mark.parametrize("lead_ms", [13.4, 13.999, 14.0])
async def test_transport_delivery_cannot_hide_a_short_lead(
    change, monkeypatch, lead_ms
):
    at = await prepare(change)
    lead = change.session._lead
    request = at - 0.020
    sample(lead, monkeypatch, request + lead_ms / 1000)
    # Callback and reader both see a valid lead, but the bytes might have
    # arrived before 14 ms if the last empty check was still too early.
    await change.receive(request + 0.0142, TRIGGER)
    if lead_ms >= 14:
        change.expected.append(call(change.command))
        change.session.abort()
    assert change.writer.write.call_args_list == change.expected
    await change.rejected("acknowledgement" if lead_ms >= 14 else None)


@pytest.mark.parametrize(
    ("arrival", "dispatch", "accepted"),
    [(0.0595, 0.0605, True), (0.0596, 0.0605, False), (0.0595, 0.0606, False)],
)
async def test_empty_check_margin_preserves_independent_clocks(
    change, monkeypatch, arrival, dispatch, accepted
):
    at = await prepare(change)
    sample(change.session._lead, monkeypatch, at - 0.0004)
    await queued(change.receive, monkeypatch, at, TRIGGER, 0.001)
    change.expected.append(call(change.command))
    await queued(change.receive, monkeypatch, at + arrival, ACK, dispatch - arrival)
    pending = change.session.pending
    assert (pending is not None and not pending.done()) == accepted
    if accepted:
        change.session.abort()
    await change.rejected("acknowledgement")


@pytest.mark.parametrize("closing", [False, True])
@pytest.mark.parametrize("event", ["in_time", "late", "silence"])
async def test_queued_trigger_must_not_extend_the_reply_window(
    change, monkeypatch, closing, event
):
    at = await prepare(change)
    session = change.session
    origin = at - 0.0011
    sample(session._lead, monkeypatch, origin)
    await change.receive(at, TRIGGER)
    change.expected.append(call(change.command))
    assert change.writer.write.call_args_list == change.expected
    if closing:
        await change.receive(at + 0.021, ACK)
    last_valid = origin + (0.100 if closing else 0.060 - 1e-9)
    if event == "silence":
        monkeypatch.setattr(bde_session.time, "monotonic", lambda: last_valid)
        session._watch_silence(session._action)
        assert not session.pending.done()
        monkeypatch.setattr(bde_session.time, "monotonic", lambda: last_valid + 1e-9)
        session._watch_silence(session._action)
    else:
        when = last_valid if event == "in_time" else last_valid + 1e-9
        await change.receive(when, NEXT if closing else ACK)
        if event == "in_time":
            assert session.pending and not session.pending.done()
            session.abort()
    assert session.pending is None or session.pending.done()
    await change.rejected(
        "cyclic_values" if event == "in_time" and closing else "acknowledgement"
    )
