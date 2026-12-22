"""HA lifecycle of the passive fresh air comparison, using simulated states."""

import struct
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.const import (
    CONF_OUTDOOR_TEMPERATURE_SENSOR as REFERENCE,
)
from custom_components.proxon_hesp.const import DOMAIN, PROFILE, STALE_SECONDS
from custom_components.proxon_hesp.coordinator import ProxonRuntime
from custom_components.proxon_hesp.hesp.checksum import checksum
from custom_components.proxon_hesp.hesp.decoder import Reading
from custom_components.proxon_hesp.outdoor_monitor import (
    _reference_celsius,
    resolve_reference,
    valid_reference,
)

META = {"device_class": "temperature", "unit_of_measurement": "°C"}
REFERENCE_ID = "sensor.yard"
DIAG_ID = "binary_sensor.outdoor_comparison"


@pytest.mark.parametrize(
    ("state", "unit", "expected"),
    [
        ("0", "°C", 0.0),
        ("-3.1", "°C", -3.1),
        ("32", "°F", 0.0),
        ("86", "°F", 30.0),
        ("0", "K", None),
        ("unknown", "°F", None),
        ("unavailable", "°C", None),
        ("nan", "°C", None),
        ("inf", "°C", None),
        ("-1e9", "°C", None),
    ],
)
async def test_units_and_freshness(hass, state, unit, expected):
    hass.states.async_set(REFERENCE_ID, state, {**META, "unit_of_measurement": unit})
    reading = hass.states.get(REFERENCE_ID)
    at = reading.last_reported
    assert _reference_celsius(reading, at) == expected
    assert _reference_celsius(reading, at + timedelta(hours=1)) is None
    assert _reference_celsius(reading, at - timedelta(seconds=1)) is None
    hass.states.async_set(REFERENCE_ID, "10.0", {**META, "restored": True})
    assert _reference_celsius(hass.states.get(REFERENCE_ID), dt_util.utcnow()) is None


async def test_only_independent_temperature_sources(hass):
    registry = er.async_get(hass)
    for name in ("climate.room", "sensor.wrong", "sensor.nonexistent"):
        if name != "sensor.nonexistent":
            hass.states.async_set(name, "3", {**META, "device_class": "humidity"})
        assert not valid_reference(hass, name)
    hass.states.async_set(REFERENCE_ID, "7", META)
    assert valid_reference(hass, REFERENCE_ID)
    assert resolve_reference(hass, REFERENCE_ID) == REFERENCE_ID
    for platform in ("garden", DOMAIN):
        source = registry.async_get_or_create(
            "sensor",
            platform,
            "outside",
            original_device_class="temperature",
            unit_of_measurement="°C",
        )
        hass.states.async_set(source.entity_id, "unavailable")
        assert valid_reference(hass, source.entity_id) == (platform != DOMAIN)
        assert valid_reference(hass, source.id) == (platform != DOMAIN)


def _receive(runtime, t3=5.0, rpm=1100):
    stamp = time.monotonic()
    runtime.values.update(
        {
            "temperature_fresh": (Reading("temperature_fresh", t3), stamp),
            "fan_supply_rpm": (Reading("fan_supply_rpm", rpm), stamp),
        }
    )
    runtime._notify()


@pytest.fixture
async def installed(hass):
    """Use a real config entry with an in-memory receiver only."""
    registry = er.async_get(hass)
    source = registry.async_get_or_create(
        "sensor",
        "garden",
        "probe",
        suggested_object_id="yard",
        original_device_class="temperature",
        unit_of_measurement="°C",
    )
    hass.states.async_set(source.entity_id, "3", META)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="unit",
        title="P2",
        data={"profile": PROFILE, "host": "gateway.test", "port": 4196},
        options={REFERENCE: source.id},
    )
    entry.add_to_hass(hass)
    registry.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        "unit_outdoor_temperature_deviation",
        suggested_object_id="outdoor_comparison",
        config_entry=entry,
    )

    async def offline_start(runtime, _entry):
        runtime.connected = True
        _receive(runtime)

    with patch.object(ProxonRuntime, "start", offline_start):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry
        runtime = entry.runtime_data
        assert runtime.application_bytes_sent == 0
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert not runtime.listeners
        assert not runtime.diagnostic_listeners


async def test_reference_rename_replacement_and_removal(hass, installed):
    registry = er.async_get(hass)
    runtime = installed.runtime_data
    before = hass.states.get(DIAG_ID)
    assert before.state == "unknown"
    assert before.attributes["reason"] == "collecting"
    assert before.attributes["reference_entity_id"] == REFERENCE_ID
    assert before.attributes["device_class"] == "problem"
    new = "sensor.weather_station"
    with patch("homeassistant.core.ServiceRegistry.async_call") as service:
        registry.async_update_entity(REFERENCE_ID, new_entity_id=new)
        await hass.async_block_till_done()
        assert hass.states.get(DIAG_ID).state == "unavailable"
        hass.states.async_set(new, "34", {**META, "unit_of_measurement": "°F"})
        await hass.async_block_till_done()
        assert hass.states.get(DIAG_ID).attributes["reference_entity_id"] == new
        registry.async_remove(new)
        registry.async_get_or_create(
            "sensor", "other", "x", suggested_object_id="weather_station"
        )
        hass.states.async_set(new, "3", META)
        await hass.async_block_till_done()
        assert hass.states.get(DIAG_ID).state == "unavailable"
        assert resolve_reference(hass, installed.options[REFERENCE]) is None
        hass.config_entries.async_update_entry(installed, options={REFERENCE: new})
        await hass.async_block_till_done()
        assert hass.states.get(DIAG_ID).state == "unknown"
        hass.config_entries.async_update_entry(installed, options={})
        await hass.async_block_till_done()
        assert hass.states.get(DIAG_ID).state == "unavailable"
        assert installed.runtime_data is runtime
        service.assert_not_called()


async def test_only_current_connected_readings_with_supply_air(hass, installed):
    runtime = installed.runtime_data
    _receive(runtime, rpm=0)
    assert hass.states.get(DIAG_ID).state == "unavailable"
    for key in ("fan_supply_rpm", "temperature_fresh"):
        _receive(runtime)
        assert hass.states.get(DIAG_ID).state == "unknown"
        current, stamp = runtime.values[key]
        runtime.values[key] = current, stamp - STALE_SECONDS
        runtime._notify()
        assert hass.states.get(DIAG_ID).state == "unavailable"
    _receive(runtime)
    runtime.connected = False
    runtime._notify()
    assert hass.states.get(DIAG_ID).state == "unavailable"
    runtime.connected = True
    runtime._notify()
    assert hass.states.get(DIAG_ID).state == "unknown"
    hass.states.async_set(REFERENCE_ID, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(DIAG_ID).state == "unavailable"


def _frame(dp, payload):
    raw = (
        bytes.fromhex("224000") + struct.pack("<HHB", dp, 0, len(payload) * 2) + payload
    )
    return raw + checksum(raw).to_bytes(2, "little")


@pytest.mark.parametrize("fresh", [True, False])
async def test_rejected_fields_never_reuse_the_ordinary_cache(hass, installed, fresh):
    runtime = installed.runtime_data
    if fresh:

        def frame(value):
            return _frame(0x03B7, struct.pack("<11h", 0, 0, 0, value, *[0] * 7))

        valid, rejected = frame(40), frame(-1)  # 0xFFFF
    else:

        def frame(value):
            return _frame(0x00C9, struct.pack("<2f", value, 1000))

        valid, rejected = frame(500), frame(float("nan"))
    runtime.decoder.feed(valid + rejected)
    runtime._notify()
    assert runtime.get("temperature_fresh") and runtime.get("fan_supply_rpm")
    assert hass.states.get(DIAG_ID).state == "unavailable"
    runtime.decoder.feed(valid)
    runtime._notify()
    assert hass.states.get(DIAG_ID).state == "unknown"


@pytest.mark.parametrize("rebind", ["source", "time_zone", "endpoint"])
async def test_real_state_restore_and_option_rebinding(
    hass, installed, freezer, rebind
):
    """Accumulate thirty samples/hour without a single device or service call."""
    start = datetime(2030, 1, 1, tzinfo=UTC)
    for hour in range(37):
        for minute in range(30):
            freezer.move_to(start + timedelta(hours=hour, minutes=minute))
            hass.states.async_set(REFERENCE_ID, "3", META)
            _receive(installed.runtime_data, t3=8)
    await hass.async_block_till_done()
    before = hass.states.get(DIAG_ID)
    assert before.state == "on"
    assert before.attributes["reason"] == "deviation"
    assert before.attributes["difference_k"] == 5
    assert before.attributes["valid_hours"] == 36
    assert await hass.config_entries.async_reload(installed.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(DIAG_ID).state == "on"
    assert hass.states.get(DIAG_ID).attributes["valid_hours"] == 36

    # No new external reports, even with supply fan frames still arriving.
    freezer.move_to(start + timedelta(hours=38))
    _receive(installed.runtime_data)
    assert hass.states.get(DIAG_ID).state == "unavailable"
    hass.states.async_set(REFERENCE_ID, "3", META)
    installed.runtime_data._notify_diagnostics()
    assert hass.states.get(DIAG_ID).state == "on"

    if rebind == "source":
        hass.states.async_set("sensor.second", "3", META)
        hass.config_entries.async_update_entry(
            installed, options={REFERENCE: "sensor.second"}
        )
    elif rebind == "time_zone":
        await hass.config.async_set_time_zone("Asia/Kathmandu")
        installed.runtime_data._notify_diagnostics()
    else:
        hass.config_entries.async_update_entry(
            installed, data={**installed.data, "host": "different.test"}
        )
    await hass.async_block_till_done()
    assert hass.states.get(DIAG_ID).state == "unknown"
    assert hass.states.get(DIAG_ID).attributes["valid_hours"] == 0
