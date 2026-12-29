"""Entry-scoped HESP diagnostics and explicitly requested BDE operations."""

from typing import TYPE_CHECKING, cast

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service

from .const import (
    BDE_CONTROL_OPTIONS,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    DOMAIN,
    PROFILE,
    PROFILE_T300,
)
from .coordinator import ProxonRuntime
from .hesp.bde_mode import PanelSettings
from .hesp.decoder import MODES

if TYPE_CHECKING:
    from . import ProxonConfigEntry

SERVICE_MARK_OBSERVATION = "mark_observation"
SERVICE_START_EVENT_CAPTURE = "start_event_capture"
# HA translation keys cannot contain periods. Keep existing YAML values and
# the result payload in Celsius, and normalize only the two selector aliases.
_TARGET_OPTIONS = {"target_20_5": "20.5", "target_21_0": "21.0"}
SCHEMA = vol.Schema(
    {
        vol.Required("config_entry_id"): cv.string,
        vol.Required("label"): str,
        vol.Required("observation"): str,
    }
)
EVENT_SCHEMA = vol.Schema(
    {
        vol.Required("config_entry_id"): cv.string,
        vol.Required("label"): str,
    }
)


@callback
def async_register_services(hass: HomeAssistant) -> None:
    """Register once for the integration, not for individual room devices."""
    from .t300_services import async_register_t300_services

    async_register_t300_services(hass)

    async def require_bde_result(call: ServiceCall) -> ServiceResponse:
        """Fail the script if HA skipped a disabled or unavailable native action."""
        entity_id = call.data["control"]
        if user_id := call.context.user_id:
            user = await hass.auth.async_get_user(user_id)
            if (
                user is None
                or not user.is_active
                or not user.permissions.check_entity(entity_id, POLICY_CONTROL)
            ):
                raise Unauthorized(context=call.context, entity_id=entity_id)
        row = er.async_get(hass).async_get(entity_id)
        state = hass.states.get(entity_id)
        if (
            row is not None
            and row.platform == DOMAIN
            and row.config_entry_id
            and not row.disabled
            and state is not None
            and state.state not in ("unknown", "unavailable")
            and (entry := hass.config_entries.async_get_entry(row.config_entry_id))
            and entry.domain == DOMAIN
            and entry.state is ConfigEntryState.LOADED
            and isinstance(
                runtime := getattr(entry, "runtime_data", None), ProxonRuntime
            )
            and runtime._bde_session.entry is entry
        ):
            for key, option in BDE_CONTROL_OPTIONS.items():
                if row.unique_id == f"{entry.unique_id}_{option}":
                    if result := runtime._bde_session.consume_result(
                        call.context, key, call.data["expected"]
                    ):
                        return result
                    break
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="bde_result_missing"
        )

    hass.services.async_register(
        DOMAIN,
        "require_bde_result",
        require_bde_result,
        schema=vol.Schema(
            {
                vol.Required("control"): cv.entity_id,
                vol.Required("expected"): vol.All(
                    str,
                    lambda value: _TARGET_OPTIONS.get(value, value),
                    vol.In(
                        (
                            "on",
                            "off",
                            "1",
                            "2",
                            "3",
                            "4",
                            "comfort",
                            "eco_winter",
                            "20.5",
                            "21.0",
                        )
                    ),
                ),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )

    def entry_for_call(call: ServiceCall) -> ProxonConfigEntry:
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="entry_not_found"
            )
        if entry.data.get(CONF_PROFILE) == PROFILE_T300:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="hesp_entry_required"
            )
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="entry_not_loaded"
            )
        return cast("ProxonConfigEntry", entry)

    def panel_for_call(call: ServiceCall):
        entry = entry_for_call(call)
        runtime = getattr(entry, "runtime_data", None)
        if isinstance(runtime, ProxonRuntime) and runtime._bde_session.entry is entry:
            return runtime._bde_session
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )

    async def read_bde_mode(call: ServiceCall) -> ServiceResponse:
        return await panel_for_call(call).read_mode(call.context)

    hass.services.async_register(
        DOMAIN,
        "read_bde_mode",
        read_bde_mode,
        schema=vol.Schema({vol.Required("config_entry_id"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def read_bde_boost_preset(call: ServiceCall) -> ServiceResponse:
        return await panel_for_call(call).read_boost_preset(call.context)

    hass.services.async_register(
        DOMAIN,
        "read_bde_boost_preset",
        read_bde_boost_preset,
        schema=vol.Schema({vol.Required("config_entry_id"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def read_bde_eco_level(call: ServiceCall) -> ServiceResponse:
        return await panel_for_call(call).read_eco_level(call.context)

    hass.services.async_register(
        DOMAIN,
        "read_bde_eco_level",
        read_bde_eco_level,
        schema=vol.Schema({vol.Required("config_entry_id"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def read_bde_permissions(call: ServiceCall) -> ServiceResponse:
        return await panel_for_call(call).read_permissions(call.context)

    hass.services.async_register(
        DOMAIN,
        "read_bde_permissions",
        read_bde_permissions,
        schema=vol.Schema({vol.Required("config_entry_id"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def set_bde_mode(call: ServiceCall) -> None:
        """Validate the entire target menu before reserving any single action."""
        session = panel_for_call(call)
        session.abort_result()
        data = call.data
        target = data.get("mode")
        heat = data.get("heat_elements")
        cooling = data.get("active_cooling")
        current = session.panel_mode()
        if current is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="bde_control_unavailable"
            )
        choices = PanelSettings(target or current).menu_choices()
        if (heat is not None and "ptc" not in choices) or (
            cooling is not None and "cooling" not in choices
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="bde_mode_field"
            )
        if target is not None and target != current:
            # There is no qualified preservation order in either direction.
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="bde_control_mode_preservation",
            )
        if cooling is not None:
            # An explicit matching choice is a condition, never a cooling SET.
            if (
                not cooling
                or current != "comfort"
                or not session.cooling_report_enabled()
            ):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="bde_cooling_unverified"
                )
        if heat is not None:
            await session.execute("ptc", heat, context=call.context)
        elif cooling is not None:
            # Verify the explicit value again in the bounded read-only exchange.
            await session.read_permissions(call.context)
        elif target is not None:
            await session.execute("mode", target, context=call.context)
        else:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="bde_control_invalid"
            )

    def choice(value):
        if type(value) is bool:
            return value
        if type(value) is str and value in ("yes", "no"):
            return value == "yes"
        raise vol.Invalid("Choose yes or no")

    hass.services.async_register(
        DOMAIN,
        "set_bde_mode",
        set_bde_mode,
        schema=vol.Schema(
            {
                vol.Required("config_entry_id"): str,
                vol.Optional("mode"): vol.In(tuple(MODES.values())),
                vol.Optional("heat_elements"): choice,
                vol.Optional("active_cooling"): choice,
            }
        ),
    )

    async def get_p2_receive_timing(call: ServiceCall) -> ServiceResponse:
        """Snapshot passive counters without reading or exporting recordings."""
        if not call.context.user_id:
            raise Unauthorized(context=call.context)
        entry = entry_for_call(call)
        runtime = getattr(entry, "runtime_data", None)
        if entry.disabled_by is not None or not isinstance(runtime, ProxonRuntime):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="entry_not_loaded"
            )
        session = runtime._bde_session
        if (
            entry.data.get(CONF_PROFILE) != PROFILE
            or runtime.profile != PROFILE
            or entry.options.get(CONF_P2_REFERENCE_DISPLAY) is not True
            or session.entry is not entry
            or (runtime.host, runtime.port)
            != (entry.data.get(CONF_HOST), entry.data.get(CONF_PORT))
            or (timing := session.receive_timing()) is None
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="p2_timing_unavailable"
            )
        extra = {}
        boost_sequence = call.data.get("observe_boost_sequence", False)
        if boost_sequence or call.data.get("observe_readiness"):
            result = await session.observe_readiness(boost_sequence=boost_sequence)
            if result is None or (timing := session.receive_timing()) is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="p2_observation_failed"
                )
            extra["readiness"] = result
        return {
            **extra,
            "connected": runtime.connected,
            "interrupted_by_control": session.pending is not None,
            "interrupted_by_clock": runtime._clock_pending is not None,
            "timing": timing,
            "recent": session.recent_timing(),
        }

    async_register_admin_service(
        hass,
        DOMAIN,
        "get_p2_receive_timing",
        get_p2_receive_timing,
        schema=vol.Schema(
            {
                vol.Required("config_entry_id"): str,
                vol.Optional("observe_readiness"): bool,
                vol.Optional("observe_boost_sequence"): bool,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )

    async def reconcile_bde_eco_level(call: ServiceCall) -> None:
        """Compare a human reading of the stored Eco selection locally."""
        # HA's admin wrapper also allows anonymous internal service calls.
        # This action attests to an operator reading the physical menu.
        if not call.context.user_id:
            raise Unauthorized(context=call.context)
        runtime = entry_for_call(call).runtime_data
        await runtime._bde_session.reconcile_eco(
            call.data["operation_id"], int(call.data["fixed_level"])
        )

    async_register_admin_service(
        hass,
        DOMAIN,
        "reconcile_bde_eco_level",
        reconcile_bde_eco_level,
        schema=vol.Schema(
            {
                vol.Required("config_entry_id"): cv.string,
                vol.Required("operation_id"): vol.All(
                    str, vol.Match(r"[a-f0-9]{32}\Z")
                ),
                vol.Required("fixed_level"): vol.In(("1", "2", "3", "4")),
            }
        ),
    )

    async def mark_observation(call: ServiceCall) -> ServiceResponse:
        runtime = entry_for_call(call).runtime_data
        try:
            return runtime.capture.mark_observation(
                call.data["label"], call.data["observation"]
            )
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=str(err)
            ) from err

    async def start_event_capture(call: ServiceCall) -> ServiceResponse:
        runtime = entry_for_call(call).runtime_data
        if not runtime.connected or not any(
            runtime.get(key) is not None for key in runtime.values
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="event_capture_no_recent_data",
            )
        try:
            return runtime.event_capture.trigger_diagnostic(call.data["label"])
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=str(err)
            ) from err

    hass.services.async_register(
        DOMAIN,
        SERVICE_MARK_OBSERVATION,
        mark_observation,
        schema=SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_START_EVENT_CAPTURE,
        start_event_capture,
        schema=EVENT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
