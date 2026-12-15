"""T300 entities use real HA registries and cached coordinator updates only."""

import logging
from unittest.mock import patch

import pytest
from homeassistant.components.sensor import SensorStateClass
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.t300_entities import (
    BINARY_SENSOR_DESCRIPTIONS,
    SENSOR_DESCRIPTIONS,
    T300BinarySensor,
    T300Sensor,
    async_setup_t300_binary_sensors,
    async_setup_t300_sensors,
)

# Synthetic values chosen for tests; not a device recording.
SAMPLE = {
    "tank_bottom": 44.0,
    "tank_middle": 46.0,
    "target_temperature": 49.5,
    "temp_before_evaporator": 11.0,
    "temp_evaporator": 8.0,
    "temp_compressor": 52.0,
    "temp_suction": 26.0,
    "fan_percent": 0,
    "software": "0038",
    "compressor_relay": False,
    "heat_rod_relay": False,
    "fan_relay": False,
    "defrost_relay": False,
    "operation_enabled": True,
    "boost_configured": False,
    "auxiliary_pump_relay": False,
    "modbus_write_enabled": True,
}
DISABLED_KEYS = {
    "temp_before_evaporator",
    "temp_evaporator",
    "temp_compressor",
    "temp_suction",
    "fan_percent",
    "software",
    "auxiliary_pump_relay",
    "modbus_write_enabled",
}


@pytest.fixture
async def configured_t300(hass):
    """Install just the owned entity module, without gateway or runtime setup."""
    entry = MockConfigEntry(domain=DOMAIN, title="T300", unique_id="stable-t300")
    entry.add_to_hass(hass)
    coordinator = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), name="T300 test", config_entry=entry
    )
    coordinator.async_set_updated_data(dict(SAMPLE))
    entry.runtime_data = coordinator

    async def setup(hass, config_entry):
        await hass.config_entries.async_forward_entry_setups(
            config_entry, ["sensor", "binary_sensor"]
        )
        return True

    async def unload(hass, config_entry):
        return await hass.config_entries.async_unload_platforms(
            config_entry, ["sensor", "binary_sensor"]
        )

    with (
        patch("custom_components.proxon_hesp.async_setup_entry", setup),
        patch("custom_components.proxon_hesp.async_unload_entry", unload),
        patch(
            "custom_components.proxon_hesp.sensor.async_setup_entry",
            async_setup_t300_sensors,
        ),
        patch(
            "custom_components.proxon_hesp.binary_sensor.async_setup_entry",
            async_setup_t300_binary_sensors,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        entities = {
            item.unique_id.removeprefix("stable-t300_"): item
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        yield entry, coordinator, entities
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_device_grouping_allowlist_and_diagnostic_defaults(hass, configured_t300):
    entry, _, entities = configured_t300
    other = MockConfigEntry(domain=DOMAIN, title="P2", unique_id="existing-hesp")
    other.add_to_hass(hass)
    devices = dr.async_get(hass)
    hesp_device = devices.async_get_or_create(
        config_entry_id=other.entry_id,
        identifiers={(DOMAIN, "existing-hesp")},
        name="P2",
        model="PROXON (HESP)",
    )
    assert set(entities) == set(SAMPLE) | {"heating_end_estimate"}
    assert len(entities) == 18
    assert {item.domain for item in entities.values()} == {"sensor", "binary_sensor"}
    device_ids = {item.device_id for item in entities.values()}
    assert len(device_ids) == 1
    device = devices.async_get(device_ids.pop())
    assert device.id != hesp_device.id
    assert device.identifiers == {(DOMAIN, entry.unique_id)}
    assert device.manufacturer == "Zimmermann"
    assert device.model == "PROXON T300"
    assert device.sw_version == "0038"
    assert device.via_device_id is None
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 1
    for key, entity in entities.items():
        if key == "heating_end_estimate":
            assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            assert entity.entity_category is None
            assert entity.translation_key == "t300_heating_end_estimate"
            assert hass.states.get(entity.entity_id) is None
        elif key in DISABLED_KEYS:
            assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            assert entity.entity_category is EntityCategory.DIAGNOSTIC
            assert hass.states.get(entity.entity_id) is None
        else:
            assert entity.disabled_by is None
            assert entity.entity_category is None
            assert hass.states.get(entity.entity_id).state != "unavailable"


async def test_temperature_and_reported_boolean_values(hass, configured_t300):
    _, _, entities = configured_t300
    for key, expected in (
        ("tank_bottom", "44.0"),
        ("tank_middle", "46.0"),
        ("target_temperature", "49.5"),
        ("compressor_relay", "off"),
        ("operation_enabled", "on"),
        ("boost_configured", "off"),
    ):
        assert hass.states.get(entities[key].entity_id).state == expected
    tank = hass.states.get(entities["tank_bottom"].entity_id)
    assert tank.attributes["device_class"] == "temperature"
    assert tank.attributes["unit_of_measurement"] == "°C"
    assert tank.attributes["state_class"] == SensorStateClass.MEASUREMENT
    target = hass.states.get(entities["target_temperature"].entity_id)
    assert "state_class" not in target.attributes
    # A reported defrost relay is not presented as confirmed physical defrosting.
    relay = hass.states.get(entities["defrost_relay"].entity_id)
    assert "device_class" not in relay.attributes


async def test_failed_poll_marks_every_enabled_entity_unavailable_then_recovers(
    hass, configured_t300
):
    _, coordinator, entities = configured_t300
    coordinator.async_set_update_error(UpdateFailed("No valid T300 response"))
    await hass.async_block_till_done()
    enabled = [item for item in entities.values() if item.disabled_by is None]
    assert all(hass.states.is_state(item.entity_id, "unavailable") for item in enabled)
    coordinator.async_set_updated_data({**SAMPLE, "tank_bottom": 47.1})
    await hass.async_block_till_done()
    assert hass.states.is_state(entities["tank_bottom"].entity_id, "47.1")
    assert hass.states.is_state(entities["compressor_relay"].entity_id, "off")


@pytest.mark.parametrize("missing", [None, "absent"])
async def test_unknown_field_does_not_hide_other_fresh_values(
    hass, configured_t300, missing
):
    _, coordinator, entities = configured_t300
    data = {**SAMPLE, "tank_bottom": None, "compressor_relay": None}
    if missing == "absent":
        data.pop("tank_bottom")
        data.pop("compressor_relay")
    coordinator.async_set_updated_data(data)
    await hass.async_block_till_done()
    assert hass.states.is_state(entities["tank_bottom"].entity_id, "unavailable")
    assert hass.states.is_state(entities["compressor_relay"].entity_id, "unavailable")
    assert hass.states.is_state(entities["tank_middle"].entity_id, "46.0")
    assert hass.states.is_state(entities["operation_enabled"].entity_id, "on")


@pytest.mark.parametrize("value", [None, 0, 1, 0.0, 1.0, "on", "off", "false"])
async def test_binary_sensors_accept_only_real_booleans(hass, value):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="boolean-t300")
    coordinator = entry.runtime_data = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), name="T300 bool test", config_entry=entry
    )
    coordinator.async_set_updated_data(
        {item.key: value for item in BINARY_SENSOR_DESCRIPTIONS}
    )
    for description in BINARY_SENSOR_DESCRIPTIONS:
        entity = T300BinarySensor(entry, description)
        assert entity.is_on is None
        assert not entity.available
    for actual in (True, False):
        coordinator.async_set_updated_data(
            {item.key: actual for item in BINARY_SENSOR_DESCRIPTIONS}
        )
        for description in BINARY_SENSOR_DESCRIPTIONS:
            entity = T300BinarySensor(entry, description)
            assert entity.is_on is actual
            assert entity.available


async def test_cached_metadata_identity_and_no_raw_attributes(hass):
    entry = MockConfigEntry(domain=DOMAIN, title="T300", unique_id="stable-t300")
    coordinator = entry.runtime_data = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), name="T300 metadata", config_entry=entry
    )
    coordinator.async_set_updated_data(dict(SAMPLE))
    for description in (*SENSOR_DESCRIPTIONS, *BINARY_SENSOR_DESCRIPTIONS):
        cls = T300Sensor if description in SENSOR_DESCRIPTIONS else T300BinarySensor
        entity = cls(entry, description)
        assert entity.unique_id == f"stable-t300_{description.key}"
        assert description.translation_key == f"t300_{description.key}"
        assert entity.extra_state_attributes is None
        assert entity.device_info["sw_version"] == "0038"
    coordinator.async_set_updated_data({**SAMPLE, "software": "0039"})
    assert entity.device_info["sw_version"] == "0039"
