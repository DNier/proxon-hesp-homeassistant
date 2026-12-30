"""Explicit P2 mode and fixed Eco stage selections."""

from homeassistant.components.select import SelectEntity

from .bde_controls import BdeControl, setup_bde_controls
from .const import CONF_PROFILE, PROFILE
from .hesp.decoder import ECO_LEVELS, MODES


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get(CONF_PROFILE) == PROFILE:
        setup_bde_controls(
            entry, async_add_entities, {"mode": BdeMode, "eco_level": BdeEcoLevel}
        )


class BdeMode(BdeControl, SelectEntity):
    """Change mode without implicitly changing either stored permission."""

    _attr_options = list(MODES.values())
    _attr_icon = "mdi:tune-variant"

    @property
    def current_option(self):
        return self._current_value()

    async def async_select_option(self, option: str) -> None:
        if type(option) is not str or option not in self.options:
            raise self._invalid_value()
        await self._async_command(option)


class BdeEcoLevel(BdeControl, SelectEntity):
    """Operate on demand, with an independent indication of the saved choice."""

    _attr_options = [str(level) for level in ECO_LEVELS]
    _attr_icon = "mdi:fan"

    @property
    def current_option(self):
        # HA derives relative commands from this value. An unknown option
        # would wrap at the end of the range even when cycling is disabled.
        value = self._current_value()
        return str(value) if value is not None else None

    @property
    def extra_state_attributes(self):
        if self.available:
            comparison = self._runtime.fan_comparison() or {}
            return {
                **super().extra_state_attributes,
                "stored_level": self._runtime.eco_selection(),
                "controller_level": comparison.get("controller_level"),
            }
        return None

    async def async_select_option(self, option: str) -> None:
        if type(option) is not str or option not in self.options:
            raise self._invalid_value()
        await self._async_command(int(option))
