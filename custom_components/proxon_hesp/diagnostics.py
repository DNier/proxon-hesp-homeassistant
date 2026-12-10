"""Diagnostics include raw payloads only after manual or automatic capture opt-in."""

from dataclasses import asdict

from homeassistant.core import HomeAssistant

from . import ProxonConfigEntry
from .const import CONF_PROFILE, PROFILE_T300


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ProxonConfigEntry
) -> dict:
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None:
            return {
                "profile": PROFILE_T300,
                "runtime_available": False,
                "entry_state": entry.state.value,
                "read_only": None,
                "last_update_success": None,
                "read_diagnostics": None,
                "diagnostic_limit": "first_refresh_cause_unavailable_without_runtime",
            }
        result = {
            "profile": PROFILE_T300,
            "read_only": True,
            "last_update_success": coordinator.last_update_success,
            "values": coordinator.data,
            "last_poll": getattr(coordinator, "last_poll", {}),
            "read_diagnostics": getattr(coordinator, "read_diagnostics", None),
            "acquisition": (
                coordinator.acquisition.summary()
                if hasattr(coordinator, "acquisition")
                else None
            ),
        }
        commands = getattr(coordinator, "commands", None)
        if commands is not None:
            guard = commands.write_guard
            result["read_only"] = not commands.policy.enabled
            result["controls"] = {
                "enabled": commands.policy.enabled,
                "allowed_capabilities": sorted(commands.policy.allowed_capabilities),
                "inhibited": commands.inhibited,
                "guard_ready": guard is not None and guard.ready,
                "pending": guard.pending if guard is not None else None,
                "last_result": (
                    asdict(commands.last_result) if commands.last_result else None
                ),
                "transport_state": getattr(coordinator.unit, "state", None),
                "transport_connected": coordinator.unit.connected,
                "runtime_proof": getattr(coordinator.unit, "runtime_proof", None),
                "clock_qualification_state": coordinator.control_state.get(
                    "clock_observation"
                ),
            }
        return result
    return {
        "profile": entry.data[CONF_PROFILE],
        **entry.runtime_data.diagnostics(),
    }
