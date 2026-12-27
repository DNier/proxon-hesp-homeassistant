"""Synthetic T300 clock words; no gateway, transport, or device recording."""

from dataclasses import FrozenInstanceError, asdict
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from custom_components.proxon_hesp.t300_clock import decode_clock, describe_clock

BERLIN = ZoneInfo("Europe/Berlin")
OBSERVED = datetime(2026, 12, 5, 14, 35, 42, 123456, tzinfo=UTC)
WORDS = [15, 35, 6, 5, 12, 26, 1]


def decode(words=WORDS, *, observed_at=OBSERVED, zone=BERLIN):
    """Supply the explicitly chosen timezone and independent host timestamp."""
    return decode_clock(words, timezone=zone, observed_at=observed_at)


def test_calendar_field_order_and_minute_resolution():
    result = decode()
    assert result.device_minute == datetime(2026, 12, 5, 15, 35, tzinfo=BERLIN)
    assert result.device_minute.second == result.device_minute.microsecond == 0
    assert result.resolution_seconds == 60
    assert result.display_format == "24h"
    assert result.dst_automatic is None
    assert result.observed_at_utc == OBSERVED
    assert result.observed_at_local.hour == 15
    assert result.observed_at_local.second == 42
    assert result.observed_at_local.microsecond == 123456
    assert asdict(result)["dst_automatic"] is None


def test_raw_words_are_an_immutable_copy():
    words = WORDS.copy()
    result = decode(words)
    words[0] = 4
    assert result.raw_words == tuple(WORDS)
    with pytest.raises(FrozenInstanceError):
        result.display_format = "12h"


def test_display_difference_across_midnight_uses_host_date():
    end = datetime(2026, 12, 5, 23, 3, 34, tzinfo=UTC)
    observed = describe_clock(
        [23, 59, 6, 5, 12, 26, 1], BERLIN, end - timedelta(milliseconds=30), end
    )
    assert observed["device_minus_ha_minutes"] == -4
    assert observed["display_comparison"] == {
        "status": "device_behind",
        "differences": {
            "hour": {"device": 23, "ha": 0},
            "minute": {"device": 59, "ha": 3},
            "iso_weekday": {"device": 6, "ha": 7},
            "day": {"device": 5, "ha": 6},
        },
    }


def test_display_comparison_reports_only_differing_fields():
    result = describe_clock([15, 36, *WORDS[2:]], BERLIN, OBSERVED, OBSERVED)
    assert result["device_minus_ha_minutes"] == 1
    assert result["display_comparison"] == {
        "status": "device_ahead",
        "differences": {"minute": {"device": 36, "ha": 35}},
    }


def test_host_minute_changes_during_read():
    end = OBSERVED.replace(minute=36, second=0, microsecond=0)
    response = describe_clock(WORDS, BERLIN, end - timedelta(milliseconds=40), end)
    assert response["device_minus_ha_minutes"] is None
    assert response["display_comparison"] == {
        "status": "ha_minute_changed",
        "differences": None,
    }
    assert response["device_minus_ha_seconds_max_exclusive"] == 1


def test_repeated_local_hour_orders_observations_by_instant():
    start = datetime(2026, 10, 25, 2, 59, 59, tzinfo=BERLIN, fold=0)
    end = datetime(2026, 10, 25, 2, 0, 0, tzinfo=BERLIN, fold=1)
    words = [1, 59, 7, 25, 10, 26, 1]
    response = describe_clock(words, BERLIN, start, end)
    assert response["display_comparison"]["status"] == "ha_minute_changed"
    assert response["device_minus_ha_minutes"] is None
    with pytest.raises(ValueError, match="invalid_clock_interval"):
        describe_clock(words, BERLIN, end, start)


@pytest.mark.parametrize("fold", [0, 1])
def test_repeated_host_minute_has_no_signed_difference(fold):
    instant = datetime(2026, 10, 25, 2, 30, 20, tzinfo=BERLIN, fold=fold)
    result = describe_clock([3, 30, 7, 25, 10, 26, 1], BERLIN, instant, instant)
    assert result["display_comparison"] == {
        "status": "ambiguous_host_minute",
        "differences": None,
    }
    assert result["device_minus_ha_minutes"] is None


def test_signed_minutes_compare_display_fields_not_elapsed_utc_seconds():
    current = describe_clock(WORDS, BERLIN, OBSERVED, OBSERVED)
    assert current["device_minus_ha_minutes"] == 0
    instant = datetime(2026, 3, 29, 1, 59, tzinfo=BERLIN)
    result = describe_clock([3, 0, 7, 29, 3, 26, 1], BERLIN, instant, instant)
    assert result["device_minus_ha_seconds_min"] == 60
    assert result["device_minus_ha_minutes"] == 61


def test_host_time_is_converted_without_using_it_to_guess_device_date():
    host = datetime(2030, 6, 1, 21, 12, tzinfo=timezone(timedelta(hours=-4)))
    result = decode(observed_at=host)
    assert result.device_minute.year == 2026
    assert result.observed_at_utc == datetime(2030, 6, 2, 1, 12, tzinfo=UTC)
    assert result.observed_at_local.hour == 3


@pytest.mark.parametrize("words", [None, (), tuple(WORDS), [], WORDS[:6], WORDS + [0]])
def test_exactly_seven_words_in_a_list_are_required(words):
    with pytest.raises(ValueError, match="invalid_clock_words"):
        decode(words)


@pytest.mark.parametrize("word", [True, False, None, 1.0, "1", -1, 65536])
@pytest.mark.parametrize("index", range(7))
def test_every_word_requires_an_actual_uint16(index, word):
    words = WORDS.copy()
    words[index] = word
    with pytest.raises(ValueError, match="invalid_clock_words"):
        decode(words)


@pytest.mark.parametrize(
    ("index", "word"), [(0, 24), (1, 60), (3, 0), (3, 32), (4, 0), (4, 13), (5, 8000)]
)
def test_calendar_ranges(index, word):
    words = WORDS.copy()
    words[index] = word
    with pytest.raises(ValueError, match="invalid_clock_calendar"):
        decode(words)


@pytest.mark.parametrize("weekday", [0, 1, 5, 7, 8, 65535])
def test_weekday_is_iso_and_must_match_the_calendar(weekday):
    words = WORDS.copy()
    words[2] = weekday
    with pytest.raises(ValueError, match="invalid_clock_weekday"):
        decode(words)


def test_leap_day_and_year_offset_are_calendar_values():
    assert decode([12, 0, 2, 29, 2, 0, 1]).device_minute.year == 2000
    assert decode([12, 0, 1, 1, 3, 100, 1]).device_minute.year == 2100
    with pytest.raises(ValueError, match="invalid_clock_calendar"):
        decode([12, 0, 1, 29, 2, 100, 1])


@pytest.mark.parametrize("hour", [0, 1, 12, 13, 23])
def test_12h_format_never_guesses_an_am_pm_encoding(hour):
    with pytest.raises(ValueError, match="ambiguous_12h_clock"):
        decode([hour, 35, 6, 5, 12, 26, 0])


@pytest.mark.parametrize("display_format", [2, 65535])
def test_format_is_not_a_dst_flag(display_format):
    with pytest.raises(ValueError, match="invalid_clock_format"):
        decode([15, 35, 6, 5, 12, 26, display_format])


def test_dst_spring_gap_is_rejected():
    with pytest.raises(ValueError, match="nonexistent_local_minute"):
        decode([2, 30, 7, 29, 3, 26, 1])


@pytest.mark.parametrize(
    "host",
    [
        datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
        datetime(2026, 10, 25, 1, 30, tzinfo=UTC),
    ],
)
def test_dst_autumn_fold_is_rejected_even_with_a_nearby_host_time(host):
    with pytest.raises(ValueError, match="ambiguous_local_minute"):
        decode([2, 30, 7, 25, 10, 26, 1], observed_at=host)


@pytest.mark.parametrize(
    ("words", "offset"),
    [
        ([1, 59, 7, 29, 3, 26, 1], 1),
        ([3, 0, 7, 29, 3, 26, 1], 2),
        ([1, 59, 7, 25, 10, 26, 1], 2),
        ([3, 0, 7, 25, 10, 26, 1], 1),
    ],
)
def test_minutes_outside_dst_gap_and_fold_keep_their_actual_offset(words, offset):
    assert decode(words).device_minute.utcoffset() == timedelta(hours=offset)


@pytest.mark.parametrize("host", [None, "2026-12-05", datetime(2026, 12, 5)])
def test_host_observation_requires_an_aware_datetime(host):
    with pytest.raises(ValueError, match="naive_clock_observation"):
        decode(observed_at=host)


def test_explicit_zoneinfo_is_required():
    with pytest.raises(ValueError, match="invalid_clock_timezone"):
        decode(zone=UTC)
