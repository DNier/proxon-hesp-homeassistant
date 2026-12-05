"""Diagnostics include raw payloads only after manual or automatic capture opt-in."""

from homeassistant.core import HomeAssistant

from . import ProxonConfigEntry
from .const import CONF_PROFILE, PROFILE_T300


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ProxonConfigEntry
) -> dict:
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        coordinator = entry.runtime_data
        return {
            "profile": PROFILE_T300,
            "read_only": True,
            "last_update_success": coordinator.last_update_success,
            "values": coordinator.data,
            "last_poll": getattr(coordinator, "last_poll", {}),
            "acquisition": (
                coordinator.acquisition.summary()
                if hasattr(coordinator, "acquisition")
                else None
            ),
        }
    return {
        "profile": entry.data[CONF_PROFILE],
        **entry.runtime_data.diagnostics(),
    }
