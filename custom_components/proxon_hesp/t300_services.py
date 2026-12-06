"""Bounded acquisition and explicit read-only command reconciliation."""

from dataclasses import asdict

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import CONF_PROFILE, DOMAIN, PROFILE_T300
from .t300_acquisition import CANDIDATES
from .t300_commands import CommandRejected


def _integer(value):
    if type(value) is not int:
        raise vol.Invalid("Expected an integer")
    return value


ENTRY_SCHEMA = {vol.Required("config_entry_id"): cv.string}
START_SCHEMA = vol.Schema(
    {
        **ENTRY_SCHEMA,
        vol.Optional("duration_seconds", default=86400): vol.All(
            _integer, vol.Range(min=60, max=172800)
        ),
        vol.Optional("candidates", default=[]): [vol.In(CANDIDATES)],
        vol.Optional("replace", default=False): cv.boolean,
    }
)
READ_SCHEMA = vol.Schema(
    {
        **ENTRY_SCHEMA,
        vol.Optional("capture_id"): cv.string,
        vol.Optional("after_sequence", default=0): vol.All(_integer, vol.Range(min=0)),
        vol.Optional("limit", default=1000): vol.All(
            _integer, vol.Range(min=1, max=1000)
        ),
    }
)


@callback
def async_register_t300_services(hass: HomeAssistant) -> None:
    def runtime(call: ServiceCall):
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN:
            key = "entry_not_found"
        elif entry.data.get(CONF_PROFILE) != PROFILE_T300:
            key = "t300_entry_required"
        elif entry.state is not ConfigEntryState.LOADED or getattr(
            entry.runtime_data, "closing", False
        ):
            key = "entry_not_loaded"
        else:
            return entry.runtime_data
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key=key)

    async def start(call: ServiceCall) -> dict:
        coordinator = runtime(call)
        try:
            async with coordinator.operation_lock:
                if runtime(call) is not coordinator:
                    raise ServiceValidationError(
                        translation_domain=DOMAIN, translation_key="entry_not_loaded"
                    )
                if not coordinator.last_update_success:
                    raise ServiceValidationError(
                        translation_domain=DOMAIN,
                        translation_key="t300_no_recent_data",
                    )
                return await coordinator.acquisition.start(
                    call.data["duration_seconds"],
                    call.data["candidates"],
                    replace=call.data["replace"],
                )
        except ValueError as err:
            key = (
                "t300_journal_failed"
                if str(err) == "t300_journal_failed"
                else "t300_acquisition_conflict"
            )
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=key
            ) from err

    async def stop(call: ServiceCall) -> dict:
        coordinator = runtime(call)
        async with coordinator.operation_lock:
            if runtime(call) is not coordinator:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="entry_not_loaded"
                )
            return await coordinator.acquisition.stop()

    async def read(call: ServiceCall) -> dict:
        acquisition = runtime(call).acquisition
        capture_id = acquisition.recorder.status()["capture_id"]
        if call.data.get("capture_id", capture_id) != capture_id:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_capture_mismatch"
            )
        try:
            return acquisition.recorder.records_since(
                call.data["after_sequence"], limit=call.data["limit"]
            )
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_invalid_cursor"
            ) from err

    async def reconcile(call: ServiceCall) -> dict:
        coordinator = runtime(call)
        commands = getattr(coordinator, "commands", None)
        if commands is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_control_unavailable"
            )
        try:
            result = await commands.reconcile(
                expected_raw=call.data["expected_raw"],
                expected_operation_id=call.data["operation_id"],
            )
        except CommandRejected:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="t300_reconciliation_failed",
            ) from None
        return asdict(result)

    hass.services.async_register(
        DOMAIN,
        "start_t300_acquisition",
        start,
        schema=START_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "stop_t300_acquisition",
        stop,
        schema=vol.Schema(ENTRY_SCHEMA),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "read_t300_acquisition",
        read,
        schema=READ_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "reconcile_t300_command",
        reconcile,
        schema=vol.Schema(
            {
                **ENTRY_SCHEMA,
                vol.Required("operation_id"): vol.All(
                    cv.string, vol.Match(r"^[0-9a-f]{32}$")
                ),
                vol.Required("expected_raw"): vol.All(
                    _integer, vol.Range(min=0, max=65533)
                ),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
