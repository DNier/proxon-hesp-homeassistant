"""One explicitly sampled D06 calendar can be compared with the last HA minute."""

from datetime import timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from tests.test_auto_clock_sync import BERLIN_SPRING
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_action import restore_pending_clock
from tests.test_t300_clock_pair import BASE, READ, words


@pytest.fixture
def strategy():
    return c.T300_READ_ESPHOME_REFERENCE


@pytest.fixture
def read(hass, monkeypatch, calendar_entry):
    entry, calls, _, clock, _ = calendar_entry
    calls.clear()

    async def observe(stamp, offset, *, start=BASE, jump=0, display=1, **options):
        now = start + timedelta(seconds=stamp + jump)
        monkeypatch.setattr(t300, "_snapshot_time", lambda: stamp)
        monkeypatch.setattr(t300, "_utcnow", lambda: now)
        clock[:] = words(now, offset)
        clock[6] = display
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id, **options},
            blocking=True,
            return_response=True,
        )

    return observe


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
@pytest.mark.parametrize("offset", [-2, 3])
async def test_frozen_minute_and_exact_follow_up_are_only_observations(
    hass, calendar_entry, read, offset
):
    entry, calls, *_ = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    runtime = entry.runtime_data
    # Deliberately match the pending journal's requested 16:15 local time.
    start = BASE.replace(hour=15, minute=15)
    assert words(start, 0) == calendar_entry[3]
    assert "ha_minute_comparison" not in await read(0, offset, start=start)
    pair = await read(6, offset, start=start, preview_datetime="2028-02-29 16:15:59")
    assert pair["target_preview"]["local"] == "2028-02-29T16:15+01:00"
    target = pair["ha_minute_comparison"]["target"]
    assert target == {
        "local": "2026-01-02T16:15+01:00",
        "first_at_utc": start.isoformat(),
        "second_at_utc": (start + timedelta(seconds=6)).isoformat(),
        "differences": [201],
    }
    target.clear()
    check = await read(12, 0, start=start)
    # A clock jump is not normal clock progress. Equality of the raw words
    # is still observable, independently of the direction check.
    assert check["comparison_pair"]["status"] == "inconsistent_samples"
    result = check["ha_minute_comparison"]["follow_up"]
    assert result["status"] == "observed_match"
    assert result["local"] == "2026-01-02T16:15+01:00"
    assert result["checked_at_utc"] == (start + timedelta(seconds=12)).isoformat()
    assert result["differences"] == []
    result.clear()
    saved = runtime.read_diagnostics["reference"]["last_ha_minute_comparison"]
    assert saved["follow_up"]["status"] == "observed_match"
    assert "ha_minute_comparison" not in await read(18, 0, start=start)
    assert calls == [READ] * 4
    assert runtime.reference_guard.pending == pending
    assert runtime.control_state["clock_words"] is None
    assert runtime.read_diagnostics["last_clock_check"] is None


async def test_midnight_in_ha_zone_compares_the_entire_calendar(read):
    start = BASE.replace(month=12, day=31, hour=23, minute=0)
    await read(0, -3, start=start)
    pair = await read(6, -3, start=start)
    target = pair["ha_minute_comparison"]["target"]
    assert target["local"] == "2027-01-01T00:00+01:00"
    assert target["differences"] == [200, 201, 202, 203, 204, 205]
    result = await read(12, 0, start=start)
    assert result["ha_minute_comparison"]["follow_up"]["status"] == "observed_match"


async def test_wrong_date_consumes_the_comparison(calendar_entry, read):
    await read(0, -3)
    await read(6, -3)
    result = await read(12, 1440)
    check = result["ha_minute_comparison"]["follow_up"]
    assert check["status"] == "observed_difference"
    assert check["differences"] == [202, 203]
    assert "ha_minute_comparison" not in await read(18, 0)
    assert calendar_entry[1] == [READ] * 4


async def test_new_comparison_replaces_old_pair_without_reusing_its_result(read):
    await read(0, -3)
    await read(6, -3)
    report = (await read(12, -3))["ha_minute_comparison"]
    assert report["follow_up"]["status"] == "observed_difference"
    assert report["follow_up"]["first_at_utc"] == BASE.isoformat()
    target = report["target"]
    assert target["first_at_utc"] == (BASE + timedelta(seconds=6)).isoformat()
    result = (await read(18, 0))["ha_minute_comparison"]["follow_up"]
    assert result["status"] == "observed_match"
    assert result["first_at_utc"] == target["first_at_utc"]
    assert result["second_at_utc"] == target["second_at_utc"]


@pytest.mark.parametrize(
    ("offset", "expected"), [(-60, True), (60, False), (-1, False), (0, False)]
)
async def test_time_change_must_fit_the_expected_direction(read, offset, expected):
    await read(10, offset, start=BERLIN_SPRING)
    pair = await read(16, offset, start=BERLIN_SPRING)
    assert ("ha_minute_comparison" in pair) is expected
    check = await read(22, 0, start=BERLIN_SPRING)
    assert ("ha_minute_comparison" in check) is expected


@pytest.mark.parametrize(
    "interruption",
    [
        "connection",
        "firmware",
        "zone",
        "too_old",
        "new_minute",
        "host_drift",
        "repeat",
        "format",
        "error",
        "poll",
    ],
)
async def test_unrelated_observation_cannot_match_the_reference(
    hass, calendar_entry, read, interruption
):
    entry, _, _, _, mode = calendar_entry
    runtime = entry.runtime_data
    start = BASE + timedelta(seconds=35 if interruption == "new_minute" else 0)
    drift = 0.6 if interruption == "host_drift" else 0
    await read(0, -3, start=start)
    assert "ha_minute_comparison" in await read(6, -3, start=start, jump=drift)
    stamp = 12
    if interruption == "connection":
        runtime.unit.generation += 1
    elif interruption == "firmware":
        runtime.unit._clock_firmware_epoch = object()
    elif interruption == "zone":
        await hass.config.async_set_time_zone("Europe/Paris")
    elif interruption == "too_old":
        stamp = 36
    elif interruption == "new_minute":
        stamp = 20
    elif interruption == "repeat":
        stamp = 6
    elif interruption == "format":
        with pytest.raises(HomeAssistantError):
            await read(9, 0, display=0)
    elif interruption == "error":
        mode[0] = "clock_timeout"
        with pytest.raises(HomeAssistantError):
            await read(9, 0)
        mode[0] = None
        await runtime.async_refresh()
    elif interruption == "poll":
        mode[0] = "partial"
        await runtime.async_refresh()
        assert not runtime.last_update_success
        mode[0] = None
        await runtime.async_refresh()
    result = await read(stamp, 0, start=start, jump=2 * drift)
    assert "ha_minute_comparison" not in result
    assert runtime.read_diagnostics["reference"]["last_ha_minute_comparison"] is None
