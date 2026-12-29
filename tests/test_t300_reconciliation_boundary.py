"""Cross the limit on the last H206 or revoke control during read-only recovery."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import t300_clock_qualification as clock
from custom_components.proxon_hesp import t300_commands as commands
from tests.test_t300_clock_qualification import TARGET, WORDS, seed_clock, setup
from tests.test_t300_commands import Port, controller


@pytest.mark.parametrize("phase", ["read", "reconcile"])
@pytest.mark.parametrize("elapsed", [29.999, 30, 30.001])
async def test_last_reply_must_meet_deadline(tmp_path, monkeypatch, phase, elapsed):
    # A transport callback can finish without yielding to asyncio's timer.
    # No sleep or process-wide monotonic clock patch is needed.
    ticks = SimpleNamespace(now=0)
    fake = SimpleNamespace(
        monotonic=lambda: ticks.now,
        monotonic_ns=lambda: int(ticks.now * 1_000_000_000),
    )

    class Wall(datetime):
        @classmethod
        def now(cls, tz):
            return datetime(2026, 12, 6, 11, 30, tzinfo=UTC) + timedelta(
                seconds=ticks.now
            )

    monkeypatch.setattr(clock, "datetime", Wall)
    monkeypatch.setattr(clock, "time", fake)
    monkeypatch.setattr(commands, "time", fake)
    command, guard, path = await setup(tmp_path)
    port = command.port
    target = 2
    late = elapsed >= 30

    def advance(function, address):
        if address == 206 and port.calls.count((3, 206)) == target:
            ticks.now = elapsed

    port.hook = advance
    if phase == "reconcile":
        token = await seed_clock(guard)
        original = path.read_bytes()
        port.words.update(dict(enumerate(TARGET, 200)))
        action = command.reconcile_clock_minute(
            expected_words=TARGET, expected_operation_id=token
        )
        if late:
            with pytest.raises(
                commands.CommandRejected, match="reconciliation_read_failed"
            ):
                await action
            assert guard.pending and command.inhibited and path.read_bytes() == original
        else:
            result = await action
            assert result.status == "explicitly_reconciled" and not result.acknowledged
            assert guard.pending is None
        assert port.writes == 0
    else:
        if late:
            with pytest.raises(TimeoutError):
                await clock.read_calendar(port, deadline=30)
        else:
            assert (await clock.read_calendar(port, deadline=30)).words == tuple(WORDS)
        assert not port.writes and guard.pending is None
    assert port.calls[-1] == (3, 206)
    assert not command.operation_lock.locked()


@pytest.mark.parametrize("where", ["reload", "firmware", "readback", "unchanged"])
async def test_generic_reconciliation_does_not_outlive_owner(where):
    port = Port("lost_ack")
    cmd = controller(port)
    with pytest.raises(commands.CommandUnconfirmed):
        await cmd.apply(commands.propose_d04(True))
    before = cmd.write_guard.pending
    previous = port.writes
    port.calls.clear()
    reload_guard = cmd.write_guard.reload
    read = port._read

    async def reload_with_revocation():
        await reload_guard()
        if where == "reload":
            cmd.revoke_intents()

    async def read_then_revoke(function, address, count):
        word = await read(function, address, count)
        if (where, address) in (("firmware", 81), ("readback", 25)):
            cmd.revoke_intents()
        return word

    cmd.write_guard.reload = reload_with_revocation
    port._read = read_then_revoke
    action = cmd.reconcile(expected_raw=1, expected_operation_id=before["operation_id"])
    if where == "unchanged":
        result = await action
        assert result.status == "explicitly_reconciled" and not result.acknowledged
        assert not cmd.inhibited and cmd.write_guard.pending is None
    else:
        with pytest.raises(commands.CommandRejected, match="intent_revoked"):
            await action
        assert cmd.inhibited and cmd.write_guard.pending == before
    length = {"reload": 0, "firmware": 1, "readback": 2, "unchanged": 2}[where]
    assert port.calls == [(4, 81), (3, 25)][:length]
    assert port.writes == previous == 1 and not cmd.operation_lock.locked()
