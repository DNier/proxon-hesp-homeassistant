"""Read-only entities for the separately configured T300 device."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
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
from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    PERCENTAGE,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo, EntityCategory, EntityDescription
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from homeassistant.util import dt as dt_util

from .const import CONF_UNIT_ID, DEFAULT_T300_UNIT_ID, DOMAIN, T300_BLOCK_STRATEGIES
from .t300_forecast import MAX_GAP, HeatingForecast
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


CLOCK_CHECK = SensorEntityDescription(
    key="clock_check_status",
    translation_key="t300_clock_check_status",
    device_class=SensorDeviceClass.ENUM,
    options=[
        "not_checked",
        "same_minute",
        "stalled_calendar",
        "inconsistent_samples",
        "device_behind",
        "device_ahead",
        "offset_transition",
        "minute_boundary",
        "matches_expected_shift",
        "unexpected_dst_offset",
        "ha_minute_changed",
        "ambiguous_host_minute",
        "ambiguous_local_minute",
        "nonexistent_local_minute",
        "invalid_clock_format",
        "ambiguous_12h_clock",
        "invalid_clock_calendar",
        "invalid_clock_weekday",
        "ha_timezone_changed",
        "ha_time_discontinuity",
        "slow_clock_read",
        "read_failed",
        "cancelled",
    ],
    icon="mdi:clock-alert-outline",
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
)


async def async_setup_t300_sensors(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the T300 sensor allowlist without HESP entities or room children."""
    descriptions = SENSOR_DESCRIPTIONS
    snapshots = []
    if read_strategy(entry.options) in T300_BLOCK_STRATEGIES:
        descriptions = (*descriptions, *REFERENCE_SENSOR_DESCRIPTIONS)
        snapshots.append(T300ClockCheck(entry, CLOCK_CHECK))
        for key, unit in (
            ("clock_observed_local", None),
            ("clock_difference_at_check", UnitOfTime.MINUTES),
        ):
            snapshots.append(
                T300ClockSnapshot(
                    entry,
                    SensorEntityDescription(
                        key=key,
                        translation_key=f"t300_{key}",
                        icon="mdi:clock-check-outline",
                        native_unit_of_measurement=unit,
                        entity_category=EntityCategory.DIAGNOSTIC,
                        entity_registry_enabled_default=False,
                    ),
                )
            )
    async_add_entities(
        [
            *(T300Sensor(entry, item) for item in descriptions),
            *snapshots,
            T300HeatingEnd(entry),
        ]
    )


async def async_setup_t300_binary_sensors(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose reported T300 relay and configuration states without controls."""
    entities = [T300BinarySensor(entry, item) for item in BINARY_SENSOR_DESCRIPTIONS]
    if read_strategy(entry.options) in T300_BLOCK_STRATEGIES:
        from .t300_gap_entity import T300SettingsChangedAfterGap

        entities.extend(
            T300BinarySensor(entry, item)
            for item in REFERENCE_BINARY_SENSOR_DESCRIPTIONS
        )
        entities.append(T300SettingsChangedAfterGap(entry))
    async_add_entities(entities)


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


class T300ClockSnapshot(T300Sensor):
    """Historical result of an explicit D06 comparison, never a polling clock."""

    async def async_update(self) -> None:
        """Entity refreshes must not trigger a device poll or a clock check."""

    @property
    def _value(self):
        sample = self.coordinator.last_clock_comparison
        return sample[self.entity_description.key] if sample else None

    @property
    def extra_state_attributes(self):
        sample = self.coordinator.last_clock_comparison or {}
        return {
            "checked_at_utc": sample.get("checked_at_utc"),
            "assumed_timezone": sample.get("assumed_timezone"),
            "last_check_status": self.coordinator.last_clock_status,
        }


class T300ClockCheck(T300ClockSnapshot):
    """Local outcome of the last attempt, even before a valid comparison."""

    @property
    def available(self) -> bool:
        # A failed poll must not hide the reason for an unsuccessful check.
        return True

    @property
    def _value(self) -> str:
        return self.coordinator.last_clock_status or "not_checked"

    @property
    def extra_state_attributes(self):
        sample = self.coordinator.last_clock_comparison or {}
        return {
            "last_attempt_utc": self.coordinator.last_clock_attempt_utc,
            "last_comparison_utc": sample.get("checked_at_utc"),
            # Keep the historical values with their own time and zone even
            # when a later poll makes the two snapshot sensors unavailable.
            "last_device_local": sample.get("clock_observed_local"),
            "last_device_minus_ha_minutes": sample.get("clock_difference_at_check"),
            "assumed_timezone": sample.get("assumed_timezone"),
        }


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


@dataclass(frozen=True)
class _HeatingHistory(ExtraStoredData):
    """Only reuse calibration for the same entry and Modbus endpoint."""

    binding: str
    rates: list[float]

    def as_dict(self) -> dict:
        return {"binding": self.binding, "v": 1, "rates": self.rates}


class T300HeatingEnd(T300Entity, SensorEntity, RestoreEntity):
    """Observe complete polls only while the user has enabled the estimate."""

    def __init__(self, entry: T300ConfigEntry) -> None:
        super().__init__(
            entry,
            SensorEntityDescription(
                key="heating_end_estimate",
                translation_key="t300_heating_end_estimate",
                device_class=SensorDeviceClass.TIMESTAMP,
                entity_registry_enabled_default=False,
                icon="mdi:clock-end",
            ),
        )
        identity = (
            entry.entry_id,
            entry.data.get(CONF_HOST),
            entry.data.get(CONF_PORT),
            entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID),
        )
        self._binding = sha256(repr(identity).encode()).hexdigest()
        self._model = HeatingForecast()
        self._expiry: CALLBACK_TYPE | None = None
        self._last_poll_id: int | None = None
        self._last_settings: tuple | None = None
        self._attr_native_value = None
        self._attr_available = False

    @property
    def available(self) -> bool:
        # A healthy tank at rest has no forecast. Do not equate this with
        # communication loss or resurrect yesterday's timestamp from storage.
        return self.coordinator.last_update_success and self._attr_available

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        return _HeatingHistory(self._binding, self._model.rates)

    async def async_added_to_hass(self) -> None:
        if stored := await self.async_get_last_extra_data():
            history = stored.as_dict()
            if history.get("binding") == self._binding and history.get("v") == 1:
                self._model.restore(history.get("rates"))
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_expiry)
        self._consume_poll()

    async def async_update(self) -> None:
        """Only coordinator notifications can advance this cached estimate."""

    @callback
    def _handle_coordinator_update(self) -> None:
        self._consume_poll()
        self.async_write_ha_state()

    def _cancel_expiry(self) -> None:
        if self._expiry is not None:
            self._expiry()
            self._expiry = None

    def _clear(self) -> None:
        self._cancel_expiry()
        self._model.reset()
        self._attr_native_value = None
        self._attr_extra_state_attributes = None
        self._attr_available = False

    @callback
    def _expired(self, _: datetime) -> None:
        self._expiry = None
        self._clear()
        self.async_write_ha_state()

    def _consume_poll(self) -> None:
        coordinator = self.coordinator
        poll = coordinator.published_poll
        if (
            not coordinator.last_update_success
            or poll.get("success") is not True
            or coordinator.reference_stopped
            or coordinator.closing
        ):
            self._clear()
            return

        data = coordinator.reported_values or {}
        settings = (
            data.get("operation_enabled"),
            data.get("boost_configured"),
            data.get("target_temperature"),
        )
        # Settings may be invalidated or reconciled between full polls.
        # Neither the cached temperatures nor the freshness deadline advance.
        if self._last_poll_id == poll["poll_id"]:
            if settings != self._last_settings:
                self._clear()
            return
        self._last_poll_id = poll["poll_id"]
        self._last_settings = settings
        finished = datetime.fromisoformat(poll["finished_at_utc"])
        deadline = finished + MAX_GAP
        if not finished <= dt_util.utcnow() < deadline:
            self._clear()
            return
        self._cancel_expiry()
        self._attr_native_value = self._model.observe(finished, data)
        self._attr_available = True
        self._attr_extra_state_attributes = (
            {"valid_until": deadline.isoformat()} if self._attr_native_value else None
        )
        self._expiry = async_track_point_in_utc_time(self.hass, self._expired, deadline)
