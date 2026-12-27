"""Optional T3 comparison using cached HA states and passive HESP reception."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State, callback, valid_entity_id
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from . import ProxonConfigEntry
from .const import CONF_OUTDOOR_TEMPERATURE_SENSOR, DOMAIN
from .outdoor_check import OutdoorCheck

_UNITS = (UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT)
_MAX_AGE = timedelta(hours=1)


def resolve_reference(hass: HomeAssistant, reference: str | None) -> str | None:
    """Follow registry renames. Never substitute a reused ID for a lost UUID."""
    if not isinstance(reference, str) or not reference:
        return None
    if item := er.async_get(hass).async_get(reference):
        return item.entity_id
    return reference if valid_entity_id(reference) else None


def valid_reference(hass: HomeAssistant, reference: str) -> bool:
    """Allow temporarily missing readings when the registry confirms the type."""
    entity_id = resolve_reference(hass, reference)
    if not entity_id or not entity_id.startswith("sensor."):
        return False
    item = er.async_get(hass).async_get(entity_id)
    if item and (item.disabled or item.platform == DOMAIN):
        return False
    state = hass.states.get(entity_id)
    attrs = state.attributes if state else {}
    device_class = attrs.get(ATTR_DEVICE_CLASS) or (
        item and (item.device_class or item.original_device_class)
    )
    unit = attrs.get(ATTR_UNIT_OF_MEASUREMENT) or (item and item.unit_of_measurement)
    return device_class == SensorDeviceClass.TEMPERATURE and unit in _UNITS


def _reference_celsius(state: State | None, now: datetime) -> float | None:
    if (
        state is None
        or state.attributes.get("restored")
        or not timedelta(0) <= now - state.last_reported < _MAX_AGE
        or state.attributes.get(ATTR_DEVICE_CLASS) != SensorDeviceClass.TEMPERATURE
        or (unit := state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)) not in _UNITS
    ):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    celsius = TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)
    # Bound implausible inputs (including NaN and infinity) before averaging.
    return celsius if -100 <= celsius <= 100 else None


@dataclass(frozen=True)
class _History(ExtraStoredData):
    binding: str
    hours: list

    def as_dict(self) -> dict:
        return {"v": 1, "binding": self.binding, "hours": self.hours}


class OutdoorDeviation(BinarySensorEntity, RestoreEntity):
    """Report only a comparison, never a replacement value or a device fault."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description = BinarySensorEntityDescription(
        key="outdoor_temperature_deviation",
        translation_key="outdoor_temperature_deviation",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    )
    _attr_available = False

    def __init__(self, entry: ProxonConfigEntry) -> None:
        self._entry = entry
        self._runtime = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_{self.entity_description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})
        self._check = OutdoorCheck()
        self._binding = ""
        self._source: str | None = None
        self._unsubscribe = None
        self._attr_extra_state_attributes = {}

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        return _History(self._binding, self._check.snapshot())

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._bind()
        if saved := await self.async_get_last_extra_data():
            data = saved.as_dict()
            if (
                isinstance(data, dict)
                and data.get("v") == 1
                and data.get("binding") == self._binding
            ):
                self._check.restore(data.get("hours"), dt_util.now())
        self.async_on_remove(self._unbind)
        self.async_on_remove(self._runtime.listen(self._refresh))
        # Also receives in-place option changes and five-second expiry ticks.
        self.async_on_remove(self._runtime.listen_diagnostics(self._rebind))
        self.async_on_remove(
            self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._rebind)
        )
        self._refresh()

    @callback
    def _unbind(self) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None

    @callback
    def _rebind(self, _event=None) -> None:
        self._bind()
        self._refresh()

    def _bind(self) -> None:
        reference = self._entry.options.get(CONF_OUTDOOR_TEMPERATURE_SENSOR)
        identity = (
            self._entry.entry_id,
            self._runtime.host,
            self._runtime.port,
            reference,
            self.hass.config.time_zone,
        )
        binding = sha256(repr(identity).encode()).hexdigest()
        if binding != self._binding:
            self._binding = binding
            self._check = OutdoorCheck()
        source = resolve_reference(self.hass, reference)
        if source != self._source:
            self._unbind()
            self._source = source
            if source:
                self._unsubscribe = async_track_state_change_event(
                    self.hass, source, self._refresh
                )

    def _compare(self, now: datetime) -> tuple[str | None, float | None]:
        if not self._entry.options.get(CONF_OUTDOOR_TEMPERATURE_SENSOR):
            return "no_reference", None
        if not self._runtime.connected:
            return "gateway_unavailable", None
        rpm = self._runtime.validated_input("fan_supply_rpm")
        if rpm is None or rpm.value <= 0:
            return "airflow_unavailable", None
        fresh = self._runtime.validated_input("temperature_fresh")
        if fresh is None:
            return "fresh_air_unavailable", None
        if self._source and valid_reference(self.hass, self._source):
            reference = _reference_celsius(self.hass.states.get(self._source), now)
            if reference is not None:
                return None, fresh.value - reference
        return "reference_unavailable", None

    @callback
    def _refresh(self, _event=None) -> None:
        now = dt_util.now()
        unavailable, difference = self._compare(now)
        self._check.observe(now, difference)
        reason = unavailable or self._check.reason
        attrs = {
            "reason": reason,
            "reference_entity_id": self._source,
            **self._check.statistics,
        }
        if attrs == self._attr_extra_state_attributes:
            return
        self._attr_available = unavailable is None
        self._attr_is_on = (
            None if unavailable or reason == "collecting" else reason != "normal"
        )
        self._attr_extra_state_attributes = attrs
        self.async_write_ha_state()
