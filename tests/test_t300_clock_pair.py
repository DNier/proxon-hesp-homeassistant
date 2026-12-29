"""Two observations of D06 must never produce a second request or a correction."""

import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_clock import decode_clock
from custom_components.proxon_hesp.t300_clock_pair import ClockReading, SnapshotInterval
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300_clock_action import calendar_entry as calendar_entry

BERLIN = ZoneInfo("Europe/Berlin")
BASE = datetime(2026, 1, 2, 6, 30, 10, tzinfo=UTC)
READ = (3, 200, 7)


def words(instant, delta):
    local = instant.astimezone(BERLIN) + timedelta(minutes=delta)
    return [
        local.hour,
        local.minute,
        local.isoweekday(),
        local.day,
        local.month,
        local.year - 2000,
        1,
    ]


def sample(stamp=0, delta=-3, *, duration=0, start=BASE, jump=0, generation=1):
    utc = start + timedelta(seconds=stamp + jump)
    end = utc + timedelta(seconds=duration)
    return ClockReading(
        decode_clock(words(end, delta), timezone=BERLIN, observed_at=end),
        SnapshotInterval(utc, end, stamp, stamp + duration, generation),
    )


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (None, sample(), "first_observation"),
        (sample(), sample(4), "device_behind"),
        (sample(delta=3), sample(6, 3), "device_ahead"),
        (sample(delta=0), sample(6, 0), "already_current"),
        (sample(delta=-1), sample(6, -1), "minute_boundary"),
        (sample(delta=1), sample(6, 1), "minute_boundary"),
        (sample(), sample(6, 3), "inconsistent_samples"),
        (sample(), sample(6, -4), "inconsistent_samples"),
        (sample(), sample(6, jump=2), "inconsistent_samples"),
        (sample(), sample(5, generation=2), "connection_changed"),
        (sample(duration=0.1), sample(4), "too_close"),
        (sample(duration=0.1), sample(0.2, jump=-0.15), "inconsistent_samples"),
        (sample(), sample(29, duration=1), "previous_too_old"),
        (sample(), sample(10, duration=2), "slow_clock_read"),
        (sample(), sample(8, duration=-1), "ha_time_discontinuity"),
    ],
)
def test_direction_depends_on_both_complete_intervals(first, second, expected):
    assert second.compare(first) == expected


def test_snapshot_with_backwards_utc_is_not_a_valid_first_observation():
    interval = SnapshotInterval(BASE, BASE - timedelta(microseconds=1), 0, 0.1, 1)
    assert interval.reason == "ha_time_discontinuity"


@pytest.mark.parametrize(
    ("start", "ahead"),
    [
        (datetime(2028, 2, 28, 22, 59, 50, tzinfo=UTC), -3),
        (datetime(2028, 2, 29, 22, 59, 50, tzinfo=UTC), 3),
        (datetime(2026, 12, 31, 22, 59, 50, tzinfo=UTC), -3),
        (datetime(2026, 3, 29, 2, 15, 12, tzinfo=UTC), -60),
        (datetime(2026, 10, 25, 3, 15, 12, tzinfo=UTC), 60),
    ],
)
def test_comparison_includes_date_and_offset_after_clock_change(start, ahead):
    first = sample(delta=ahead, start=start)
    second = sample(15, ahead, start=start)
    assert second.compare(first) == ("device_ahead" if ahead > 0 else "device_behind")


@pytest.mark.parametrize(
    ("start", "delta"),
    [
        (datetime(2026, 3, 29, 0, 59, 12, tzinfo=UTC), 61),
        (datetime(2026, 3, 29, 1, 0, 12, tzinfo=UTC), -61),
    ],
)
def test_spring_gap_does_not_confirm_apparent_hour_drift(start, delta):
    first = sample(delta=delta, start=start)
    second = sample(6, delta, start=start)
    assert second.compare(first) == "offset_transition"


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
async def test_two_independent_actions_share_no_poll_or_write(
    hass, monkeypatch, calendar_entry
):
    entry, calls, _, clock, mode = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    stamp = 0
    monkeypatch.setattr(t300, "_utcnow", lambda: BASE + timedelta(seconds=stamp))
    monkeypatch.setattr(t300, "_snapshot_time", lambda: stamp)
    clock[:] = words(BASE, -3)

    async def read():
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )

    first = await read()
    assert first["comparison_pair"]["status"] == "first_observation"
    assert first["device_minus_ha_minutes"] == -3
    assert calls == [READ]
    await runtime.async_refresh()
    assert calls == [READ, *REFERENCE_RANGES]
    calls.clear()
    stamp = 6
    second = await read()
    assert second["comparison_pair"] == {
        "previous_at_utc": BASE.isoformat(),
        "current_at_utc": (BASE + timedelta(seconds=6)).isoformat(),
        "status": "device_behind",
    }
    second["comparison_pair"]["status"] = "changed"
    diag = runtime.read_diagnostics["reference"]["last_manual_clock_pair"]
    assert diag["status"] == "device_behind"
    diag.clear()
    assert (
        runtime.read_diagnostics["reference"]["last_manual_clock_pair"]["status"]
        == "device_behind"
    )
    last = dict(runtime.last_clock_comparison)
    stamp = 12
    clock[2] = 1
    with pytest.raises(HomeAssistantError):
        await read()
    assert runtime.last_clock_comparison == last
    assert runtime.read_diagnostics["reference"]["last_manual_clock_pair"] is None
    clock[:] = words(BASE, -3)
    stamp = 18
    assert (await read())["comparison_pair"]["status"] == "first_observation"
    stamp = 24
    runtime.unit.generation += 1
    assert (await read())["comparison_pair"]["status"] == "connection_changed"
    assert calls == [READ] * 4
    assert runtime.control_state["clock_words"] is None


@pytest.fixture
def strategy():
    return c.T300_READ_ESPHOME_REFERENCE


@pytest.mark.parametrize(
    ("duration", "elapsed", "status"),
    [
        (2, 2, "slow_clock_read"),
        (3, 0.01, "ha_time_discontinuity"),
        (0, 1.1, "ha_time_discontinuity"),
    ],
)
async def test_late_or_discontinuous_reply_preserves_historical_check(
    hass, monkeypatch, calendar_entry, duration, elapsed, status
):
    entry, calls, _, clock, _ = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    await runtime.async_read_clock()
    last = dict(runtime.last_clock_comparison)
    clock[:] = words(BASE, -3)
    instants = iter([BASE, BASE, BASE + timedelta(seconds=duration)])
    stamps = iter([10, 10 + elapsed])
    monkeypatch.setattr(t300, "_utcnow", lambda: next(instants))
    monkeypatch.setattr(t300, "_snapshot_time", lambda: next(stamps))
    report = await runtime.async_read_clock()
    assert report["display_comparison"] == {"status": status, "differences": None}
    assert report["comparison_pair"] is None
    for field in ("minutes", "seconds_min", "seconds_max_exclusive"):
        assert report["device_minus_ha_" + field] is None
    assert runtime.last_clock_status == status
    assert runtime.last_clock_comparison == last
    assert (
        runtime.read_diagnostics["reference"]["last_manual_clock_reply"]["words"]
        == clock
    )
    assert calls == [READ, READ]


async def test_cancelled_check_cannot_bridge_two_successes(calendar_entry, monkeypatch):
    entry, calls, _, _, _ = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    await runtime.async_read_clock()
    last = dict(runtime.last_clock_comparison)
    async with runtime.operation_lock:
        task = asyncio.create_task(runtime.async_read_clock())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert runtime.last_clock_status == "cancelled"
    assert runtime.last_clock_comparison == last
    assert (await runtime.async_read_clock())["comparison_pair"][
        "status"
    ] == "first_observation"
    assert calls == [READ, READ]


@pytest.mark.parametrize("event", ["before_dispatch", "during_read", "timezone"])
async def test_manual_snapshot_requires_one_owner_and_zone(
    hass, calendar_entry, monkeypatch, event
):
    entry, calls, _, _, _ = calendar_entry
    runtime = entry.runtime_data
    unit = runtime.unit
    read = unit.read_clock_words
    calls.clear()
    await runtime.async_read_clock()
    last = dict(runtime.last_clock_comparison)

    async def interrupted(check):
        if event == "before_dispatch":
            unit.generation += 1
        words = await read(check)
        if event == "during_read":
            unit.generation += 1
        if event == "timezone":
            await hass.config.async_set_time_zone("Europe/London")
        return words

    with monkeypatch.context() as patch:
        patch.setattr(unit, "read_clock_words", interrupted)
        if event == "timezone":
            result = await runtime.async_read_clock()
            assert result["comparison_pair"] is None
            assert runtime.last_clock_status == "ha_timezone_changed"
        else:
            with pytest.raises(
                t300.UpdateFailed, match="reference_snapshot_unavailable"
            ):
                await runtime.async_read_clock()
    assert runtime.last_clock_comparison == last
    assert runtime.read_diagnostics["reference"]["last_manual_clock_pair"] is None
    assert calls == [READ] * (1 if event == "before_dispatch" else 2)
    assert (await runtime.async_read_clock())["comparison_pair"][
        "status"
    ] == "first_observation"
