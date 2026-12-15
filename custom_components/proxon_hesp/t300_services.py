"""Bounded acquisition and explicit read-only command reconciliation."""

from dataclasses import asdict
from datetime import datetime
from zoneinfo import ZoneInfo

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.update_coordinator import UpdateFailed
from modbus_connection import ModbusError

from .const import CONF_PROFILE, DOMAIN, PROFILE_T300
from .t300_acquisition import CANDIDATES
from .t300_clock import ClockDisplayError
from .t300_clock_qualification import BERLIN, ClockMinuteResult, calendar_words
from .t300_commands import (
    CLOCK_MINUTE,
    CommandRejected,
    CommandResult,
    CommandUnconfirmed,
)
from .t300_settings import SETTINGS
from .t300_write_plan import displayed_target_raw, propose_clock


def _pending_command(coordinator):
    guard = getattr(getattr(coordinator, "commands", None), "write_guard", None)
    if guard is None:
        guard = getattr(coordinator, "reference_guard", None)
    return getattr(guard, "pending", None)


def control_error_key(coordinator, error=None) -> str:
    """Describe pending work before any local rejection. Never echo backend text."""
    pending = _pending_command(coordinator)
    if pending is not None:
        if pending["intent"]["capability"] == CLOCK_MINUTE:
            return "t300_clock_pending"
        return "t300_register_pending"
    if isinstance(error, CommandUnconfirmed):
        return "t300_control_outcome_unconfirmed"
    if isinstance(error, CommandRejected):
        match str(error):
            case "t300_modbus_write_not_enabled":
                return "t300_write_permission_missing"
            case "t300_clock_before_value_changed" | "t300_before_value_changed":
                return "t300_before_value_changed"
            case "clock_minute_boundary":
                return "t300_clock_minute_boundary"
            case "invalid_clock_minute_qualification":
                return "t300_clock_invalid_request"
            case (
                "t300_setting_preflight_expired"
                | "t300_setting_request_expired"
                | "t300_h0_preflight_expired"
                | "t300_h0_request_expired"
                | "t300_d04_preflight_expired"
                | "t300_d04_request_expired"
                | "t300_h201_preflight_expired"
                | "t300_h201_request_expired"
                | "clock_before_read_expired"
                | "clock_qualification_expired"
            ):
                return "t300_preflight_expired"
    return "t300_control_unavailable"


def _clock_response(result: ClockMinuteResult) -> dict:
    """Keep the original intent separate from the verified local readback."""

    def display(words: tuple[int, ...]) -> str:
        hour, minute, _, day, month, year, _ = words
        return f"{2000 + year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}"

    return {
        **asdict(result),
        "expected_before": display(result.before_words),
        "observed_after": display(result.after_words) if result.after_words else None,
    }


def _register_response(result: CommandResult) -> dict:
    """Expose the current observation independently of the original request."""

    setting = SETTINGS[result.capability]

    def display(raw: int | None):
        if raw is None:
            return None
        if setting.kind == "flag":
            return "on" if raw else "off"
        return setting.decode(raw)

    return {
        **asdict(result),
        "display": {
            "menu": setting.menu,
            "unit": {"temperature": "°C", "minutes": "min"}.get(setting.kind),
            "before": display(result.before_raw),
            "requested": display(result.requested_raw),
            "observed": display(result.after_raw),
        },
    }


def _integer(value):
    if type(value) is not int:
        raise vol.Invalid("Expected an integer")
    return value


def _display_temperature(value):
    try:
        displayed_target_raw(value)
    except ValueError:
        raise vol.Invalid("Expected 5.0 to 80.0 °C in tenths") from None
    return value


def _register_expectation(fields, coordinator) -> int:
    """Preserve the display field until we know which command is pending."""
    if "expected_raw" in fields:
        return fields["expected_raw"]
    pending = _pending_command(coordinator)
    capability = (
        "legionella_config" if "expected_legionella" in fields else "target_temperature"
    )
    # Several settings share 0/1 or temperature words. The operation ID is
    # checked again under the command lock before any read.
    if not pending or pending["intent"]["capability"] != capability:
        raise CommandRejected("invalid_expected_reconciliation_value")
    if capability == "legionella_config":
        return int(fields["expected_legionella"] == "on")
    return displayed_target_raw(fields["expected_temperature"])


ENTRY_SCHEMA = {vol.Required("config_entry_id"): cv.string}
REGISTER_SCHEMA = vol.All(
    vol.Schema(
        {
            **ENTRY_SCHEMA,
            vol.Required("operation_id"): vol.All(
                cv.string, vol.Match(r"^[0-9a-f]{32}\Z")
            ),
            vol.Exclusive("expected_legionella", "register_display"): vol.In(
                ("off", "on")
            ),
            vol.Exclusive(
                "expected_temperature", "register_display"
            ): _display_temperature,
            vol.Exclusive("expected_raw", "register_display"): vol.All(
                _integer, vol.Range(min=0, max=65533)
            ),
        }
    ),
    cv.has_at_least_one_key(
        "expected_legionella", "expected_temperature", "expected_raw"
    ),
)
CLOCK_WORDS = vol.All(
    [vol.All(_integer, vol.Range(min=0, max=65535))], vol.Length(min=7, max=7)
)
# Neither a bare date nor 24:00 is a D06 time. HA can normalize both
# to midnight, even advancing to the next date in the latter case.
DISPLAY_MINUTE = r"^\d{4}-\d{2}-\d{2}[T ](?:[01]\d|2[0-3]):[0-5]\d"
CLOCK_SCHEMA = {
    **ENTRY_SCHEMA,
    vol.Exclusive("expected_datetime", "clock_display"): vol.All(
        str,
        vol.Match(DISPLAY_MINUTE + r"(:[0-5]\d)?\Z"),
        cv.datetime,
    ),
    vol.Exclusive("expected_words", "clock_display"): CLOCK_WORDS,
}
REQUIRE_DISPLAY = cv.has_at_least_one_key("expected_datetime", "expected_words")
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
                if (
                    getattr(coordinator, "uses_reference_blocks", False)
                    and call.data["candidates"]
                ):
                    raise ServiceValidationError(
                        translation_domain=DOMAIN,
                        translation_key="t300_reference_read_only",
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
        if getattr(coordinator, "commands", None) is None and not getattr(
            coordinator, "reference_read_only", False
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_control_unavailable"
            )
        try:
            result = await coordinator.async_reconcile_command(
                expected_raw=_register_expectation(call.data, coordinator),
                operation_id=call.data["operation_id"],
            )
        except CommandRejected:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="t300_reconciliation_failed",
            ) from None
        return _register_response(result)

    async def read_counter_words(call: ServiceCall) -> dict:
        coordinator = runtime(call)
        try:
            return await coordinator.async_read_counter_words()
        except UpdateFailed:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="t300_counter_read_unavailable",
            ) from None
        except ModbusError, OSError, ValueError:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="t300_counter_read_failed"
            ) from None

    async def read_clock(call: ServiceCall) -> dict:
        coordinator = runtime(call)
        preview = None
        if (desired := call.data.get("preview_datetime")) is not None:
            zone = ZoneInfo(hass.config.time_zone)
            if desired.tzinfo is None:
                desired = desired.replace(tzinfo=zone)
            try:
                # The read decoder accepts only 24h replies. Validate the
                # requested local minute before asking the tank for anything.
                preview = propose_clock(desired, timezone=zone, before_format=1)
            except ValueError, OverflowError:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="t300_invalid_clock_preview",
                    translation_placeholders={"zone": zone.key},
                ) from None
        try:
            return await coordinator.async_read_clock(preview=preview)
        except UpdateFailed:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="t300_clock_read_unavailable"
            ) from None
        except ClockDisplayError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=f"t300_{err.reason}",
                translation_placeholders=err.fields,
            ) from None
        except ModbusError, OSError, ValueError:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="t300_clock_read_failed"
            ) from None

    def expected_clock(call: ServiceCall) -> list[int]:
        """Resolve the selected current display before the first device read."""
        zone = ZoneInfo(hass.config.time_zone)
        try:
            if (display := call.data.get("expected_datetime")) is not None:
                expected = propose_clock(
                    display.replace(tzinfo=zone), timezone=zone, before_format=1
                )
                words = [value for _, value in expected.readback_expectation]
            else:
                words = call.data["expected_words"]
                calendar_words(words, timezone=zone)
            if "target_minute" in call.data:
                target = [words[0], call.data["target_minute"], *words[2:]]
                calendar_words(target, timezone=zone)
            # The existing journal also validates both minutes in Berlin.
            # Name that zone when it is the one rejecting the display.
            if zone.key != BERLIN.key:
                zone = BERLIN
                calendar_words(words, timezone=zone)
                if "target_minute" in call.data:
                    calendar_words(target, timezone=zone)
            return words
        except ValueError, OverflowError:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="t300_invalid_clock_display",
                translation_placeholders={"zone": zone.key},
            ) from None

    async def qualify_clock_minute(call: ServiceCall) -> dict:
        coordinator = runtime(call)
        try:
            result = await coordinator.async_qualify_clock_minute(
                expected_words=expected_clock(call),
                target_minute=call.data["target_minute"],
            )
        except CommandRejected as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=control_error_key(coordinator, err),
            ) from None
        except CommandUnconfirmed as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=control_error_key(coordinator, err),
            ) from None
        except ValueError:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="t300_invalid_control_value",
            ) from None
        return _clock_response(result)

    async def reconcile_clock_minute(call: ServiceCall) -> dict:
        coordinator = runtime(call)
        try:
            result = await coordinator.async_reconcile_clock_minute(
                expected_words=expected_clock(call),
                operation_id=call.data["operation_id"],
            )
        except CommandRejected, ValueError:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="t300_reconciliation_failed",
            ) from None
        return _clock_response(result)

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
        "read_t300_counter_words",
        read_counter_words,
        schema=vol.Schema(ENTRY_SCHEMA),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "read_t300_clock",
        read_clock,
        schema=vol.Schema(
            {
                **ENTRY_SCHEMA,
                vol.Optional("preview_datetime"): vol.All(
                    vol.Any(datetime, vol.All(str, vol.Match(DISPLAY_MINUTE))),
                    cv.datetime,
                ),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "qualify_t300_clock_minute",
        qualify_clock_minute,
        schema=vol.All(
            vol.Schema(
                {
                    **CLOCK_SCHEMA,
                    vol.Required("target_minute"): vol.All(
                        _integer, vol.Range(min=12, max=52)
                    ),
                }
            ),
            REQUIRE_DISPLAY,
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "reconcile_t300_clock_minute",
        reconcile_clock_minute,
        schema=vol.All(
            vol.Schema(
                {
                    **CLOCK_SCHEMA,
                    vol.Required("operation_id"): vol.All(
                        cv.string, vol.Match(r"^[0-9a-f]{32}$")
                    ),
                }
            ),
            REQUIRE_DISPLAY,
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "reconcile_t300_command",
        reconcile,
        schema=REGISTER_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
