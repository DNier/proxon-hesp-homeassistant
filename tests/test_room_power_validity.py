"""Power and heat evidence from existing room sensors in Home Assistant."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from tests.test_rooms import ROOM, state, update_rooms
from tests.test_rooms import room_entry as room_entry


@pytest.mark.parametrize(
    ("age_us", "valid"),
    [(-1, False), (0, True), (300_000_000, True), (300_000_001, False)],
)
async def test_report_age_includes_only_present_and_recent_past(
    hass, room_entry, age_us, valid
):
    hass.states.async_set("sensor.power", "0.025", {"unit_of_measurement": "kW"})
    await hass.async_block_till_done()
    reported = hass.states.get("sensor.power").last_reported
    with patch("custom_components.proxon_hesp.rooms.dt_util") as clock:
        clock.utcnow.return_value = reported + timedelta(microseconds=age_us)
        async_fire_time_changed(hass, reported + timedelta(seconds=360))
        await hass.async_block_till_done()
    assert state(hass, "heating").state == ("on" if valid else "unknown")
    if valid:
        assert float(state(hass, "power").state) == 25
    else:
        assert state(hass, "power").state == "unknown"


@pytest.mark.parametrize(
    ("first", "unit", "second", "heat"),
    [
        ("1e308", "kW", "0", "unknown"),
        ("1e308", "kW", "10", "unknown"),
        ("1e308", "kW", "11", "on"),
        ("1e308", "W", "1e308", "on"),
    ],
)
async def test_overflow_keeps_only_independent_heat_evidence(
    hass, room_entry, first, unit, second, heat
):
    room = {**ROOM, "power_sensors": ["sensor.power", "sensor.second"]}
    await update_rooms(hass, room_entry, [room])
    hass.states.async_set("sensor.power", first, {"unit_of_measurement": unit})
    hass.states.async_set("sensor.second", second, {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert state(hass, "power").state == "unknown"
    assert state(hass, "heating").state == heat

    hass.states.async_set("sensor.power", "0.006", {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.second", "4", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert float(state(hass, "power").state) == 10
    assert state(hass, "heating").state == "off"
