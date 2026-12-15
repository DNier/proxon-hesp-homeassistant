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
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, T300_BLOCK_CONTROLS
from .t300_commands import CommandRejected, CommandUnconfirmed
from .t300_entities import T300ConfigEntry, T300Entity
from .t300_services import control_error_key
from .t300_write_plan import WriteRange

SWITCH_DESCRIPTION = SwitchEntityDescription(
    key="legionella_config",
    translation_key="t300_legionella_config",
    entity_category=EntityCategory.CONFIG,
    icon="mdi:bacteria-outline",
)
NUMBER_DESCRIPTION = NumberEntityDescription(
    key="target_temperature",
    translation_key="t300_target_temperature",
    entity_category=EntityCategory.CONFIG,
    device_class=NumberDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    mode=NumberMode.BOX,
)
DATETIME_DESCRIPTION = DateTimeEntityDescription(
    key="device_datetime",
    translation_key="t300_device_datetime",
    entity_category=EntityCategory.CONFIG,
    icon="mdi:calendar-clock",
)


def _offered(coordinator, capability: str) -> bool:
    capabilities = getattr(coordinator, "control_capabilities", None)
    return isinstance(capabilities, frozenset) and capability in capabilities


def _write_range(coordinator) -> WriteRange | None:
    commands = getattr(coordinator, "commands", None)
    limits = getattr(getattr(commands, "policy", None), "temperature_range", None)
    return limits if isinstance(limits, WriteRange) else None


async def async_setup_t300_switches(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add only an explicitly offered configured-D04 control."""
    if _offered(entry.runtime_data, SWITCH_DESCRIPTION.key):
        async_add_entities([T300LegionellaSwitch(entry)])


async def async_setup_t300_numbers(
    hass: HomeAssistant,
    entry: T300ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Require sourced write limits, never infer them from read plausibility."""
    if (
        _offered(entry.runtime_data, NUMBER_DESCRIPTION.key)
        and _write_range(entry.runtime_data) is not None
    ):
        async_add_entities([T300TargetTemperatureNumber(entry)])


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

    @property
    def _value(self) -> Any:
        if self.entity_description.key == "target_temperature":
            return (self.coordinator.data or {}).get("target_temperature")
        state = getattr(self.coordinator, "control_state", None)
        return (
            state.get(self.entity_description.key) if isinstance(state, dict) else None
        )

    @property
    def available(self) -> bool:
        capability = self.entity_description.key
        commands = getattr(self.coordinator, "commands", None)
        policy = getattr(commands, "policy", None)
        allowed = getattr(policy, "allowed_capabilities", None)
        port = getattr(commands, "port", None)
        data = self.coordinator.data or {}
        return (
            super().available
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
                data.get("modbus_write_enabled") is True
                or (
                    T300_BLOCK_CONTROLS.get(getattr(self.coordinator, "strategy", None))
                    == capability
                    and not self.coordinator.reference_stopped
                )
            )
            and not getattr(
                getattr(self.coordinator, "acquisition", None), "recording", False
            )
        )

    async def _async_command(self, method: str, value: Any) -> None:
        # A registry service may race a revocation after rendering the control.
        # Runtime methods recheck under the existing owner's operation lock.
        if not self.available:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=control_error_key(self.coordinator),
            )
        try:
            await getattr(self.coordinator, method)(value)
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
            # A missing echo can inhibit the control until reconciliation.
            # Reflect that immediately without initiating a refresh.
            if self.hass and not self.available and not self.coordinator.closing:
                self.async_write_ha_state()


class T300LegionellaSwitch(T300Control, SwitchEntity):
    """The configured D04 flag, without a hygiene-cycle success claim."""

    entity_description: SwitchEntityDescription

    def __init__(self, entry: T300ConfigEntry) -> None:
        super().__init__(entry, SWITCH_DESCRIPTION)

    @property
    def available(self) -> bool:
        return super().available and type(self._value) is bool

    @property
    def is_on(self) -> bool | None:
        value = self._value
        return value if type(value) is bool else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_command("async_set_legionella", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_command("async_set_legionella", False)


class T300TargetTemperatureNumber(T300Control, NumberEntity):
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
