"""Compare passive candidates with the real gate on an in-memory receiver."""

import asyncio
from contextlib import contextmanager

import pytest

from custom_components.proxon_hesp import bde_session
from custom_components.proxon_hesp.hesp.bde_window import DeliveryWindow
from tests import test_bde_ha_replay as replay
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_temperature_ha import _cycle
from tests.test_bde_transaction import COMFORT, NEXT, TRIGGER
from tests.test_bde_window import _time
from tests.test_p2_receive_timing import timing as timing


@contextmanager
def delayed_check(monkeypatch, seconds, queue=0.0):
    """Spend the same delivery budget in the reader queue and the sequence check."""
    clock = bde_session.time.monotonic
    gate = DeliveryWindow.feed
    elapsed = 0.0

    def resume():
        nonlocal elapsed
        elapsed = queue

    def check(self, data, now, delivered_at):
        nonlocal elapsed
        frames = gate(self, data, now, delivered_at)
        assert self.ready and data == TRIGGER
        assert elapsed == queue
        elapsed += seconds
        return frames

    with monkeypatch.context() as patch:
        patch.setattr(bde_session.time, "monotonic", lambda: clock() + elapsed)
        patch.setattr(DeliveryWindow, "feed", check)
        # TCP delivery is synchronous. Dispatch follows the already queued resume.
        asyncio.get_running_loop().call_soon(resume)
        yield
    assert elapsed == queue + seconds


async def test_active_gate_expires_during_trigger_check(change, monkeypatch):
    deadline = change.session._action.deadline
    with delayed_check(monkeypatch, 0.0015):
        await change.receive(100 + change.turn * 4.9, TRIGGER)
    change.writer.write.assert_not_called()
    assert change.session.diagnostics()["skipped_initial_slots"] == 1
    assert not change.session.pending.done()
    assert change.session._action.deadline == deadline
    change.session.abort()
    await change.rejected()


async def prime(feed):
    frames = _cycle(COMFORT)
    first = 5 * 98
    for i in range(first):
        await feed(_time(i) + 0.1, frames[i % 98])
    return _time(first) + 0.1


@pytest.mark.parametrize(
    ("delay", "queue", "valid"),
    [
        (0.001499999, 0.0, True),
        (0.0015, 0.0, False),
        (0.003, 0.0, False),
        (0.0007, 0.0007, True),
        (0.0008, 0.0008, False),
        (0.0002, 0.0015, False),
    ],
)
async def test_passive_comparison_expires_on_the_same_boundary(
    hass, timing, monkeypatch, tmp_path, delay, queue, valid
):
    hass.config.config_dir = str(tmp_path)
    monkeypatch.setattr(replay, "cycle", _cycle)
    async with replay.replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        at = await prime(feed)
        with delayed_check(monkeypatch, delay, queue):
            await feed(at, TRIGGER)
        await feed(at + 0.080, NEXT)
        report = await timing(session.entry)
        for key in ("boost", "target"):
            result = report["recent"][key]
            assert result["status"] == ("matched" if valid else "local_delay")
            assert result["consecutive_closed_slots"] == (2 if valid else 0)
        counters = report["timing"]
        assert counters["timing_candidates"] == 2
        assert counters["candidates_late_on_dispatch"] == int(queue >= 0.0015)
        assert counters["candidates_late_during_check"] == int(
            not valid and queue < 0.0015
        )
        assert counters["longest_fast_candidate_run"] == 1 + valid
        writer.write.assert_not_called()


@pytest.mark.parametrize("event", ["queued", "eof", "error"])
async def test_interrupted_receiver_cannot_supply_a_current_comparison(
    hass, monkeypatch, tmp_path, event
):
    hass.config.config_dir = str(tmp_path)
    monkeypatch.setattr(replay, "cycle", _cycle)
    async with replay.replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        await prime(feed)
        assert session.recent_timing()["boost"]["status"] == "matched"
        reader = session.runtime._reader
        if event == "queued":
            reader.feed_data(TRIGGER)
        elif event == "eof":
            reader.feed_eof()
        else:
            reader.set_exception(ConnectionResetError())
        # Snapshot before the receiver coroutine resumes and processes the event.
        assert session.recent_timing() is None
        writer.write.assert_not_called()
