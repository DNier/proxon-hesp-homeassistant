"""Expose HESP clock sync, P2 boost or the selected T300 switches."""

import logging
from datetime import date, datetime, timedelta

from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .bde_controls import (
    BdeControl,
    boost_feedback,
    setup_bde_controls,
)
from .const import (
    CONF_AUTO_CLOCK_SYNC,
    CONF_PROFILE,
    CONF_RECONNECT_CLOCK_SYNC,
    DOMAIN,
    PROFILE,
    PROFILE_T300,
)

_LOGGER = logging.getLogger(__name__)
_CHECK_HOUR = 4
_CHECK_MINUTE = 15
_CLOCK_TOLERANCE = timedelta(minutes=2)


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        from .t300_controls import async_setup_t300_switches

        await async_setup_t300_switches(hass, entry, async_add_entities)
        return
    async_add_entities(
        [AutomaticClockSyncSwitch(entry), ReconnectClockSyncSwitch(entry)]
    )
    if entry.data.get(CONF_PROFILE) == PROFILE:
        setup_bde_controls(
            entry,
            async_add_entities,
            {
                "boost": BdeBoost,
                "ptc": BdeHeatPermission,
                "cooling": BdeCoolingPermission,
            },
        )


class BdeBoost(BdeControl, SwitchEntity):
    """Comfort boost with the duration already set on the BDE."""

    _attr_icon = "mdi:fan-plus"

    @property
    def is_on(self):
        return self._current_value()

    @property
    def extra_state_attributes(self):
        """Share the existing countdown, even when the timer sensors are disabled."""
        return {
            **super().extra_state_attributes,
            **boost_feedback(self._runtime, self.is_on),
        }

    async def async_turn_on(self, **kwargs):
        await self._async_command(True)

    async def async_turn_off(self, **kwargs):
        await self._async_command(False)


class BdeHeatPermission(BdeControl, SwitchEntity):
    """Offer explicit Yes and No even when the last direct pair has expired."""

    _attr_icon = "mdi:radiator"
    _attr_assumed_state = True

    @property
    def available(self):
        return super().available or self._command_type() is not None

    @property
    def is_on(self):
        return self._current_value()

    async def async_turn_on(self, **kwargs):
        await self._async_command(True)

    async def async_turn_off(self, **kwargs):
        await self._async_command(False)

    async def async_toggle(self, **kwargs):
        raise self._invalid_value()


class BdeCoolingPermission(BdeHeatPermission):
    """Allow active cooling only while an applicable menu has current evidence."""

    _attr_icon = "mdi:snowflake"

    @property
    def available(self):
        return self._current_value() is not None


class AutomaticClockSyncSwitch(SwitchEntity):
    """Store the device's opt-in independently of its connection state."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "auto_clock_sync"
    _attr_icon = "mdi:clock-check-outline"

    def __init__(self, entry):
        self._entry = entry
        self._runtime = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_auto_clock_sync"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})
        self._enabled_after: datetime | None = None
        self._last_attempt: date | None = None

    async def async_added_to_hass(self):
        self._enabled_after = dt_util.utcnow()
        self.async_on_remove(
            self._runtime.listen_diagnostics(self.async_write_ha_state)
        )
        self.async_on_remove(
            async_track_time_change(
                self.hass,
                self._async_check,
                hour=_CHECK_HOUR,
                minute=_CHECK_MINUTE,
                second=0,
            )
        )

    async def async_will_remove_from_hass(self):
        self._enabled_after = None

    @property
    def available(self):
        return self._runtime.clock.control_available

    @property
    def is_on(self) -> bool:
        return self._entry.options.get(CONF_AUTO_CLOCK_SYNC) is True

    async def async_turn_on(self, **kwargs):
        if self.is_on:
            return
        self._runtime.clock.require_trigger("initial", self)
        enabled_at = dt_util.utcnow()
        self._enabled_after = enabled_at
        self._set_enabled(True)
        if self._fresh_calendar() is None:
            _LOGGER.warning(
                "Initial clock correction skipped: no fresh device calendar"
            )
            return
        await self._async_align(dt_util.as_local(enabled_at).date(), "initial")

    async def async_turn_off(self, **kwargs):
        if self.is_on:
            self._runtime.clock.require_trigger("initial", self)
            self._set_enabled(False)

    def _set_enabled(self, enabled: bool) -> None:
        self.hass.config_entries.async_update_entry(
            self._entry, options={**self._entry.options, CONF_AUTO_CLOCK_SYNC: enabled}
        )
        self.async_write_ha_state()

    def _fresh_calendar(self) -> datetime | None:
        # A newer invalid calendar telegram cannot authorize a write with old data.
        reading = self._runtime.get("device_datetime")
        if (
            not self._runtime.decoder.last_calendar_valid
            or reading is None
            or not isinstance(reading.value, str)
        ):
            return None
        return datetime.fromisoformat(reading.value)

    async def _async_check(self, local: datetime) -> None:
        if (
            not self.is_on
            or self._enabled_after is None
            or self._last_attempt == local.date()
            or (local.hour, local.minute) != (_CHECK_HOUR, _CHECK_MINUTE)
        ):
            return
        scheduled = local.replace(second=0, microsecond=0)
        if self._enabled_after >= dt_util.as_utc(scheduled):
            return

        previous = local - timedelta(days=1)
        current_offset = local.utcoffset()
        previous_offset = previous.utcoffset()
        if (
            current_offset is None
            or previous_offset is None
            or current_offset == previous_offset
            or local.dst() == previous.dst()
            or local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset()
        ):
            return
        shift = current_offset - previous_offset

        calendar = self._fresh_calendar()
        if calendar is None:
            return
        lag = local.replace(tzinfo=None) - calendar
        if abs(lag - shift) > _CLOCK_TOLERANCE:
            return

        await self._async_align(local.date(), "dst")

    async def _async_align(self, day: date, source: str) -> None:
        try:
            if source == "dst":
                self._runtime.clock.require_trigger(source, self)
            self._last_attempt = day
            await self._runtime.sync_clock(source=source)
        except HomeAssistantError as err:
            _LOGGER.warning("Automatic device time correction failed: %s", err)


class ReconnectClockSyncSwitch(SwitchEntity):
    """Observe future gaps only. Changing the option never sends a frame."""

    # Existing switch.turn_on actions targeting "all" must not opt in on upgrade.
    _attr_entity_registry_enabled_default = False
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = CONF_RECONNECT_CLOCK_SYNC
    _attr_icon = "mdi:clock-sync-outline"

    def __init__(self, entry):
        self._entry = entry
        self._clock = entry.runtime_data.clock
        self._attr_unique_id = f"{entry.unique_id}_{CONF_RECONNECT_CLOCK_SYNC}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})

    async def async_added_to_hass(self):
        self.async_on_remove(self._entry.runtime_data.listen_diagnostics(self._refresh))
        self._clock.arm(self.available and self.is_on)

    @property
    def available(self):
        return self._clock.control_available

    def _refresh(self):
        self._clock.arm(self.available and self.is_on)
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self):
        self._clock.arm(False)

    @property
    def is_on(self) -> bool:
        return self._entry.options.get(CONF_RECONNECT_CLOCK_SYNC) is True

    def _set(self, enabled):
        if self.is_on is enabled:
            return
        self._clock.require_trigger("reconnect", self)
        self.hass.config_entries.async_update_entry(
            self._entry,
            options={**self._entry.options, CONF_RECONNECT_CLOCK_SYNC: enabled},
        )
        self._clock.arm(enabled)
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs):
        self._set(True)

    async def async_turn_off(self, **kwargs):
        self._set(False)
