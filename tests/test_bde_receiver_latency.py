"""The P2 receive instant precedes resumption of the waiting HA reader."""

import asyncio
from unittest.mock import call

import pytest

from custom_components.proxon_hesp import bde_session
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_transaction import NEXT, TRIGGER, reply
from tests.test_bde_window import REQUEST


async def queued(receive, monkeypatch, at, raw, delay):
    """Advance the simulated clock after feed_data but before the reader runs."""
    with monkeypatch.context() as patch:
        observed = []

        def resume_late():
            observed.append(bde_session.time.monotonic())
            patch.setattr(bde_session.time, "monotonic", lambda: at + delay)

        # receive() synchronously feeds the block before yielding. This handle
        # is already queued when feed_data schedules the reader's wake-up.
        asyncio.get_running_loop().call_soon(resume_late)
        await receive(at, raw)
        assert observed == [at]


async def prepare(change):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    await change.rotation(change.before, READ, reply(0x19A, change.before.boost))
    return 100 + change.turn * 4.9


@pytest.mark.parametrize("delay", [0.0015, 0.0095])
async def test_stalled_trigger_cannot_start_set(change, monkeypatch, delay):
    at = await prepare(change)
    # Real lead-in 14 ms, apparent lead-in 15.5 or 23.5 ms. All qualify
    # on spacing alone, but the send budget is already exhausted.
    await queued(change.receive, monkeypatch, at - 0.006, TRIGGER, delay)
    assert change.writer.write.call_args_list == change.expected
    await change.rejected()


async def test_buffered_ack_after_processing_deadline_is_not_success(
    change, monkeypatch
):
    at = await prepare(change)
    await change.receive(at, TRIGGER)
    change.expected.append(call(change.command))
    assert change.writer.write.call_args_list == change.expected
    # A timely arrival cannot rescue dispatch after the 60 ms ACK limit.
    await queued(change.receive, monkeypatch, at + 0.056, ACK, 0.005)
    await change.rejected("acknowledgement")


async def test_expired_slot_during_socket_check_sends_nothing(change, monkeypatch):
    at = 100 + change.turn * 4.9
    action = change.session._action
    assert action is not None
    action.deadline = at + 0.0005

    def delay(*args):
        monkeypatch.setattr(bde_session.time, "monotonic", lambda: at + 0.001)
        return [], args[1], []

    # There is still time within the 1.5 ms slot, but the operation expired.
    monkeypatch.setattr(bde_session, "select", delay)
    await change.receive(at, TRIGGER)
    change.writer.write.assert_not_called()
    await change.rejected()


async def test_previous_request_also_includes_time_in_queue(change, monkeypatch):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    receive = change.receive

    async def delayed(at, raw):
        if raw == REQUEST:
            await queued(receive, monkeypatch, at, raw, 0.014)
        else:
            await receive(at, raw)

    # The callback after read() is fast, but the preceding request already
    # spent the entire 14 ms processing budget waiting for that read.
    monkeypatch.setattr(change, "receive", delayed)
    await change.rotation(change.before, READ, reply(0x19A, change.before.boost))
    await receive(100 + change.turn * 4.9, TRIGGER)
    assert change.writer.write.call_args_list == change.expected
    await change.rejected()


async def test_queued_boundary_cannot_validate_a_bad_pre_read(change, monkeypatch):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    at = 100 + change.turn * 4.9
    await change.receive(at, TRIGGER)
    change.expected.append(call(READ))
    assert change.writer.write.call_args_list == change.expected
    await change.receive(at + 0.021, reply(0x19A, change.before.boost))
    # The next regular 02DF arrived at 60 ms, not at the apparent 80 ms.
    await queued(change.receive, monkeypatch, at + 0.060, NEXT, 0.020)
    assert change.session.pending is None or change.session.pending.done()
    await change.rejected()


@pytest.mark.parametrize(
    ("trigger_delay", "ack", "boundary", "boundary_delay"),
    [
        # The trigger is dispatched in budget. The ACK is 60.5 ms after
        # receipt of 02D9, though only 59.5 ms after resuming the reader.
        (0.001, 0.0605, None, None),
        # The closing request is too early despite 20 ms spent in the queue.
        (0, 0.021, 0.060, 0.020),
        # Both packets meet the absolute bounds but are only 10 ms apart.
        (0, 0.059, 0.069, 0.005),
    ],
    ids=["late-ack", "early-02df", "short-ack-margin"],
)
async def test_queued_packets_cannot_confirm_set(
    change, monkeypatch, trigger_delay, ack, boundary, boundary_delay
):
    at = await prepare(change)
    await queued(change.receive, monkeypatch, at, TRIGGER, trigger_delay)
    change.expected.append(call(change.command))
    assert change.writer.write.call_args_list == change.expected
    await change.receive(at + ack, ACK)
    if boundary is not None:
        await queued(change.receive, monkeypatch, at + boundary, NEXT, boundary_delay)
    assert change.session.pending is None or change.session.pending.done()
    await change.rejected("acknowledgement")


async def test_within_budget_dispatch_can_complete_the_operation(change, monkeypatch):
    receive = change.receive

    async def delayed(at, raw):
        if raw in (TRIGGER, ACK, NEXT):
            await queued(receive, monkeypatch, at, raw, 0.001499)
        else:
            await receive(at, raw)

    monkeypatch.setattr(change, "receive", delayed)
    await change.early_readback()
    await change.rotation(change.after, converging=True)
    await change.confirmed()
    key = "on" if change.after.boost else "off"
    proof = change.session.runtime.diagnostics()["bde_boost_operations"][key]
    # Delivery of the ACK is not its later processing time.
    assert (
        proof["ms_from_set"]["acknowledgement"] == 14.501
    )  # 21 ms less 1.499 ms dispatch and 5 ms turnaround
