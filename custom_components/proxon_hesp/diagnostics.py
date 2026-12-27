"""Diagnostics include raw payloads only after manual or automatic capture opt-in."""

from dataclasses import asdict

from homeassistant.core import HomeAssistant

from . import ProxonConfigEntry
from .const import (
    CONF_PROFILE,
    CONF_T300_REFERENCE_STOPPED,
    PROFILE_T300,
    T300_BLOCK_STRATEGIES,
)
from .endpoint import endpoint_in_use, endpoint_key, history_blocked, unambiguous
from .t300_reference import read_strategy


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ProxonConfigEntry
) -> dict:
    # Report the reason for inhibition without exposing either network address.
    endpoint = endpoint_key(entry.data)
    endpoint_issues = {}
    if history_blocked(hass, entry):
        endpoint_issues["endpoint_history_blocked"] = True
    if endpoint and not unambiguous(endpoint):
        endpoint_issues["ambiguous_host"] = True
    if endpoint and endpoint_in_use(hass, endpoint, exclude=entry):
        endpoint_issues["endpoint_conflict"] = True
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        try:
            strategy_info = {"read_strategy": read_strategy(entry.options)}
        except ValueError:
            strategy_info = {
                "read_strategy": None,
                "read_strategy_error": "invalid_t300_read_strategy",
            }
        if (
            strategy_info["read_strategy"] in T300_BLOCK_STRATEGIES
            or CONF_T300_REFERENCE_STOPPED in entry.options
        ):
            stopped = entry.options.get(CONF_T300_REFERENCE_STOPPED, False)
            strategy_info["reference_stop_saved"] = (
                stopped if type(stopped) is bool else None
            )
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None:
            return {
                "profile": PROFILE_T300,
                "runtime_available": False,
                **endpoint_issues,
                "entry_state": entry.state.value,
                "read_only": None,
                **strategy_info,
                "last_update_success": None,
                "read_diagnostics": None,
                "diagnostic_limit": "first_refresh_cause_unavailable_without_runtime",
            }
        result = {
            "profile": PROFILE_T300,
            "read_only": True,
            **endpoint_issues,
            **strategy_info,
            "last_update_success": coordinator.last_update_success,
            "values": getattr(coordinator, "reported_values", coordinator.data),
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
        **endpoint_issues,
        **entry.runtime_data.diagnostics(),
    }
