"""Real HA sensors and registry backed by an in-memory passive TCP stream."""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.const import (
    CONF_P2_REFERENCE_DISPLAY,
    DOMAIN,
    PROFILE,
)
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.telemetry_migration import RAW_SENSOR_REPLACEMENTS


async def test_setup_values_availability_registry_and_unload(hass, frames):
    reader = asyncio.StreamReader()
    reader.feed_data(b"".join(frames.values()))
    controller = json.loads(
        (Path(__file__).parent / "fixtures/controller_frames.json").read_text()
    )
    reader.feed_data(b"".join(bytes.fromhex(frame) for frame in controller.values()))
    closed = asyncio.Event()

    @asynccontextmanager
    async def receiver(*args):
        try:
            yield reader
        finally:
            closed.set()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="PROXON",
        unique_id="stable-unit",
        data={"host": "private.test", "port": 4196, "profile": PROFILE},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        fan_id = registry.async_get_entity_id("sensor", DOMAIN, "stable-unit_fan_level")
        mode_id = registry.async_get_entity_id(
            "sensor", DOMAIN, "stable-unit_operating_mode"
        )
        assert hass.states.get(fan_id).state == "3"
        assert hass.states.get(mode_id).state == "eco_summer"
        device = dr.async_get(hass).async_get(registry.async_get(fan_id).device_id)
        filter_id = registry.async_get_entity_id(
            "sensor", DOMAIN, "stable-unit_filter_days"
        )
        assert hass.states.get(filter_id).state == "114"
        assert hass.states.get(filter_id).attributes["unit_of_measurement"] == "d"
        for key in RAW_SENSOR_REPLACEMENTS:
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"stable-unit_{key}")
                is None
            )
        clock_id = registry.async_get_entity_id(
            "sensor", DOMAIN, "stable-unit_device_clock"
        )
        assert registry.async_get(clock_id).disabled_by is not None
        assert hass.states.get(clock_id) is None
        hours_id = registry.async_get_entity_id(
            "sensor", DOMAIN, "stable-unit_counter_02d4"
        )
        assert hass.states.get(hours_id).state == "26708"
        assert hass.states.get(hours_id).attributes["unit_of_measurement"] == "h"
        assert hass.states.get(hours_id).attributes["device_class"] == "duration"
        assert registry.async_get(filter_id).entity_category.value == "diagnostic"
        assert "state_class" not in hass.states.get(hours_id).attributes
        assert device.model == "PROXON (HESP)"
        assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 90
        led_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "stable-unit_bde_green_led"
        )
        led = registry.async_get(led_id)
        assert led.disabled_by == er.RegistryEntryDisabler.INTEGRATION
        assert led.entity_category.value == "diagnostic"
        assert led.device_id == device.id
        assert hass.states.get(led_id) is None
        for key in (
            "bde_boost_timer",
            "bde_boost_remaining",
            "bde_eco_selection",
            "fan_level_comparison",
        ):
            optional_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"stable-unit_{key}"
            )
            optional = registry.async_get(optional_id)
            assert optional.disabled_by == er.RegistryEntryDisabler.INTEGRATION
            assert optional.entity_category is None
            assert optional.device_id == device.id
            assert hass.states.get(optional_id) is None
        for key in (
            "device_datetime",
            "device_clock_difference",
            "device_clock_check_status",
            "device_date",
            "controller_fan_level",
            "compressor_command_percent",
            "heat_pump_start_threshold",
            "heat_pump_continuous_run_threshold",
            "fan_supply_control_percent",
            "fan_extract_control_percent",
            "raw_118000_01f8",
            "raw_118000_03b6",
            "raw_118007_0191",
            "raw_0208",
        ):
            diagnostic_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"stable-unit_{key}"
            )
            diagnostic = registry.async_get(diagnostic_id)
            assert diagnostic.disabled_by == er.RegistryEntryDisabler.INTEGRATION
            assert diagnostic.entity_category.value == "diagnostic"
            assert diagnostic.device_id == device.id
            assert hass.states.get(diagnostic_id) is None
        new_ids = []
        from custom_components.proxon_hesp.hesp.decoder import TEMPERATURE_KEYS

        for key in (
            *TEMPERATURE_KEYS,
            "fan_supply_rpm",
            "fan_extract_rpm",
            "compressor_rpm",
        ):
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"stable-unit_{key}"
            )
            registered = registry.async_get(entity_id)
            assert registered.device_id == device.id
            if key not in TEMPERATURE_KEYS[:4]:
                assert registered.disabled_by == er.RegistryEntryDisabler.INTEGRATION
                assert registered.entity_category.value == "diagnostic"
                assert hass.states.get(entity_id) is None
                continue
            new_ids.append(entity_id)
            assert registered.disabled_by is None
            assert registered.entity_category is None
            state = hass.states.get(entity_id)
            assert state.state not in ("unavailable", "unknown")
            assert state.attributes["state_class"] == "measurement"
            assert state.attributes["unit_of_measurement"] == (
                "°C" if key in TEMPERATURE_KEYS else "rpm"
            )
            if key in TEMPERATURE_KEYS:
                assert state.attributes["device_class"] == "temperature"
        runtime = entry.runtime_data
        start_id = registry.async_get_entity_id(
            "button", DOMAIN, "stable-unit_capture_start"
        )
        await hass.services.async_call(
            "button", "press", {"entity_id": start_id}, blocking=True
        )
        reader.feed_data(b"unrecognized_capture_data")
        await hass.async_block_till_done()
        assert (
            runtime.capture.export()["chunks"][0]["hex"]
            == b"unrecognized_capture_data".hex()
        )
        runtime.capture.clear()
        # One value expires while another remains fresh.
        reading, timestamp = runtime.values["fan_level"]
        runtime.values["fan_level"] = (reading, timestamp - 31)
        runtime._notify()
        assert hass.states.get(fan_id).state == "unavailable"
        assert hass.states.get(mode_id).state == "eco_summer"
        diagnostic = await async_get_config_entry_diagnostics(hass, entry)
        assert "private.test" not in str(diagnostic)
        assert "stable-unit" not in str(diagnostic)
        assert diagnostic["application_bytes_sent"] == 0
        assert diagnostic["statistics"]["accepted"] == 39
        reader.feed_eof()
        await hass.async_block_till_done()
        assert hass.states.get(mode_id).state == "unavailable"
        assert all(
            hass.states.get(entity_id).state == "unavailable" for entity_id in new_ids
        )
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert runtime.task is None
        assert runtime.timer is None
        assert closed.is_set()


@pytest.mark.parametrize(
    ("p2_selected", "update_during_setup"),
    [(False, False), (True, False), (False, True)],
)
async def test_existing_device_metadata_updates_in_place(
    hass, frames, p2_selected, update_during_setup
):
    reader = asyncio.StreamReader()
    reader.feed_data(frames["0xe1"])

    @asynccontextmanager
    async def receiver(*args):
        yield reader

    unique_id = "existing-unit"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ventilation unit",
        unique_id=unique_id,
        data={"host": "gateway.test", "port": 4196, "profile": PROFILE},
        options={CONF_P2_REFERENCE_DISPLAY: True} if p2_selected else {},
    )
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, unique_id)},
        name=entry.title,
        model="PROXON P-Serie (HESP)",
    )
    devices.async_update_device(device.id, name_by_user="Ventilation")
    display = entities.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{unique_id}_bde_operating_display",
        suggested_object_id="existing_bde_display",
        config_entry=entry,
        device_id=device.id,
    )
    entities.async_update_entity(display.entity_id, name="Operating label")
    led = entities.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        f"{unique_id}_bde_green_led",
        suggested_object_id="existing_bde_led",
        config_entry=entry,
        device_id=device.id,
        disabled_by=er.RegistryEntryDisabler.USER,
    )

    forward_platforms = hass.config_entries.async_forward_entry_setups

    async def forward_and_update(config_entry, platforms):
        await forward_platforms(config_entry, platforms)
        if update_during_setup:
            hass.config_entries.async_update_entry(
                config_entry, options={CONF_P2_REFERENCE_DISPLAY: True}
            )

    with (
        patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", forward_and_update
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        p2_selected = p2_selected or update_during_setup
        updated = devices.async_get(device.id)
        assert updated.model == ("PROXON P2 (HESP)" if p2_selected else "PROXON (HESP)")
        assert entry.runtime_data.bde_display._p2_reference is p2_selected
        assert updated.identifiers == device.identifiers
        assert updated.config_entries == {entry.entry_id}
        assert updated.name_by_user == "Ventilation"
        assert updated.sw_version is None

        for original in (display, led):
            registered = entities.async_get(original.entity_id)
            assert registered.device_id == device.id
            assert registered.unique_id == original.unique_id
            assert registered.disabled_by == original.disabled_by
        assert entities.async_get(display.entity_id).name == "Operating label"
        fan_id = entities.async_get_entity_id(
            "sensor", DOMAIN, f"{unique_id}_fan_level"
        )
        assert entities.async_get(fan_id).device_id == device.id
        assert hass.states.get(fan_id).state == "3"

        runtime = entry.runtime_data
        capture = runtime.capture
        for selected in (not p2_selected, p2_selected):
            hass.config_entries.async_update_entry(
                entry, options={CONF_P2_REFERENCE_DISPLAY: selected}
            )
            await hass.async_block_till_done()
            updated = devices.async_get(device.id)
            assert updated.model == (
                "PROXON P2 (HESP)" if selected else "PROXON (HESP)"
            )
            assert updated.name_by_user == "Ventilation"
            assert entities.async_get(display.entity_id).device_id == device.id
            assert entities.async_get(led.entity_id).device_id == device.id
            assert entry.runtime_data is runtime
            assert entry.runtime_data.capture is capture
            assert runtime.bde_display._p2_reference is selected

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
