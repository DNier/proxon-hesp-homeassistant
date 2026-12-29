"""Read-only panel and controller sensors."""

import time
from datetime import UTC, date, datetime, timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfTemperature, UnitOfTime
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ProxonConfigEntry
from .bde_display import DISPLAY_STATES
from .boost_timing import TIMER_STATES
from .capture import STATUSES
from .const import CONF_PROFILE, DOMAIN, PROFILE_T300
from .event_capture import EVENT_STATUSES
from .hesp.decoder import (
    BDE_TARGET_KEY,
    MODES,
    PANEL_RAW_POINTS,
    RAW_OBSERVATION_SOURCES,
    RAW_POINTS,
    TEMPERATURE_KEYS,
)
from .p2_clock import CLOCK_OBSERVATIONS
from .rooms import async_setup_rooms
from .telemetry_migration import RAW_SENSOR_REPLACEMENTS

AIR_TEMPERATURE_KEYS = frozenset(TEMPERATURE_KEYS[:4])
BOOST_KEYS = {"bde_boost_timer": "status", "bde_boost_remaining": "remaining_minutes"}
BDE_COMMAND_STATUS = SensorEntityDescription(
    key="bde_command_status",
    translation_key="bde_command_status",
    device_class=SensorDeviceClass.ENUM,
    entity_category=EntityCategory.DIAGNOSTIC,
    icon="mdi:clipboard-check-outline",
    options=[
        "idle",
        "preparing",
        "confirming",
        "confirmed",
        "aborted",
        "unconfirmed",
        "reconciled",
        "storage_error",
        "binding_error",
        "unchanged",
        "refused",
    ],
)

DESCRIPTIONS = (
    SensorEntityDescription(
        key="bde_eco_selection",
        translation_key="bde_eco_selection",
        device_class=SensorDeviceClass.ENUM,
        options=["1", "2", "3", "4"],
        entity_registry_enabled_default=False,
        icon="mdi:fan",
    ),
    SensorEntityDescription(
        key="fan_level_comparison",
        translation_key="fan_level_comparison",
        device_class=SensorDeviceClass.ENUM,
        options=["matching", "different"],
        entity_registry_enabled_default=False,
        icon="mdi:compare-horizontal",
    ),
    SensorEntityDescription(
        key="bde_boost_timer",
        translation_key="bde_boost_timer",
        device_class=SensorDeviceClass.ENUM,
        options=list(TIMER_STATES),
        entity_registry_enabled_default=False,
        icon="mdi:timer-outline",
    ),
    SensorEntityDescription(
        key="bde_boost_remaining",
        translation_key="bde_boost_remaining",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        entity_registry_enabled_default=False,
        icon="mdi:timer-sand",
    ),
    SensorEntityDescription(
        key="bde_operating_display",
        translation_key="bde_operating_display",
        device_class=SensorDeviceClass.ENUM,
        options=list(DISPLAY_STATES),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:monitor-dashboard",
    ),
    SensorEntityDescription(
        key="heat_recovery_estimate",
        translation_key="heat_recovery_estimate",
        entity_registry_enabled_default=False,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        icon="mdi:percent-circle-outline",
    ),
    SensorEntityDescription(
        key="cooling_threshold",
        translation_key="cooling_threshold",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        icon="mdi:thermometer",
    ),
    SensorEntityDescription(
        key="heat_pump_start_threshold",
        translation_key="heat_pump_start_threshold",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        device_class=SensorDeviceClass.TEMPERATURE_DELTA,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        suggested_display_precision=1,
        icon="mdi:thermometer",
    ),
    SensorEntityDescription(
        key="heat_pump_continuous_run_threshold",
        translation_key="heat_pump_continuous_run_threshold",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        icon="mdi:thermometer",
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=key,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            native_unit_of_measurement=PERCENTAGE,
            suggested_display_precision=0,
            icon="mdi:tune",
        )
        for key in (
            "max_heating_output",
            "max_cooling_output",
            *(
                f"fan_{direction}_stage_{stage}"
                for direction in ("supply", "extract")
                for stage in range(1, 5)
            ),
        )
    ),
    SensorEntityDescription(
        key="controller_fan_level",
        translation_key="controller_fan_level",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:fan",
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=key,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            native_unit_of_measurement=PERCENTAGE,
            suggested_display_precision=1,
            icon="mdi:fan",
        )
        for key in (
            "fan_supply_control_percent",
            "fan_extract_control_percent",
        )
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=key,
            entity_category=(
                None if key in AIR_TEMPERATURE_KEYS else EntityCategory.DIAGNOSTIC
            ),
            entity_registry_enabled_default=key in AIR_TEMPERATURE_KEYS,
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
        )
        for key in TEMPERATURE_KEYS
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=key,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            native_unit_of_measurement="rpm",
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=0,
            icon="mdi:engine" if key == "compressor_rpm" else "mdi:fan",
        )
        for key in ("fan_supply_rpm", "fan_extract_rpm", "compressor_rpm")
    ),
    SensorEntityDescription(
        key="compressor_command_percent",
        translation_key="compressor_command_percent",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
        icon="mdi:engine",
    ),
    SensorEntityDescription(
        key="device_date",
        translation_key="device_date",
        device_class=SensorDeviceClass.DATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:calendar",
    ),
    SensorEntityDescription(
        key="device_datetime",
        translation_key="device_datetime",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:calendar-clock",
    ),
    SensorEntityDescription(
        key="device_clock_difference",
        translation_key="device_clock_difference",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:clock-alert-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
    ),
    SensorEntityDescription(
        key="device_clock_check_status",
        translation_key="device_clock_check_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(CLOCK_OBSERVATIONS),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:clock-check-outline",
    ),
    SensorEntityDescription(
        key="device_clock",
        translation_key="device_clock",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:clock-outline",
    ),
    *(
        SensorEntityDescription(
            key=f"raw_{dp:04x}",
            translation_key=f"raw_{dp:04x}",
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            icon="mdi:code-braces",
        )
        for dp in RAW_POINTS
        if f"raw_{dp:04x}" not in RAW_SENSOR_REPLACEMENTS
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=key,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            icon="mdi:code-braces",
        )
        for key in (
            "raw_0208",
            *(
                key
                for points in PANEL_RAW_POINTS.values()
                for key, _ in points.values()
            ),
        )
    ),
    SensorEntityDescription(
        key="room_temperature",
        translation_key="room_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    SensorEntityDescription(
        key="target_temperature",
        translation_key="target_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
    ),
    SensorEntityDescription(
        key="fan_level",
        translation_key="fan_level",
        icon="mdi:fan",
    ),
    SensorEntityDescription(
        key="operating_mode",
        translation_key="operating_mode",
        device_class=SensorDeviceClass.ENUM,
        options=list(MODES.values()),
    ),
    SensorEntityDescription(
        key="filter_days",
        translation_key="filter_days",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        suggested_display_precision=0,
        icon="mdi:air-filter",
    ),
    *(
        SensorEntityDescription(
            key=f"counter_{dp:04x}",
            translation_key=f"counter_{dp:04x}",
            entity_category=EntityCategory.DIAGNOSTIC,
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.HOURS,
            suggested_display_precision=0,
            icon="mdi:counter",
        )
        for dp in (0x02D0, 0x02D1, 0x02D2, 0x02D3, 0x02D4, 0x02D5, 0x02D7, 0x02D9)
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ProxonConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        from .t300_entities import async_setup_t300_sensors

        await async_setup_t300_sensors(hass, entry, async_add_entities)
        return
    await async_setup_rooms(hass, entry, async_add_entities, "sensor")
    runtime = entry.runtime_data
    status_added = False
    status_known = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.unique_id}_{BDE_COMMAND_STATUS.key}"
    )

    @callback
    def add_command_status() -> None:
        # A read-only installation needs no empty status. Keep an unresolved
        # operation visible even if permissions have since been revoked.
        nonlocal status_added
        if not status_added and (
            status_known or runtime.bde_permissions or runtime._bde_session.blocked
        ):
            status_added = True
            async_add_entities([ProxonDiagnosticSensor(entry, BDE_COMMAND_STATUS)])

    add_command_status()
    entry.async_on_unload(runtime.listen_diagnostics(add_command_status))
    async_add_entities(
        [
            *(ProxonSensor(entry, description) for description in DESCRIPTIONS),
            ProxonDiagnosticSensor(
                entry,
                SensorEntityDescription(
                    key="event_capture_status",
                    translation_key="event_capture_status",
                    device_class=SensorDeviceClass.ENUM,
                    options=list(EVENT_STATUSES),
                    entity_category=EntityCategory.DIAGNOSTIC,
                    icon="mdi:record-rec",
                ),
            ),
            ProxonDiagnosticSensor(
                entry,
                SensorEntityDescription(
                    key="capture_status",
                    translation_key="capture_status",
                    device_class=SensorDeviceClass.ENUM,
                    options=list(STATUSES),
                    entity_category=EntityCategory.DIAGNOSTIC,
                    icon="mdi:record-rec",
                ),
            ),
            ProxonDiagnosticSensor(
                entry,
                SensorEntityDescription(
                    key="last_valid_received",
                    translation_key="last_valid_received",
                    device_class=SensorDeviceClass.TIMESTAMP,
                    entity_category=EntityCategory.DIAGNOSTIC,
                    entity_registry_enabled_default=False,
                ),
            ),
        ]
    )


class ProxonSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ProxonConfigEntry, description: SensorEntityDescription):
        self.entity_description = description
        self.runtime = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._sample_stamp = None
        self._received_at = None
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})

    async def async_added_to_hass(self) -> None:
        # The receiver also signals rejected calendar and panel inputs.
        source: str | frozenset[str] | None = self.source_key
        if self.source_key == "target_temperature":
            source = frozenset({self.source_key, BDE_TARGET_KEY})
        elif self.source_key == "operating_mode":
            source = frozenset({self.source_key, "bde_permissions"})
        elif self.entity_description.key.endswith("_control_percent"):
            # A control can start or stop matching when just one stage changes.
            fan = self.source_key.removesuffix("_control")
            source = frozenset(
                {self.source_key, *(f"{fan}_stage_{n}" for n in range(1, 5))}
            )
        elif self.entity_description.key in (
            "device_clock_difference",
            "heat_recovery_estimate",
        ):
            # The comparison can be lost on a receive gap. Heat recovery
            # can become valid just by passing the settling time.
            source = None
        self.async_on_remove(self.runtime.listen(self._update_sample, source=source))
        self._update_sample()

    def _update_sample(self) -> None:
        if self.source_key in RAW_OBSERVATION_SOURCES:
            sample = self.runtime.values.get(self.source_key)
            if sample is not None and sample[1] != self._sample_stamp:
                self._sample_stamp = sample[1]
                self._received_at = (
                    datetime.now(UTC)
                    - timedelta(seconds=max(0, time.monotonic() - sample[1]))
                ).isoformat()
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        if self.entity_description.key == "bde_eco_selection":
            return self.runtime.eco_observable()
        if self.entity_description.key == "fan_level_comparison":
            return self.runtime.fan_comparison() is not None
        if self.entity_description.key in BOOST_KEYS:
            return self.runtime.boost_status() is not None
        if self.entity_description.key == "device_clock_difference":
            return self.native_value is not None
        if self.entity_description.key == "device_clock_check_status":
            # The outcome of a previous observation survives loss of reception.
            return True
        if self.entity_description.key == "bde_operating_display":
            return self.runtime.connected
        if self.entity_description.key.endswith("_control_percent"):
            return self._fan_control_percent() is not None
        return self.runtime.get(self.source_key) is not None

    @property
    def source_key(self) -> str:
        if self.entity_description.key in (
            "device_date",
            "device_clock_difference",
            "device_clock_check_status",
        ):
            return "device_datetime"
        if self.entity_description.key.endswith("_control_percent"):
            return self.entity_description.key.removesuffix("_percent")
        return self.entity_description.key

    @property
    def native_value(self):
        if self.entity_description.key == "bde_eco_selection":
            level = self.runtime.eco_selection()
            return str(level) if level is not None else None
        if self.entity_description.key == "fan_level_comparison":
            comparison = self.runtime.fan_comparison()
            return comparison["status"] if comparison else None
        if field := BOOST_KEYS.get(self.entity_description.key):
            status = self.runtime.boost_status()
            return status[field] if status else None
        if self.entity_description.key == "bde_operating_display":
            return self.runtime.get_bde_operating_display_state()
        if self.entity_description.key.endswith("_control_percent"):
            return self._fan_control_percent()
        if self.entity_description.key == "device_clock_check_status":
            return self.runtime.clock.last_observation["status"]
        reading = self.runtime.get(self.source_key)
        if self.entity_description.key == "device_clock_difference":
            return self.runtime.clock.current_difference if reading else None
        if reading and self.entity_description.key == "device_date":
            return date.fromisoformat(reading.value.split("T", 1)[0])
        return reading.value if reading else None

    def _fan_control_percent(self) -> float | None:
        """Only interpret controls corroborated by a fresh matching curve stage."""
        direction = self.source_key.removeprefix("fan_").removesuffix("_control")
        return self.runtime.fan_control(direction)["matched_percent"]

    @property
    def extra_state_attributes(self):
        if self.entity_description.key == "operating_mode":
            return self.runtime._bde_session.permission_attributes()
        if self.entity_description.key == "target_temperature":
            return self.runtime.target_feedback()
        if self.entity_description.key == "fan_level_comparison":
            comparison = self.runtime.fan_comparison()
            return {k: v for k, v in (comparison or {}).items() if k != "status"}
        if self.entity_description.key == "bde_boost_timer":
            status = self.runtime.boost_status()
            return {k: v for k, v in (status or {}).items() if k != "status"}
        if self.entity_description.key == "device_clock_difference":
            return {"last_comparison": self.runtime.clock.last_comparison}
        if self.entity_description.key == "device_clock_check_status":
            clock = self.runtime.clock
            last = clock.last_comparison or {}
            return {
                "last_attempt_utc": clock.last_observation["checked_at_utc"],
                "last_comparison_utc": last.get("checked_at_utc"),
                "last_device_local": last.get("device_local"),
                "last_device_minus_ha_minutes": last.get("device_minus_ha_minutes"),
                "assumed_timezone": last.get("assumed_timezone"),
            }
        if self.source_key == "controller_fan_level":
            _, basis = self.runtime.controller_fan_level(time.monotonic())
            return {"state_basis": basis} if basis is not None else None
        source = RAW_OBSERVATION_SOURCES.get(self.source_key)
        if source is None:
            return None
        identity, dp, size = source
        attributes = {
            "source_header": identity.hex(),
            "dp_id": f"0x{dp:04X}",
            "payload_length": size,
        }
        if self.runtime.get(self.source_key) is not None:
            attributes["last_valid_update"] = self._received_at
        return attributes


class ProxonDiagnosticSensor(ProxonSensor):
    """Local diagnostics remain readable without fresh telemetry."""

    _attributed = False

    async def async_added_to_hass(self) -> None:
        update = (
            self._write_command_status
            if self.entity_description is BDE_COMMAND_STATUS
            else self.async_write_ha_state
        )
        self.async_on_remove(self.runtime.listen_diagnostics(update))

    @callback
    def _write_command_status(self) -> None:
        # A BDE transaction can outlast HA's entity context lifetime. Attach
        # the caller at publication, and never tag a later passive resolution.
        session = self.runtime._bde_session
        context = session.command_context
        if context is not None:
            self.async_set_context(context)
        elif self._attributed:
            self.async_set_context(Context())
        self._attributed = context is not None
        if context is not None and session.pending is None:
            # HA retains the previous context for identical states. A repeated
            # refusal or no-op is still a new result for the calling automation.
            self._attr_force_update = True
            try:
                self.async_write_ha_state()
            finally:
                self._attr_force_update = False
        else:
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self):
        if self.entity_description is BDE_COMMAND_STATUS:
            return self.runtime._bde_session.command_status()[0]
        if self.entity_description.key == "event_capture_status":
            return self.runtime.event_capture.status
        if self.entity_description.key == "capture_status":
            return self.runtime.capture.reason
        return self.runtime.last_valid_received

    @property
    def extra_state_attributes(self):
        if self.entity_description is BDE_COMMAND_STATUS:
            return self.runtime._bde_session.command_attributes()
        if self.entity_description.key == "event_capture_status":
            return self.runtime.event_capture.summary()
        if self.entity_description.key == "capture_status":
            return self.runtime.capture.summary()
        return None
