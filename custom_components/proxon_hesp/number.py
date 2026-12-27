"""Expose the opt-in P2 room target or the selected T300 number controls."""

from homeassistant.components.number import NumberDeviceClass, NumberMode
from homeassistant.const import UnitOfTemperature

from .bde_controls import BdeControl, setup_bde_controls
from .const import CONF_PROFILE, PROFILE, PROFILE_T300
from .device_number import DeviceNumber


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        from .t300_controls import async_setup_t300_numbers

        await async_setup_t300_numbers(hass, entry, async_add_entities)
    elif entry.data.get(CONF_PROFILE) == PROFILE:
        setup_bde_controls(entry, async_add_entities, {"target": BdeRoomTarget})


class BdeRoomTarget(BdeControl, DeviceNumber):
    """Central room setpoint in Comfort, limited to verified settings."""

    _invalid_number_key = "bde_control_invalid"
    _attr_native_min_value = 20.5
    _attr_native_max_value = 21.0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:thermostat"

    @property
    def native_value(self):
        return self._current_value()

    async def async_set_native_value(self, value: float) -> None:
        if type(value) is not float or value not in (20.5, 21.0):
            raise self._invalid_value()
        await self._async_command(value)
