"""Capability-gated native T300 controls; no setup, transport or clock timers.

The coordinator owns validation, serialization and confirmed readback. These
entities delegate explicit user actions only and never update a value optimistically.
"""

import math
from datetime import datetime
from typing import Any

from homeassistant.components.datetime import DateTimeEntity, DateTimeEntityDescription
from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory, EntityDescription
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, T300_BLOCK_CONTROLS, T300_READ_ESPHOME_COMBINED
from .device_number import DeviceNumber
from .t300_commands import CommandRejected, CommandUnconfirmed
from .t300_entities import T300ConfigEntry, T300Entity
from .t300_services import control_error_key
from .t300_settings import SETTINGS
from .t300_write_plan import WriteRange

SWITCH_DESCRIPTION = SwitchEntityDescription(
    key="legionella_config",
    translation_key="t300_legionella_config",
    entity_category=EntityCategory.CONFIG,
    icon="mdi:bacteria-outline",
)
EXTRA_SWITCHES = tuple(
    SwitchEntityDescription(
        key=key,
        translation_key=f"t300_{key}",
        entity_category=EntityCategory.CONFIG,
        icon=icon,
    )
    for key, icon in (
        ("operation_enabled", "mdi:power"),
        ("boost_configured", "mdi:rocket-launch-outline"),
        ("pv_priority_configured", "mdi:solar-power"),
    )
)
NUMBER_DESCRIPTION = NumberEntityDescription(
    key="target_temperature",
    translation_key="t300_target_temperature",
    entity_category=EntityCategory.CONFIG,
    device_class=NumberDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    mode=NumberMode.BOX,
)
EXTRA_NUMBERS = (
    NumberEntityDescription(
        key="heat_rod_target",
        translation_key="t300_heat_rod_target",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        mode=NumberMode.BOX,
    ),
    NumberEntityDescription(
        key="display_standby",
        translation_key="t300_display_standby",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        mode=NumberMode.BOX,
    ),
)
COMBINED_ONLY = frozenset(item.key for item in (*EXTRA_SWITCHES, *EXTRA_NUMBERS))
DATETIME_DESCRIPTION = DateTimeEntityDescription(
    key="device_datetime",
    translation_key="t300_device_datetime",
    entity_category=EntityCategory.CONFIG,
    icon="mdi:calendar-clock",
)


def _offered(coordinator, capability: str) -> bool:
    capabilities = getattr(coordinator, "control_capabilities", None)
    if not isinstance(capabilities, frozenset) or capability not in capabilities:
        return False
    if getattr(coordinator, "strategy", None) == T300_READ_ESPHOME_COMBINED:
        return capability in SETTINGS
    return capability not in COMBINED_ONLY


def _write_range(coordinator) -> WriteRange | None:
    commands = getattr(coordinator, "commands", None)
    limits = getattr(getattr(commands, "policy", None), "temperature_range", None)
    return limits if isinstance(limits, WriteRange) else None


async def async_setup_t300_switches(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add only switches explicitly offered by this profile."""
    entities: list[T300SettingSwitch] = []
    if _offered(entry.runtime_data, SWITCH_DESCRIPTION.key):
        entities.append(T300LegionellaSwitch(entry))
    entities.extend(
        T300SettingSwitch(entry, item)
        for item in EXTRA_SWITCHES
        if _offered(entry.runtime_data, item.key)
    )
    if entities:
        async_add_entities(entities)


async def async_setup_t300_numbers(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Require sourced write limits, never infer them from read plausibility."""
    entities: list[NumberEntity] = []
    if (
        _offered(entry.runtime_data, NUMBER_DESCRIPTION.key)
        and _write_range(entry.runtime_data) is not None
    ):
        entities.append(T300TargetTemperatureNumber(entry))
    entities.extend(
        T300SettingNumber(entry, item)
        for item in EXTRA_NUMBERS
        if _offered(entry.runtime_data, item.key)
    )
    if entities:
        async_add_entities(entities)


async def async_setup_t300_datetimes(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Clock procedure is unverified; normal runtimes offer no such capability."""
    if _offered(entry.runtime_data, DATETIME_DESCRIPTION.key):
        async_add_entities([T300DeviceDateTime(entry)])


class T300Control(T300Entity):
    """Share the existing T300 device and gate every action on current policy."""

    _invalid_number_key = "t300_invalid_control_value"

    def __init__(self, entry: T300ConfigEntry, description: EntityDescription) -> None:
        super().__init__(entry, description)
        self._retired = False
        # Keep D04 and Menu B registry IDs, distinguish new controls from sensors.
        if description.key in COMBINED_ONLY:
            self._attr_unique_id += "_control"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._retired = False
        key = self.entity_description.key
        if key in SETTINGS:
            unbind = self.coordinator.commands.bind_control(key, self._current)

            @callback
            def retire() -> None:
                self._retired = True
                unbind()

            self.async_on_remove(retire)

    def _current(self) -> bool:
        """Check the registry even before HA delivers the removal event."""
        if self._retired or not self.enabled:
            return False
        if self.registry_entry is None:
            return True
        entry = er.async_get(self.hass).async_get(self.entity_id)
        return (
            entry is not None
            and entry.id == self.registry_entry.id
            and not entry.disabled
        )

    @property
    def _value(self) -> Any:
        key = self.entity_description.key
        if key in SETTINGS and (
            key != SWITCH_DESCRIPTION.key
            or getattr(self.coordinator, "strategy", None) == T300_READ_ESPHOME_COMBINED
        ):
            values = getattr(self.coordinator, "reported_values", self.coordinator.data)
            return (values or {}).get(SETTINGS[key].data_key)
        state = getattr(self.coordinator, "control_state", None)
        return state.get(key) if isinstance(state, dict) else None

    @property
    def available(self) -> bool:
        capability = self.entity_description.key
        commands = getattr(self.coordinator, "commands", None)
        policy = getattr(commands, "policy", None)
        allowed = getattr(policy, "allowed_capabilities", None)
        port = getattr(commands, "port", None)
        data = self.coordinator.data or {}
        strategy = getattr(self.coordinator, "strategy", None)
        block_control = (
            strategy == T300_READ_ESPHOME_COMBINED
            or T300_BLOCK_CONTROLS.get(strategy) == capability
        )
        return (
            self._current()
            and super().available
            and _offered(self.coordinator, capability)
            and getattr(self.coordinator, "closing", True) is False
            and getattr(policy, "enabled", False) is True
            and isinstance(allowed, frozenset)
            and capability in allowed
            and getattr(commands, "inhibited", True) is False
            and getattr(port, "connected", True) is True
            and not getattr(
                getattr(self.coordinator, "_read_recovery", None), "pending", False
            )
            and not getattr(
                getattr(self.coordinator, "_read_recovery", None), "in_progress", False
            )
            and getattr(port, "single_frame_writes_verified", False) is True
            and callable(getattr(port, "write_register_once", None))
            and data.get("software") == "0038"
            # Block profiles read F17 only as part of the command.
            and (
                not self.coordinator.reference_stopped
                if block_control
                else data.get("modbus_write_enabled") is True
            )
            and not getattr(
                getattr(self.coordinator, "acquisition", None), "recording", False
            )
        )

    async def _async_command(self, method: str, *args: Any) -> None:
        # A registry service may race a revocation after rendering the control.
        # Runtime methods recheck under the existing owner's operation lock.
        if not self.available:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=control_error_key(self.coordinator),
            )
        try:
            await getattr(self.coordinator, method)(*args)
        except CommandRejected as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=control_error_key(self.coordinator, err),
            ) from None
        except CommandUnconfirmed as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=control_error_key(self.coordinator, err),
            ) from None
        except ValueError:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_invalid_control_value"
            ) from None
        except Exception:
            # Never publish transport addresses, raw words or exception messages.
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="t300_control_failed"
            ) from None
        finally:
            # A failed preflight or a missing echo can disable all seven
            # controls. Notify them from cache, without a new Modbus request.
            if not self.coordinator.closing and not self.available:
                if (
                    getattr(self.coordinator, "strategy", None)
                    == T300_READ_ESPHOME_COMBINED
                ):
                    self.coordinator.async_update_listeners()
                elif self.hass and self._current():
                    self.async_write_ha_state()


class T300SettingSwitch(T300Control, SwitchEntity):
    """Expose the reported setting, not a relay or cycle completion."""

    entity_description: SwitchEntityDescription

    @property
    def available(self) -> bool:
        return super().available and type(self._value) is bool

    @property
    def is_on(self) -> bool | None:
        value = self._value
        return value if type(value) is bool else None

    async def _async_set(self, desired: bool) -> None:
        await self._async_command(
            "async_set_setting", self.entity_description.key, desired
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)


class T300LegionellaSwitch(T300SettingSwitch):
    """Keep the original D04 identity and command in both profiles."""

    def __init__(self, entry: T300ConfigEntry) -> None:
        super().__init__(entry, SWITCH_DESCRIPTION)

    async def _async_set(self, desired: bool) -> None:
        await self._async_command("async_set_legionella", desired)


class T300TargetTemperatureNumber(T300Control, DeviceNumber):
    """Native Celsius target with an explicitly approved runtime range."""

    entity_description: NumberEntityDescription

    def __init__(self, entry: T300ConfigEntry) -> None:
        limits = _write_range(entry.runtime_data)
        if limits is None:
            raise ValueError("missing_explicit_write_range")
        # Retain explicit metadata if later revoked; the entity is unavailable.
        self._initial_range = limits
        super().__init__(entry, NUMBER_DESCRIPTION)

    @property
    def available(self) -> bool:
        limits = _write_range(self.coordinator)
        if not super().available or limits is None or self.native_value is None:
            return False
        try:
            limits.raw_value(self.native_value)
        except ValueError:
            return False
        return True

    @property
    def native_value(self) -> float | None:
        value = self._value
        return (
            float(value)
            if type(value) in (int, float) and math.isfinite(value)
            else None
        )

    @property
    def native_min_value(self) -> float:
        return float((_write_range(self.coordinator) or self._initial_range).minimum)

    @property
    def native_max_value(self) -> float:
        return float((_write_range(self.coordinator) or self._initial_range).maximum)

    @property
    def native_step(self) -> float:
        return float((_write_range(self.coordinator) or self._initial_range).step)

    async def async_set_native_value(self, value: float) -> None:
        limits = _write_range(self.coordinator)
        if limits is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=control_error_key(self.coordinator),
            )
        try:
            limits.raw_value(value)
        except ValueError:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_invalid_control_value"
            ) from None
        await self._async_command("async_set_target_temperature", float(value))


class T300SettingNumber(T300Control, DeviceNumber):
    """Use the same D01 and D03 units and exact write grid as the command."""

    entity_description: NumberEntityDescription

    def __init__(
        self, entry: T300ConfigEntry, description: NumberEntityDescription
    ) -> None:
        super().__init__(entry, description)
        setting = self._setting = SETTINGS[description.key]
        self._attr_native_min_value = setting.minimum / setting.scale
        self._attr_native_max_value = setting.maximum / setting.scale
        self._attr_native_step = setting.step / setting.scale

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        value = self._value
        try:
            self._setting.encode(value)
        except ValueError:
            return None
        return value

    async def async_set_native_value(self, value: float) -> None:
        try:
            self._setting.encode(value)
        except ValueError:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_invalid_control_value"
            ) from None
        await self._async_command(
            "async_set_setting", self.entity_description.key, value
        )


class T300DeviceDateTime(T300Control, DateTimeEntity):
    """An explicit aware device-calendar action, without automatic alignment."""

    entity_description: DateTimeEntityDescription

    def __init__(self, entry: T300ConfigEntry) -> None:
        super().__init__(entry, DATETIME_DESCRIPTION)

    @property
    def native_value(self) -> datetime | None:
        value = self._value
        return (
            value
            if isinstance(value, datetime) and value.utcoffset() is not None
            else None
        )

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    async def async_set_value(self, value: datetime) -> None:
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_invalid_control_value"
            )
        # Fold/gap, format and device-clock procedure checks belong to runtime.
        await self._async_command("async_set_device_datetime", value)
