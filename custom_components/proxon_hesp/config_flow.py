"""UI setup with a receive-only protocol probe and stable local identity."""

import uuid

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector

from .capture import DURATION, MAX_DURATION, MIN_DURATION, validate_duration
from .const import (
    CONF_CAPTURE_DURATION,
    CONF_EVENT_CAPTURE,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_RECOVERY,
    CONF_T300_REFERENCE_RESET,
    CONF_T300_REFERENCE_STOPPED,
    CONF_UNIT_ID,
    DEFAULT_PORT,
    DEFAULT_T300_UNIT_ID,
    DOMAIN,
    PROBE_TIMEOUT,
    PROFILE,
    PROFILE_T300,
    T300_BLOCK_STRATEGIES,
    T300_READ_ESPHOME_CLOCK,
    T300_READ_ESPHOME_D04,
    T300_READ_STANDARD,
)
from .hesp.transport import NoSupportedData, probe
from .room_flow import RoomSubentryFlow


class ProxonConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry):
        if config_entry.data.get(CONF_PROFILE) == PROFILE_T300:
            return {}
        return {"room": RoomSubentryFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> ProxonOptionsFlow:
        if config_entry.data.get(CONF_PROFILE) == PROFILE_T300:
            return T300OptionsFlow()
        return ProxonOptionsFlow()

    def _schema(self, defaults: dict) -> vol.Schema:
        return vol.Schema(
            {
                vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
                vol.Required(
                    CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)
                ): cv.port,
                vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, "PROXON")): str,
                vol.Required(
                    CONF_PROFILE, default=defaults.get(CONF_PROFILE, PROFILE)
                ): vol.In([PROFILE, PROFILE_T300]),
                vol.Optional(
                    CONF_UNIT_ID,
                    default=defaults.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID),
                ): vol.All(int, vol.Range(min=1, max=247)),
            }
        )

    async def _step(self, step: str, user_input: dict | None) -> ConfigFlowResult:
        errors = {}
        entry = self._get_reconfigure_entry() if step == "reconfigure" else None
        defaults = {**entry.data, CONF_NAME: entry.title} if entry else {}
        if user_input is not None:
            data = dict(user_input)
            data[CONF_HOST] = data[CONF_HOST].strip().lower()
            data[CONF_NAME] = data[CONF_NAME].strip()
            defaults = data
            profile = data.get(CONF_PROFILE, PROFILE)
            if profile == PROFILE_T300:
                data.setdefault(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID)
            else:
                data.pop(CONF_UNIT_ID, None)
            if not data[CONF_HOST] or not data[CONF_NAME]:
                errors["base"] = "invalid_input"
            elif entry and profile != entry.data.get(CONF_PROFILE):
                errors["base"] = "profile_change_not_supported"
            elif any(
                other.entry_id != (entry.entry_id if entry else None)
                and other.data.get(CONF_HOST) == data[CONF_HOST]
                and other.data.get(CONF_PORT) == data[CONF_PORT]
                for other in self._async_current_entries()
            ):
                return self.async_abort(reason="already_configured")
            else:
                try:
                    # A one-client gateway is already owned by the loaded entry.
                    same_endpoint = entry and all(
                        data[key] == entry.data[key] for key in (CONF_HOST, CONF_PORT)
                    )
                    t300_entry_changed = (
                        entry
                        and profile == PROFILE_T300
                        and (
                            data[CONF_NAME] != entry.title
                            or any(
                                data.get(key) != entry.data.get(key)
                                for key in (CONF_HOST, CONF_PORT, CONF_UNIT_ID)
                            )
                        )
                    )
                    if t300_entry_changed and _t300_acquiring(entry):
                        return self.async_show_form(
                            step_id=step,
                            data_schema=self._schema(defaults),
                            errors={"base": "t300_acquisition_active"},
                        )
                    if not same_endpoint:
                        if profile == PROFILE_T300:
                            from .t300_connection import async_probe_t300

                            await async_probe_t300(
                                self.hass,
                                data[CONF_HOST],
                                data[CONF_PORT],
                                data[CONF_UNIT_ID],
                            )
                        else:
                            await probe(data[CONF_HOST], data[CONF_PORT], PROBE_TIMEOUT)
                except NoSupportedData:
                    errors["base"] = "no_supported_data"
                except OSError, TimeoutError:
                    errors["base"] = "cannot_connect"
                else:
                    # A reference capture may start while the probe is awaited.
                    if t300_entry_changed and _t300_acquiring(entry):
                        return self.async_show_form(
                            step_id=step,
                            data_schema=self._schema(defaults),
                            errors={"base": "t300_acquisition_active"},
                        )
                    title = data.pop(CONF_NAME)
                    if entry:
                        # The listener can start a reload while saving the entry.
                        state = entry.state
                        result = self.async_update_and_abort(
                            entry, data_updates=data, title=title
                        )
                        if state not in (
                            ConfigEntryState.LOADED,
                            ConfigEntryState.UNLOAD_IN_PROGRESS,
                        ):
                            self.hass.config_entries.async_schedule_reload(
                                entry.entry_id
                            )
                        return result
                    await self.async_set_unique_id(uuid.uuid4().hex)
                    return self.async_create_entry(title=title, data=data)
        return self.async_show_form(
            step_id=step, data_schema=self._schema(defaults), errors=errors
        )

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        return await self._step("user", user_input)

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        return await self._step("reconfigure", user_input)


def _t300_acquiring(entry) -> bool:
    """Do not interrupt an opted-in reference recording via an options reload."""
    runtime = getattr(entry, "runtime_data", None)
    acquisition = getattr(runtime, "acquisition", None)
    return acquisition is not None and acquisition.recording


class T300OptionsFlow(OptionsFlow):
    """Choose the T300 profile and retain options for the individual profiles."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        keys = (
            CONF_T300_LEGIONELLA_CONTROL,
            CONF_T300_CLOCK_MINUTE_QUALIFICATION,
            CONF_T300_REFERENCE_RECOVERY,
        )
        enabled = {key: self.config_entry.options.get(key) is True for key in keys}
        strategy = self.config_entry.options.get(
            CONF_T300_READ_STRATEGY, T300_READ_STANDARD
        )
        stopped = self.config_entry.options.get(CONF_T300_REFERENCE_STOPPED, False)
        if user_input is not None:
            desired = {key: user_input.get(key, enabled[key]) for key in keys}
            desired_strategy = user_input.get(CONF_T300_READ_STRATEGY, strategy)
            reset = user_input.get(CONF_T300_REFERENCE_RESET, False)
            if any(type(value) is not bool for value in desired.values()) or (
                type(reset) is not bool
                or type(desired_strategy) is not str
                or desired_strategy not in (T300_READ_STANDARD, *T300_BLOCK_STRATEGIES)
            ):
                errors["base"] = "invalid_input"
            elif (
                desired_strategy == T300_READ_ESPHOME_D04
                and not desired[CONF_T300_LEGIONELLA_CONTROL]
            ):
                errors["base"] = "t300_d04_permission_required"
            elif (
                desired_strategy == T300_READ_ESPHOME_CLOCK
                and not desired[CONF_T300_CLOCK_MINUTE_QUALIFICATION]
            ):
                errors["base"] = "t300_clock_permission_required"
            elif reset and (
                self.config_entry.disabled_by is None or stopped is not True
            ):
                errors["base"] = "t300_reference_reset_requires_disabled"
            elif (
                desired != enabled or desired_strategy != strategy or reset
            ) and _t300_acquiring(self.config_entry):
                errors["base"] = "t300_acquisition_active"
            else:
                options = dict(self.config_entry.options)
                # The combined profile itself grants its seven controls and
                # resumes reads. Do not copy those rights to the other profiles.
                # Preserve internal persistence markers and unrelated options.
                # Merely inspecting/confirming the default requires no reload.
                for key in keys:
                    if desired[key] or key in options:
                        options[key] = desired[key]
                if (
                    desired_strategy != T300_READ_STANDARD
                    or CONF_T300_READ_STRATEGY in options
                ):
                    options[CONF_T300_READ_STRATEGY] = desired_strategy
                if reset:
                    options[CONF_T300_REFERENCE_STOPPED] = False
                options.pop(CONF_T300_REFERENCE_RESET, None)
                return self.async_create_entry(data=options)
        return self.async_show_form(
            step_id="t300",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Optional(CONF_T300_READ_STRATEGY): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=[
                                    T300_READ_STANDARD,
                                    *T300_BLOCK_STRATEGIES,
                                ],
                                translation_key="t300_read_strategy",
                                mode=selector.SelectSelectorMode.DROPDOWN,
                            )
                        ),
                        vol.Optional(CONF_T300_REFERENCE_RESET): bool,
                        **{vol.Optional(key): bool for key in keys},
                    }
                ),
                {
                    **enabled,
                    CONF_T300_READ_STRATEGY: strategy,
                    CONF_T300_REFERENCE_RESET: False,
                },
            ),
            errors=errors,
        )

    async def async_step_t300(self, user_input=None) -> ConfigFlowResult:
        return await self.async_step_init(user_input)


class ProxonOptionsFlow(OptionsFlow):
    """Configure recording and display options on the existing connection."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            try:
                duration = validate_duration(user_input[CONF_CAPTURE_DURATION])
            except ValueError, KeyError:
                errors[CONF_CAPTURE_DURATION] = "invalid_duration"
            else:
                return self.async_create_entry(
                    data={
                        **self.config_entry.options,
                        CONF_CAPTURE_DURATION: duration,
                        CONF_EVENT_CAPTURE: user_input.get(
                            CONF_EVENT_CAPTURE,
                            self.config_entry.options.get(CONF_EVENT_CAPTURE, False),
                        ),
                        CONF_P2_REFERENCE_DISPLAY: user_input.get(
                            CONF_P2_REFERENCE_DISPLAY,
                            self.config_entry.options.get(
                                CONF_P2_REFERENCE_DISPLAY, False
                            ),
                        ),
                    }
                )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CAPTURE_DURATION,
                        default=self.config_entry.options.get(
                            CONF_CAPTURE_DURATION, DURATION
                        ),
                    ): vol.All(int, vol.Range(min=MIN_DURATION, max=MAX_DURATION)),
                    vol.Required(
                        CONF_EVENT_CAPTURE,
                        default=self.config_entry.options.get(
                            CONF_EVENT_CAPTURE, False
                        ),
                    ): bool,
                    vol.Required(
                        CONF_P2_REFERENCE_DISPLAY,
                        default=self.config_entry.options.get(
                            CONF_P2_REFERENCE_DISPLAY, False
                        ),
                    ): bool,
                }
            ),
            errors=errors,
        )
