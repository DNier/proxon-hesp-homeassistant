"""Pure checks on independent minute coverage, time zones and trends."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.proxon_hesp.outdoor_check import OutdoorCheck

START = datetime(2026, 8, 1, tzinfo=UTC)


def collect(model, hours, *, day=0, night=0, minutes=30, skip=()):
    for hour in range(hours):
        local = START + timedelta(hours=hour)
        difference = day if 11 <= local.hour < 17 else night
        for minute in range(minutes):
            if hour not in skip:
                stamp = local + timedelta(minutes=minute)
                model.observe(stamp, difference)
                model.observe(stamp + timedelta(seconds=1), 100)
    model.observe(START + timedelta(hours=hours), None)


@pytest.mark.parametrize(
    ("day", "night", "reason"),
    [
        (0.0, 0.0, "normal"),
        (7.99, 2.0, "normal"),
        (8.0, 2.0, "possible_sun"),
        (4.0, -2.0, "possible_sun"),
        (10.0, 4.0, "deviation"),
        (0.0, -4.0, "deviation"),
    ],
)
def test_hourly_medians_and_boundaries(day, night, reason):
    model = OutdoorCheck()
    collect(model, 36, day=day, night=night)
    assert model.reason == reason
    assert model.statistics == {
        "valid_hours": 36,
        "daytime_difference_k": day,
        "nighttime_difference_k": night,
        "difference_k": night,
    }


def test_sparse_minutes_or_missing_comparison_periods_cannot_qualify():
    model = OutdoorCheck()
    collect(model, 48, minutes=29, night=7)
    assert model.statistics == {"valid_hours": 0}
    assert model.reason == "collecting"
    for start in (0, 11):
        model = OutdoorCheck()
        absent = [hour for hour in range(48) if start <= hour % 24 < start + 6]
        collect(model, 48, skip=absent, night=7)
        assert model.statistics["valid_hours"] == 36
        assert model.reason == "collecting"


def test_incomplete_hours_and_gaps_are_never_carried_forward():
    model = OutdoorCheck()
    collect(model, 35, day=9)
    assert model.reason == "collecting"
    for minute in range(60):
        model.observe(START + timedelta(hours=35, minutes=minute), 9)
    assert model.reason == "collecting"
    model.observe(START + timedelta(hours=36), 9)
    assert model.reason == "possible_sun"
    saved = model.snapshot()
    restored = OutdoorCheck()
    restored.restore(saved, START + timedelta(hours=72))
    assert restored.statistics == model.statistics
    assert restored.reason == "possible_sun"
    restored.observe(START + timedelta(hours=73), None)
    assert restored.reason == "collecting"
    assert restored.statistics["valid_hours"] == 35
    restored.observe(START + timedelta(hours=108), None)
    assert restored.snapshot() == []


@pytest.mark.parametrize(
    "bad_rows",
    [None, "bad", [[]], [[0, False]], [[0, float("nan")]], [[0, 1000]], [[0, "4"]]],
)
def test_invalid_restore_is_discarded(bad_rows):
    model = OutdoorCheck()
    model.restore(bad_rows, datetime(1970, 1, 1, 5, tzinfo=UTC))
    assert model.snapshot() == []


def test_future_or_duplicated_summary_does_not_restore():
    model = OutdoorCheck()
    collect(model, 36, day=9)
    other = OutdoorCheck()
    rows = model.snapshot()
    other.restore(rows, START + timedelta(hours=34))
    assert other.snapshot() == []
    other.restore(rows + [rows[-1]], START + timedelta(hours=37))
    assert other.snapshot() == []


@pytest.mark.parametrize(
    ("start", "zone"),
    [
        (datetime(2026, 10, 24, tzinfo=UTC), "Europe/Berlin"),
        (datetime(2026, 3, 28, tzinfo=UTC), "Europe/Berlin"),
        (START, "Asia/Kathmandu"),
    ],
)
def test_local_day_and_night_across_dst_and_fractional_offsets(start, zone):
    model = OutdoorCheck()
    tz = ZoneInfo(zone)
    begin = start.astimezone(tz).replace(minute=0).astimezone(UTC)
    for minute in range(74 * 60 + 1):
        instant = (begin + timedelta(minutes=minute)).astimezone(tz)
        model.observe(instant, 10 if 11 <= instant.hour < 17 else 1)
    assert model.statistics["valid_hours"] == 72
    assert model.statistics["daytime_difference_k"] == 10
    assert model.statistics["nighttime_difference_k"] == 1
    assert model.reason == "possible_sun"
