"""An explicit D06 comparison can explain a DST-size error, never correct it."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.clock_observation import dst_shift_minutes
from tests.test_auto_clock_sync import BERLIN_FALL, BERLIN_SPRING
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_pair import READ, words


@pytest.mark.parametrize(
    ("zone", "due", "expected"),
    [
        ("Europe/Berlin", BERLIN_SPRING, 60),
        ("Europe/Berlin", BERLIN_FALL, -60),
        ("Europe/Berlin", BERLIN_FALL - timedelta(seconds=1), None),
        ("Europe/Berlin", BERLIN_SPRING + timedelta(minutes=1), None),
        ("Europe/Berlin", BERLIN_SPRING + timedelta(days=1), None),
        ("UTC", BERLIN_SPRING + timedelta(hours=2), None),
        ("Australia/Lord_Howe", datetime.fromisoformat("2027-10-02T17:15Z"), 30),
    ],
)
def test_signed_time_change_in_ha_zone(zone, due, expected):
    assert dst_shift_minutes(due.astimezone(ZoneInfo(zone))) == expected


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
@pytest.mark.parametrize(
    ("due", "first", "second", "expected"),
    [
        (BERLIN_SPRING, -60, -60, "matches_expected_shift"),
        (BERLIN_FALL, 60, 60, "matches_expected_shift"),
        (BERLIN_FALL, 62, 62, "matches_expected_shift"),
        (BERLIN_SPRING, -58, -58, "matches_expected_shift"),
        (BERLIN_SPRING, -63, -62, "unexpected_dst_offset"),
        (BERLIN_FALL, 62, 63, "unexpected_dst_offset"),
        (BERLIN_SPRING, 60, 60, "unexpected_dst_offset"),
        (BERLIN_FALL, -60, -60, "unexpected_dst_offset"),
        (BERLIN_FALL, 0, 0, "already_current"),
        (BERLIN_SPRING, -1, -1, "minute_boundary"),
        (BERLIN_SPRING, -3, -3, "unexpected_dst_offset"),
        (BERLIN_SPRING, -60, 0, "inconsistent_samples"),
    ],
)
async def test_manual_reads_compare_both_offsets_without_a_third_request(
    hass, calendar_entry, monkeypatch, due, first, second, expected
):
    entry, calls, _, clock, _ = calendar_entry
    calls.clear()
    stamp = 10
    monkeypatch.setattr(t300, "_snapshot_time", lambda: stamp)
    monkeypatch.setattr(t300, "_utcnow", lambda: due + timedelta(seconds=stamp))

    async def read(offset):
        clock[:] = words(t300._utcnow(), offset)
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )

    opening = (await read(first))["comparison_pair"]
    assert opening["time_change"]["status"] == "first_observation"
    stamp += 6
    comparison = (await read(second))["comparison_pair"]["time_change"]
    assert comparison == {
        "expected_change_minutes": 60 if due == BERLIN_SPRING else -60,
        "status": expected,
    }
    comparison.clear()
    saved = entry.runtime_data.read_diagnostics["reference"]["last_manual_clock_pair"]
    assert saved["time_change"]["status"] == expected
    stamp += 60
    assert "time_change" not in (await read(second))["comparison_pair"]
    assert calls == [READ] * 3
