"""Only fresh, explicit D06 readings after a sustained return can form a pair."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_clock_return import ClockReturn
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_pair import BASE, READ, sample, words


def receipt(number, seconds, jump=0):
    return {
        "poll_id": number,
        "request_end_utc": (BASE + timedelta(seconds=seconds + jump)).isoformat(),
        "request_end_monotonic_ns": round(seconds * 1e9),
    }


def gap(seconds=300, jump=0):
    return {
        "before": receipt(1, -seconds, jump),
        "after": receipt(5, 0),
        "sample_interval_ns": round(seconds * 1e9),
        "failed_cycles": 3,
    }


@pytest.fixture
def history():
    return ClockReturn(t300.POLL_INTERVAL)


def test_no_gap_on_start_or_short_failure(history):
    history.poll(receipt(1, 0), 1)
    history.poll(receipt(2, 600), 1)
    history.returned({**gap(), "before": None, "sample_interval_ns": None}, 1)
    history.returned(gap(299.999), 1)
    assert history.snapshot() is None
    longer = ClockReturn(timedelta(seconds=120))
    longer.returned(gap(359), 1)
    assert longer.snapshot() is None


@pytest.mark.parametrize(
    ("generation", "jump", "expected"),
    [(None, 0, "unknown_connection"), (1, 3, "ha_time_discontinuity")],
)
def test_unreliable_gap(history, generation, jump, expected):
    history.returned(gap(jump=jump), generation)
    history.poll(receipt(6, 31), 1)
    assert history.snapshot()["status"] == expected


@pytest.mark.parametrize(
    ("next_poll", "generation", "expected"),
    [
        (receipt(6, 30), 2, "connection_changed"),
        (receipt(6, 31, 5), 1, "ha_time_discontinuity"),
        (receipt(6, 60), 1, "previous_poll_too_old"),
        (receipt(6, -1), 1, "ha_time_discontinuity"),
    ],
)
def test_no_comparison_after_unstable_return(history, next_poll, generation, expected):
    history.returned(gap(), 1)
    history.poll(next_poll, generation)
    history.poll(receipt(7, 62), 1)
    history.observe(sample(64))
    history.observe(sample(70))
    assert history.snapshot()["status"] == expected
    assert history.snapshot()["second_poll_id"] is None


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (sample(42), "device_behind"),
        (sample(42, 3), "inconsistent_samples"),
        (sample(42, generation=2), "connection_changed"),
        (sample(92), "previous_poll_too_old"),
        (sample(43, jump=2), "ha_time_discontinuity"),
        (sample(38), "too_close"),
        (sample(72), "previous_too_old"),
    ],
)
def test_comparison_cannot_include_old_samples(history, second, expected):
    history.returned(gap(), 1)
    history.poll(receipt(6, 29.99), 1)
    history.observe(sample(30))
    assert history.snapshot()["status"] == "awaiting_second_poll"
    history.poll(receipt(7, 31), 1)
    assert history.snapshot()["status"] == "awaiting_clock_pair"
    history.observe(sample(36))
    assert history.snapshot()["status"] == "first_observation"
    history.observe(second)
    report = history.snapshot()
    assert report["status"] == expected
    assert report["second_poll_id"] == 7
    assert report["first_check_utc"] == (BASE + timedelta(seconds=36)).isoformat()
    history.observe(sample(96))
    history.stop("poll_failed")
    assert history.snapshot() == report
    history.returned(gap(350), 2)
    assert history.snapshot()["first_check_utc"] is None


def test_late_manual_comparison_cannot_fill_a_missing_pair(history):
    history.returned(gap(), 1)
    for n in range(1, 4):
        history.poll(receipt(5 + n, 31 * n), 1)
    history.observe(sample(94))
    history.observe(sample(100))
    assert history.snapshot()["status"] == "clock_pair_missing"
    assert history.snapshot()["first_check_utc"] is None


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
@pytest.mark.parametrize(
    "outcome", ["earlier", "later", "current", "failed", "invalid"]
)
async def test_manual_pair_after_connection_loss(
    hass, monkeypatch, calendar_entry, outcome
):
    entry, calls, _, clock, mode = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    stamp = 0

    class Wall(datetime):
        @classmethod
        def now(cls, tz):
            assert tz == UTC
            return BASE + timedelta(seconds=stamp)

    monkeypatch.setattr(t300, "datetime", Wall)
    monkeypatch.setattr(t300, "_utcnow", lambda: Wall.now(UTC))
    monkeypatch.setattr(t300, "_snapshot_time", lambda: stamp)
    monkeypatch.setattr(
        t300, "time", SimpleNamespace(monotonic_ns=lambda: round(stamp * 1e9))
    )
    monkeypatch.setattr(runtime._read_recovery, "_clock", lambda: stamp)

    def report():
        return runtime.read_diagnostics["reference"]["clock_after_read_gap"]

    async def read():
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )

    await runtime.async_refresh()
    assert report() is None
    stamp = 30
    mode[0] = "partial"
    await runtime.async_refresh()
    assert not runtime.last_update_success
    assert report() is None
    mode[0] = None
    stamp = 5400
    await runtime.async_refresh()
    assert runtime.last_update_success
    assert report()["gap_seconds"] == 5400
    assert report()["status"] == "awaiting_second_poll"
    assert calls == [*REFERENCE_RANGES] * 3

    # A legitimate manual comparison before the second poll only belongs to
    # the usual manual diagnostics, never the gap observation.
    delta = {"earlier": -3, "later": 3, "current": 0}.get(outcome, -3)
    stamp += 24
    clock[:] = words(Wall.now(UTC), delta)
    await read()
    assert report()["first_check_utc"] is None
    stamp += 7
    await runtime.async_refresh()
    assert calls == [*REFERENCE_RANGES] * 3 + [READ, *REFERENCE_RANGES]
    assert report()["status"] == "awaiting_clock_pair"
    calls.clear()
    stamp += 1
    assert (await read())["comparison_pair"]["status"] != "first_observation"
    assert report()["status"] == "first_observation"
    stamp += 5
    if outcome == "failed":
        mode[0] = "partial"
        await runtime.async_refresh()
        assert report()["status"] == "poll_failed"
        assert calls == [READ, *REFERENCE_RANGES]
    elif outcome == "invalid":
        clock[2] = 9
        with pytest.raises(ValueError, match="invalid_clock_weekday"):
            await runtime.async_read_clock()
        assert report()["status"] == "invalid_clock_weekday"
        assert calls == [READ, READ]
    else:
        await read()
        expected = {
            "earlier": "device_behind",
            "later": "device_ahead",
            "current": "already_current",
        }
        assert report()["status"] == expected[outcome]
        assert report()["second_check_utc"] == Wall.now(UTC).isoformat()
        report().clear()
        assert report()["failed_polls"] == 1
        assert calls == [READ, READ]
    assert all(call[0] != 6 for call in calls)
