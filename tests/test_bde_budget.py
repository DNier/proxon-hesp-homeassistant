"""Verify P2 command budgets on the HA switch with synthetic TCP deliveries."""

from unittest.mock import call

import pytest

from custom_components.proxon_hesp import bde_session
from tests.test_bde_ha_boost_transitions import PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import NEXT, TRIGGER, reply


@pytest.mark.parametrize("remaining", [0.001, 31.499, 31.5])
async def test_two_reads_need_two_rotations_before_the_set_reserve(change, remaining):
    at = 100 + change.turn * 4.9
    change.session._action.deadline = at + remaining
    await change.receive(at, TRIGGER)
    if remaining == 31.5:
        change.expected.append(call(PRESET))
        change.session.abort()
    await change.rejected()


async def late_cycle(change, base, period, *, spoil_lead, direct=None, after=False):
    """Keep the original trigger cadence checks, varying the next lead-in."""
    for index, raw in enumerate(cycle(change.after if after else change.before)):
        at = base + (index // 2 * 100 + index % 2 * 80) / 1000
        if index >= 6:
            at += period - 4.9
        if index == 97 and spoil_lead:
            at -= 0.007
        await change.receive(at, raw)
        if index == 0 and direct is not None:
            request, response = direct
            change.expected.append(call(request))
            assert change.writer.write.call_args_list == change.expected
            await change.receive(at + 0.021, response)
    assert change.writer.write.call_args_list == change.expected


@pytest.mark.parametrize("extra", [0.0, 0.001])
async def test_second_read_needs_room_for_set_before_preset_expiry(change, extra):
    first = 100 + change.turn * 4.9
    for offset in range(5):
        await late_cycle(
            change,
            first + offset * 5.05 + (extra if offset else 0),
            5.05 if offset else 5.05 + extra,
            # Keep each of the first four following triggers ineligible.
            spoil_lead=offset < 4,
            direct=None if offset else (PRESET, reply(0x195, 30)),
        )
    assert not change.session.pending.done()
    # At exactly 25.25 s one 4.75 s rotation still fits.
    await change.receive(first + 25.25 + extra, TRIGGER)
    if not extra:
        change.expected.append(call(READ))
        change.session.abort()
    await change.rejected()


@pytest.mark.parametrize("overrun", [0.0, 0.0004])
async def test_socket_readiness_cannot_outlive_the_preset(change, monkeypatch, overrun):
    first = 100 + change.turn * 4.9
    # Positive case: reserve the last 5 ms for the serial turnaround.
    # Negative case: readiness itself expires before a send can be scheduled.
    ready = first + 30 + overrun if overrun else first + 30 - 0.005
    period = (30 - (0 if overrun else 0.005) - 0.0006) / 6
    for offset in range(6):
        # 0195 at t0. Only the sixth trigger qualifies for the 019A pre-read.
        direct = {
            0: (PRESET, reply(0x195, 30)),
            5: (READ, reply(0x19A, change.before.boost)),
        }.get(offset)
        await late_cycle(
            change,
            first + offset * period,
            period,
            spoil_lead=offset < 4,
            direct=direct,
        )

    checks = 0

    def delay(*args):
        nonlocal checks
        checks += 1
        if checks == 1:
            monkeypatch.setattr(bde_session.time, "monotonic", lambda: ready)
        return [], args[1], []

    monkeypatch.setattr(bde_session, "select", delay)
    # Both readiness checks finish inside the 1.5 ms processing budget.
    await change.receive(first + 6 * period, TRIGGER)
    if overrun:
        await change.rejected()
        budget = change.session.diagnostics()["handoff_budget"]
        assert budget["limits"] == ["prerequisite_expired"]
        assert budget["elapsed_us"]["total"] < 1500
    else:
        change.expected.append(call(change.command))
        change.session.abort()
        await change.rejected("acknowledgement")


async def test_first_candidate_just_before_overall_deadline_never_queries(change):
    # First available trigger at 89.9991 s without changing the action timeout.
    start = 100 + change.turn * 4.9 + 0.007
    end = 100 + 89.9991
    period = (end - start) / 14
    for offset in range(14):
        await late_cycle(
            change, start + offset * period, period, spoil_lead=offset < 13
        )
    assert not change.session.pending.done()
    await change.receive(end, TRIGGER)
    await change.rejected()
    change.writer.write.assert_not_called()


@pytest.mark.parametrize("elapsed", [49.934, 49.935])
async def test_readback_needs_closure_by_fifty_seconds_after_set(change, elapsed):
    await change.set_once()
    start = 100 + change.turn * 4.9 + 0.007
    end = 100 + (change.turn - 1) * 4.9 + elapsed
    period = (end - start) / 9
    for offset in range(9):
        await late_cycle(
            change, start + offset * period, period, spoil_lead=offset < 8, after=True
        )
    change.assert_waiting()
    await change.receive(end, TRIGGER)
    if elapsed == 49.934:
        change.expected.append(call(READ))
        await change.receive(end + 0.021, reply(0x19A, change.after.boost))
        await change.receive(end + 0.066, NEXT)
        await change.confirmed()
    else:
        await change.rejected("readback")
