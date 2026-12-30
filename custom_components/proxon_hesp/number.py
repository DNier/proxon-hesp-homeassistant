"""Expose the supported numbers of the configured device."""

from homeassistant.components.number import NumberDeviceClass, NumberMode
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.helpers.event import async_track_entity_registry_updated_event

from .bde_controls import BdeControl, setup_bde_controls
from .const import CONF_PROFILE, PROFILE, PROFILE_T300
from .device_number import DeviceNumber
from .hesp import bde_preset
from .hesp.decoder import BDE_TARGETS


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        from .t300_controls import async_setup_t300_numbers

        await async_setup_t300_numbers(hass, entry, async_add_entities)
    elif entry.data.get(CONF_PROFILE) == PROFILE:
        setup_bde_controls(
            entry,
            async_add_entities,
            {"target": BdeRoomTarget, "duration": BdeBoostPreset},
        )


class BdeBoostPreset(BdeControl, DeviceNumber):
    """Saved Comfort duration under the intensive ventilation permission.

    The receiver supplies a qualified, fresh preset and publishes changes.
    No optimistic state and no implicit start or stop of ventilation.
    """

    _invalid_number_key = "bde_control_invalid"

    _attr_native_min_value = bde_preset.MINUTES.start
    _attr_native_max_value = bde_preset.MINUTES[-1]
    _attr_native_step = bde_preset.MINUTES.step
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:timer-outline"

    @property
    def native_value(self) -> int | None:
        return self._current_value()

    async def async_set_native_value(self, value: float) -> None:
        if type(value) not in (int, float) or value not in bde_preset.MINUTES:
            raise self._invalid_value()
        await self._async_command(int(value))


class BdeRoomTarget(BdeControl, DeviceNumber):
    """Central setpoint for the active panel mode."""

    _invalid_number_key = "bde_control_invalid"
    _attr_native_min_value = BDE_TARGETS[0]
    _attr_native_max_value = BDE_TARGETS[-1]
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:thermostat"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_entity_registry_updated_event(
                self.hass, self.entity_id, self._runtime._bde_session.target_updated
            )
        )

    @property
    def extra_state_attributes(self):
        return {**super().extra_state_attributes, **self._runtime.target_feedback()}

    @property
    def native_value(self):
        return self._current_value()

    async def async_set_native_value(self, value: float) -> None:
        if type(value) is not float or value not in BDE_TARGETS:
            raise self._invalid_value()
        await self._async_command(value)
