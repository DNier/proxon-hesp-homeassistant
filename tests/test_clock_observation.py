"""Calendar comparisons use displayed minutes and independent receipt times."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.proxon_hesp.clock_observation import (
    ClockSample,
    check_pair,
    unique_local,
)

BERLIN = ZoneInfo("Europe/Berlin")
NOON = datetime(2026, 12, 31, 12, tzinfo=BERLIN)


def _sample(local, stamp, offset):
    wall = local.replace(tzinfo=None, second=0, microsecond=0)
    return ClockSample(wall + timedelta(minutes=offset), local, stamp)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("2026-12-31", "2027-01-01"),
        ("2028-02-28", "2028-02-29"),
        ("2028-02-29", "2028-03-01"),
        ("2100-02-28", "2100-03-01"),
    ],
)
def test_device_midnight_keeps_signed_difference(before, after):
    local = datetime.fromisoformat(after).replace(
        hour=0, minute=2, second=58, tzinfo=BERLIN
    )
    first = ClockSample(datetime.fromisoformat(before + "T23:59"), local, 0)
    second = ClockSample(datetime.fromisoformat(after), local + timedelta(seconds=4), 4)
    assert first.difference == second.difference == -3
    assert check_pair(first, second) == "device_behind"


@pytest.mark.parametrize(
    ("a", "b", "result"),
    [
        (-2, -2, "device_behind"),
        (2, 2, "device_ahead"),
        (-1, -1, "minute_boundary"),
        (1, 1, "minute_boundary"),
        (1, 2, "minute_boundary"),
        (-2, -1, "minute_boundary"),
        (-1, 0, "already_current"),
    ],
)
def test_either_minute_can_make_a_correction_uncertain(a, b, result):
    assert (
        check_pair(_sample(NOON, 0, a), _sample(NOON + timedelta(seconds=4), 4, b))
        == result
    )


@pytest.mark.parametrize("date", ["2026-03-29", "2026-10-25"])
@pytest.mark.parametrize("fold", [0, 1])
def test_skipped_and_repeated_hours_never_authorize_a_pair(date, fold):
    minute = datetime.fromisoformat(date + "T02:30").replace(fold=fold)
    assert not unique_local(minute, BERLIN)
    before = minute.replace(hour=1, minute=59, tzinfo=BERLIN)
    after = minute.replace(hour=3, minute=0, tzinfo=BERLIN)
    assert unique_local(before, BERLIN) and unique_local(after, BERLIN)
    valid = _sample(before, 0, -3)
    bad_device = ClockSample(minute, before, 4)
    bad_host = ClockSample(valid.device, minute.replace(tzinfo=BERLIN), 4)
    for bad in (bad_device, bad_host):
        assert check_pair(valid, bad) == "ambiguous_local_time"
        assert check_pair(bad, valid) == "ambiguous_local_time"


def test_even_two_unique_host_minutes_cannot_span_an_offset_change():
    before = datetime(2026, 3, 29, 1, 59, 58, tzinfo=BERLIN)
    after = datetime(2026, 3, 29, 3, 0, 2, tzinfo=BERLIN)
    first = _sample(before, 0, -3)
    second = _sample(after, 4, -63)
    assert first.reason is second.reason is None
    assert not second.follows(first)
    assert check_pair(first, second) == "inconsistent_samples"


@pytest.mark.parametrize(
    ("elapsed", "host_seconds", "device_minutes", "follows"),
    [
        (0, 0, 0, False),
        (-1, -1, 0, False),
        (4, 5, 0, True),
        (4, 5.001, 0, False),
        (4, -1, 0, False),
        (4, 4, -1, False),
        (4, 4, 1, True),
        (4, 4, 2, False),
        (59.99, 59.99, 0, True),
        (60, 60, 0, False),
    ],
)
def test_host_jumps_and_impossible_device_progress(
    elapsed, host_seconds, device_minutes, follows
):
    first = _sample(NOON, 0, -3)
    second = ClockSample(
        first.device + timedelta(minutes=device_minutes),
        NOON + timedelta(seconds=host_seconds),
        elapsed,
    )
    assert second.follows(first) is follows
    if not follows:
        assert check_pair(first, second) == "inconsistent_samples"
