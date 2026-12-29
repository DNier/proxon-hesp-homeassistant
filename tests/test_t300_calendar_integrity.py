"""Only two intact D06 copies on a consistent host timeline settle an old intent."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import t300_clock_qualification as clock
from custom_components.proxon_hesp.t300_commands import CommandRejected
from tests.test_t300_clock_qualification import WORDS, Port, seed_clock, setup


@pytest.mark.parametrize("block", [False, True])
@pytest.mark.parametrize("jump", [-4, -0.25, 0.25, 4])
async def test_clock_jump_keeps_matching_calendar_pending(
    tmp_path, monkeypatch, block, jump
):
    """Even a transient jump between identical calendars invalidates the run."""
    command, guard, path = await setup(tmp_path)
    token = await seed_clock(guard)
    original = path.read_bytes()
    port = command.port

    class Wall(datetime):
        offset = 0

        @classmethod
        def now(cls, tz):
            return datetime(2026, 12, 6, 11, 30, tzinfo=UTC) + timedelta(
                seconds=cls.offset
            )

    monkeypatch.setattr(clock, "datetime", Wall)
    if block:
        port.config = SimpleNamespace(reference_control=True)

        async def read(check_dispatch):
            check_dispatch()
            port.calls.append((3, 200, 7))
            Wall.offset = jump if len(port.calls) == 2 else 0
            return list(WORDS)

        port.read_clock_words = read
    else:

        def adjust(function, address):
            if address == 206:
                Wall.offset = jump if len(port.calls) == 8 else 0

        port.hook = adjust

    with pytest.raises(CommandRejected, match="t300_clock_reconciliation_read_failed"):
        await command.reconcile_clock_minute(
            expected_words=WORDS, expected_operation_id=token
        )
    assert command.last_clock_check.snapshot()["copies_equal"] is True
    assert len(port.calls) == (3 if block else 15)
    assert path.read_bytes() == original
    assert guard.pending and command.inhibited
    assert not command.operation_lock.locked()
    assert port.writes == 0


@pytest.mark.parametrize(
    ("edges_ms", "complete"),
    [
        ((0, 100, 50, 300), False),  # Between the two copies.
        ((0, 100, 200, 150), False),  # Within the second reply.
        ((0, 100, 100, 100), True),  # Equal timestamps are possible.
        ((0, 100, 200, 1300), True),  # At the normal drift limit.
        ((0, 100, 200, 1301), False),
    ],
)
def test_d06_requires_ordered_wall_time_even_within_drift_limit(edges_ms, complete):
    base = datetime(2026, 12, 6, 11, 30, tzinfo=UTC)
    utc = [(base + timedelta(milliseconds=ms)).isoformat() for ms in edges_ms]
    words = tuple(WORDS)
    requests = (
        clock.ClockBlockBracket(200, words, utc[0], utc[1], 0, 100_000_000),
        clock.ClockBlockBracket(200, words, utc[2], utc[3], 200_000_000, 300_000_000),
    )
    assert clock.CalendarObservation(words, requests).complete is complete


@pytest.mark.parametrize(
    ("position", "change"),
    [
        (2, {"address": 203}),
        (7, {"word": WORDS[0] + 1}),
        (13, {"word": True}),
        (13, {"start_monotonic_ns": 0}),
    ],
)
async def test_fourteen_replies_alone_do_not_prove_two_calendars(position, change):
    observation = await clock.read_calendar(Port(), clock.time.monotonic() + 30)
    assert observation.complete
    requests = list(observation.requests)
    requests[position] = replace(requests[position], **change)
    assert not replace(observation, requests=tuple(requests)).complete


@pytest.mark.parametrize(
    ("words", "complete"),
    [
        ((0, 0, 5, 1, 1, 27, 1), True),
        ((0, 0, 4, 1, 1, 27, 1), False),  # Yesterday's weekday.
        ((0, 0, 5, 1, 1, 27), False),  # No display format.
        ((0, 0, 5, 1, 1, 27, True), False),
    ],
)
def test_identical_blocks_still_require_a_complete_calendar(words, complete):
    # A real UTC rollover in the host brackets is continuous.
    before = "2026-12-31T23:59:59+00:00"
    after = "2027-01-01T00:00:00+00:00"
    requests = (
        clock.ClockBlockBracket(200, words, before, after, 0, 1_000_000_000),
        clock.ClockBlockBracket(200, words, after, after, 1_000_000_000, 1_000_000_001),
    )
    assert clock.CalendarObservation(words, requests).complete is complete
