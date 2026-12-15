"""Read-only entities for the separately configured T300 device."""

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo, EntityCategory, EntityDescription
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from .const import DOMAIN, T300_BLOCK_STRATEGIES
from .t300_reference import read_strategy

type T300ConfigEntry = ConfigEntry[DataUpdateCoordinator[dict[str, Any]]]

SENSOR_DESCRIPTIONS = (
    *(
        SensorEntityDescription(
            key=key,
            translation_key=f"t300_{key}",
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
        )
        for key in ("tank_bottom", "tank_middle")
    ),
    SensorEntityDescription(
        key="target_temperature",
        translation_key="t300_target_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=f"t300_{key}",
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )
        for key in (
            "temp_before_evaporator",
            "temp_evaporator",
            "temp_compressor",
            "temp_suction",
        )
    ),
    SensorEntityDescription(
        key="fan_percent",
        translation_key="t300_fan_percent",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:fan",
    ),
    SensorEntityDescription(
        key="software",
        translation_key="t300_software",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:information-outline",
    ),
)

BINARY_SENSOR_DESCRIPTIONS = (
    *(
        BinarySensorEntityDescription(key=key, translation_key=f"t300_{key}")
        for key in (
            "compressor_relay",
            "heat_rod_relay",
            "fan_relay",
            "defrost_relay",
            "operation_enabled",
            "boost_configured",
        )
    ),
    *(
        BinarySensorEntityDescription(
            key=key,
            translation_key=f"t300_{key}",
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )
        for key in ("auxiliary_pump_relay", "modbus_write_enabled")
    ),
)


REFERENCE_SENSOR_DESCRIPTIONS = (
    SensorEntityDescription(
        key="heat_rod_target",
        translation_key="t300_heat_rod_target",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="display_standby",
        translation_key="t300_display_standby",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

REFERENCE_BINARY_SENSOR_DESCRIPTIONS = (
    BinarySensorEntityDescription(
        key="legionella_configured",
        translation_key="t300_legionella_configured",
        icon="mdi:water-thermometer",
    ),
    BinarySensorEntityDescription(
        key="pv_priority_configured",
        translation_key="t300_pv_priority_configured",
        icon="mdi:solar-power",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_t300_sensors(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the T300 sensor allowlist without HESP entities or room children."""
    descriptions = SENSOR_DESCRIPTIONS
    if read_strategy(entry.options) in T300_BLOCK_STRATEGIES:
        descriptions = (*descriptions, *REFERENCE_SENSOR_DESCRIPTIONS)
    async_add_entities(T300Sensor(entry, item) for item in descriptions)


async def async_setup_t300_binary_sensors(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose reported T300 relay and configuration states without controls."""
    descriptions = BINARY_SENSOR_DESCRIPTIONS
    if read_strategy(entry.options) in T300_BLOCK_STRATEGIES:
        descriptions = (*descriptions, *REFERENCE_BINARY_SENSOR_DESCRIPTIONS)
    async_add_entities(T300BinarySensor(entry, item) for item in descriptions)


class T300Entity(CoordinatorEntity[DataUpdateCoordinator[dict[str, Any]]]):
    """Group cached readings under this T300 config entry's stable identity."""

    _attr_has_entity_name = True

    def __init__(self, entry: T300ConfigEntry, description: EntityDescription) -> None:
        super().__init__(entry.runtime_data, context=description.key)
        self.entity_description = description
        self._entry_unique_id = entry.unique_id
        self._device_name = entry.title
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"

    @property
    def device_info(self) -> DeviceInfo:
        software = (self.coordinator.data or {}).get("software")
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry_unique_id)},
            name=self._device_name,
            manufacturer="Zimmermann",
            model="PROXON T300",
            sw_version=str(software) if software is not None else None,
        )

    @property
    def _value(self) -> Any:
        values = getattr(self.coordinator, "reported_values", self.coordinator.data)
        return (values or {}).get(self.entity_description.key)

    @property
    def available(self) -> bool:
        return super().available and self._value is not None


class T300Sensor(T300Entity, SensorEntity):
    """A pre-scaled T300 value, read only from the coordinator cache."""

    entity_description: SensorEntityDescription

    @property
    def native_value(self) -> Any:
        return self._value


class T300BinarySensor(T300Entity, BinarySensorEntity):
    """Preserve unknown values; integer or string truthiness is not a state."""

    entity_description: BinarySensorEntityDescription

    @property
    def available(self) -> bool:
        return super().available and isinstance(self._value, bool)

    @property
    def is_on(self) -> bool | None:
        value = self._value
        return value if isinstance(value, bool) else None
