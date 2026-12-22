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
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .capture import DURATION, MAX_DURATION, MIN_DURATION, validate_duration
from .const import (
    CONF_CAPTURE_DURATION,
    CONF_EVENT_CAPTURE,
    CONF_OUTDOOR_TEMPERATURE_SENSOR,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    CONF_UNIT_ID,
    DEFAULT_PORT,
    DEFAULT_T300_UNIT_ID,
    DOMAIN,
    PROBE_TIMEOUT,
    PROFILE,
    PROFILE_T300,
)
from .hesp.transport import NoSupportedData, probe
from .room_flow import RoomSubentryFlow
from .t300_options import T300OptionsFlow, t300_acquiring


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
    def async_get_options_flow(config_entry) -> OptionsFlow:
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
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[PROFILE, PROFILE_T300],
                        translation_key="device_profile",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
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
                    if t300_entry_changed and t300_acquiring(entry):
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
                    if t300_entry_changed and t300_acquiring(entry):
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


class ProxonOptionsFlow(OptionsFlow):
    """Configure recording and display options on the existing connection."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        from .outdoor_monitor import resolve_reference, valid_reference

        errors = {}
        reference = CONF_OUTDOOR_TEMPERATURE_SENSOR
        registry = er.async_get(self.hass)
        previous = resolve_reference(
            self.hass, self.config_entry.options.get(reference)
        )
        if user_input is not None:
            source = user_input.get(reference)
            if source and not valid_reference(self.hass, source):
                errors[reference] = "invalid_outdoor_temperature_sensor"
            try:
                duration = validate_duration(user_input[CONF_CAPTURE_DURATION])
            except ValueError, KeyError:
                errors[CONF_CAPTURE_DURATION] = "invalid_duration"
            if not errors:
                options = dict(self.config_entry.options)
                if source:
                    registered = registry.async_get(source)
                    options[reference] = registered.id if registered else source
                else:
                    options.pop(reference, None)
                return self.async_create_entry(
                    data={
                        **options,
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
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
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
                        vol.Optional(reference): selector.EntitySelector(
                            selector.EntitySelectorConfig(
                                filter=selector.EntityFilterSelectorConfig(
                                    domain="sensor",
                                    device_class="temperature",
                                    unit_of_measurement=["°C", "°F"],
                                ),
                                exclude_entities=[
                                    item.entity_id
                                    for item in registry.entities.values()
                                    if item.platform == DOMAIN
                                    and item.domain == "sensor"
                                ],
                            )
                        ),
                    }
                ),
                {reference: previous} if previous else {},
            ),
            errors=errors,
        )
