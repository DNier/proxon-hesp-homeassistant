"""Several D06 responses must fit one running clock, even across stale pairs."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_auto_clock_sync import BERLIN_FALL, BERLIN_SPRING
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_pair import BASE, READ, words
from tests.test_t300_clock_return import gap, receipt


@pytest.fixture
def strategy():
    return c.T300_READ_ESPHOME_REFERENCE


@pytest.fixture
def observe(calendar_entry, monkeypatch):
    entry, calls, _, clock, _ = calendar_entry
    calls.clear()

    async def read(stamp, advance=0, *, duration=0, host=BASE, device=BASE):
        runtime = entry.runtime_data
        start = host + timedelta(seconds=stamp)
        end = start + timedelta(seconds=duration)
        clock[:] = words(device, advance - 5)
        ticks = iter((stamp, stamp + duration))
        wall = iter((start, start, end))
        with monkeypatch.context() as patch:
            patch.setattr(t300, "_snapshot_time", lambda: next(ticks))
            patch.setattr(t300, "_utcnow", lambda: next(wall))
            response = await runtime.async_read_clock()
        assert calls == [READ]
        calls.clear()
        report = runtime.read_diagnostics["reference"]["last_manual_clock_pair"]
        assert report == response["comparison_pair"]
        return response["comparison_pair"]["status"]

    return read


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
async def test_stalled_clock_needs_progress_then_two_fresh_observations(observe):
    assert await observe(0) == "first_observation"
    assert await observe(20) == "device_behind"
    assert await observe(40) == "device_behind"
    assert await observe(60) == "stalled_calendar"
    assert await observe(66) == "stalled_calendar"
    assert await observe(72, 1) == "first_observation"
    assert await observe(78, 1) == "device_behind"


async def test_earliest_stall_uses_first_reply_and_last_dispatch(observe):
    await observe(0, duration=0.5)
    assert await observe(54) == "previous_too_old"
    assert await observe(60, duration=0.25) == "device_behind"
    assert await observe(64) == "stalled_calendar"


@pytest.mark.parametrize(
    ("duration", "status"), [(0, "inconsistent_samples"), (0.25, "device_behind")]
)
async def test_two_rollovers_use_last_old_dispatch_and_newest_reply(
    observe, duration, status
):
    await observe(0)
    await observe(6, duration=0.5)
    await observe(12, 1)
    await observe(37, 1)
    await observe(58, 1)
    assert await observe(66, 2, duration=duration) == status


@pytest.mark.parametrize("cause", ["reconnect", "clock_jump", "reload"])
async def test_new_context_does_not_inherit_stalled_calendar(
    hass, observe, calendar_entry, cause
):
    entry, calls, *_ = calendar_entry
    runtime = entry.runtime_data
    await observe(0)
    await observe(40)
    host = BASE
    if cause == "reconnect":
        runtime.unit.generation += 1
        expected = "connection_changed"
    elif cause == "clock_jump":
        host += timedelta(seconds=2)
        expected = "inconsistent_samples"
    else:
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert entry.runtime_data is not runtime
        assert calls == [(4, 81, 1), *REFERENCE_RANGES]
        calls.clear()
        expected = "first_observation"
    assert await observe(60, host=host) == expected
    assert await observe(66, host=host) == "device_behind"


@pytest.mark.parametrize("instant", [BERLIN_SPRING, BERLIN_FALL])
async def test_stalled_clock_cannot_confirm_dst_shift(calendar_entry, observe, instant):
    runtime = calendar_entry[0].runtime_data
    device = instant + timedelta(minutes=-55 if instant == BERLIN_SPRING else 65)
    for stamp in (-54, -29, -5, 6):
        status = await observe(stamp, host=instant, device=device)
    assert status == "stalled_calendar"
    report = runtime.read_diagnostics["reference"]["last_manual_clock_pair"]
    assert report["time_change"]["status"] == "stalled_calendar"


async def test_midnight_and_new_year_are_normal_progress(observe):
    base = datetime(2026, 12, 31, 23, 4, 10, tzinfo=UTC)
    assert await observe(0, host=base, device=base) == "first_observation"
    assert await observe(20, 1, host=base, device=base) == "device_behind"
    await observe(40, 1, host=base, device=base)
    assert await observe(61, 2, host=base, device=base) == "device_behind"


@pytest.mark.parametrize("later", [False, True])
async def test_stalled_calendar_cannot_validate_return(observe, calendar_entry, later):
    runtime = calendar_entry[0].runtime_data
    history = runtime._clock_return
    generation = runtime.unit.generation
    history.returned(gap(), generation)
    await observe(6)
    history.poll(receipt(6, 32), generation)
    if later:
        await observe(56)
        assert history.snapshot()["status"] == "first_observation"
    assert await observe(66) == "stalled_calendar"
    assert history.snapshot()["status"] == "stalled_calendar"
    await observe(72, 1)
    assert history.snapshot()["status"] == "stalled_calendar"


@pytest.mark.parametrize("fast", [False, True])
@pytest.mark.parametrize("elapsed", [119, 120, 121])
@pytest.mark.parametrize("duration", [0, 0.25])
async def test_all_d06_intervals_must_fit_one_clock(observe, fast, elapsed, duration):
    """Only the outside endpoints favorable to the clock can excuse a boundary."""
    await observe(0, duration=0 if fast else duration)
    if fast:
        records = [(20, 1), (45, 1), (65, 2), (84, 2), (104, 2)]
    else:
        records = [(20, 0), (40, 0), (61, 1), (81, 1), (101, 1)]
    for stamp, minute in records:
        assert await observe(stamp, minute) == "device_behind"
    status = await observe(elapsed, 3 if fast else 1, duration=duration if fast else 0)
    if fast and elapsed + duration <= 120:
        assert status == "inconsistent_samples"
    elif not fast and elapsed - duration >= 120:
        assert status == "stalled_calendar"
    else:
        assert status == "device_behind"


@pytest.mark.parametrize("elapsed", [119, 120, 121])
@pytest.mark.parametrize("duration", [0, 0.25])
async def test_skipped_minute_cannot_hide_fast_progress(observe, elapsed, duration):
    await observe(0)
    await observe(20, 1)
    # Two changes since the second reading are possible in isolation.
    result = await observe(elapsed, 3, duration=duration)
    if elapsed + duration <= 120:
        assert result == "inconsistent_samples"
        assert await observe(elapsed + 5, 3) == "inconsistent_samples"
        assert await observe(elapsed + 20, 4) == "first_observation"
        assert await observe(elapsed + 25, 4) == "device_behind"
    else:
        assert result == "previous_too_old"
        assert await observe(elapsed + 5, 3) == "device_behind"


@pytest.mark.parametrize("elapsed", [179, 180, 181])
@pytest.mark.parametrize("duration", [0, 0.25])
async def test_skipped_minute_cannot_hide_slow_progress(observe, elapsed, duration):
    await observe(0, duration=duration)
    await observe(55)
    result = await observe(elapsed, 2)
    if elapsed - duration >= 180:
        assert result == "stalled_calendar"
    else:
        assert result == "previous_too_old"
    assert await observe(elapsed + 5, 2) == "stalled_calendar"


@pytest.mark.parametrize("instant", [BERLIN_SPRING, BERLIN_FALL])
async def test_three_fast_changes_cannot_confirm_dst_shift(
    calendar_entry, observe, instant
):
    host = instant - timedelta(seconds=110)
    device = host + timedelta(minutes=-55 if instant == BERLIN_SPRING else 65)
    for stamp, minute in [
        (0, 0),
        (20, 1),
        (45, 1),
        (65, 2),
        (84, 2),
        (104, 2),
        (116, 3),
    ]:
        await observe(stamp, minute, host=host, device=device)
    runtime = calendar_entry[0].runtime_data
    report = runtime.read_diagnostics["reference"]["last_manual_clock_pair"]
    assert report["time_change"]["status"] == "inconsistent_samples"


async def test_slow_progress_across_minutes_cannot_qualify_return(
    observe, calendar_entry
):
    runtime = calendar_entry[0].runtime_data
    history = runtime._clock_return
    generation = runtime.unit.generation
    for stamp, minute in [(0, 0), (20, 0), (40, 0), (61, 1)]:
        await observe(stamp, minute)
    first = gap()
    first.update(before=receipt(1, -232), after=receipt(5, 68))
    history.returned(first, generation)
    await observe(81, 1)
    history.poll(receipt(6, 100), generation)
    assert await observe(101, 1) == "device_behind"
    assert history.snapshot()["status"] == "first_observation"
    assert await observe(120, 1) == "stalled_calendar"
    assert history.snapshot()["status"] == "stalled_calendar"
    assert await observe(126, 1) == "stalled_calendar"
    assert await observe(132, 2) == "first_observation"
    assert await observe(138, 2) == "device_behind"
