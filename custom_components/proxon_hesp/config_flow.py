"""UI setup with a receive-only protocol probe and stable local identity."""

import asyncio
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
    BDE_CONTROL_OPTIONS,
    CONF_CAPTURE_DURATION,
    CONF_EVENT_CAPTURE,
    CONF_OUTDOOR_TEMPERATURE_SENSOR,
    CONF_P2_BINDING,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    CONF_T300_CLOCK_AUTO_SYNC,
    CONF_UNIT_ID,
    DEFAULT_PORT,
    DEFAULT_T300_UNIT_ID,
    DOMAIN,
    PROBE_TIMEOUT,
    PROFILE,
    PROFILE_T300,
    T300_CLOCK_CHECKS,
)
from .endpoint import Endpoint, endpoint_in_use, endpoint_key, unambiguous
from .endpoint_history import async_foreign_history
from .hesp.transport import NoSupportedData, probe
from .options_revision import OptionsRevision
from .p2_binding import (
    binding_for,
    binding_matches,
    without_p2_selection,
    without_write_permissions,
)
from .p2_capture_retention import forget_captures
from .p2_reconfigure import P2BindingChange
from .room_flow import RoomSubentryFlow
from .t300_options import T300OptionsFlow, t300_acquiring
from .t300_reconfigure import T300BindingChange

_CONFIGURE_BDE = "configure_bde_controls"


def _without_bde_controls(options):
    return {k: v for k, v in options.items() if k not in BDE_CONTROL_OPTIONS.values()}


class ProxonConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2
    _probing: Endpoint | None = None
    _capture_review: tuple[P2BindingChange, dict] | None = None

    def is_matching(self, other_flow) -> bool:
        """Only one in-flight probe may claim a gateway, across both profiles."""
        return self._probing is not None and self._probing == other_flow._probing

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

    def _schema(self, defaults: dict, entry) -> vol.Schema:
        saved = entry.data if entry else {}
        profile = saved.get(CONF_PROFILE, defaults.get(CONF_PROFILE, PROFILE))
        fields = {
            vol.Required(CONF_PROFILE, default=profile): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[PROFILE, PROFILE_T300],
                    translation_key="device_profile",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                    read_only=entry is not None,
                )
            ),
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
            vol.Required(
                CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)
            ): cv.port,
            vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, "PROXON")): str,
        }
        if entry is None or profile == PROFILE_T300:
            unit = defaults.get(
                CONF_UNIT_ID, saved.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID)
            )
            fields[vol.Optional(CONF_UNIT_ID, default=unit)] = vol.All(
                int, vol.Range(min=1, max=247)
            )
        return vol.Schema(fields)

    async def _check_assignment(self, endpoint, change, defaults):
        """Check the target and the original entry on both sides of the probe."""
        entry = change.entry if change else None
        if await async_foreign_history(self.hass, endpoint, entry):
            return self.async_abort(reason="endpoint_history")
        error = None
        if isinstance(change, T300BindingChange):
            error = await change.error(self.hass)
            if t300_acquiring(entry):
                error = "t300_acquisition_active"
        elif change:
            if not await change.allowed(self.hass):
                error = "p2_binding_locked"
            else:
                error = change.capture_error(self.hass)
        if endpoint_in_use(self.hass, endpoint, exclude=entry):
            return self.async_abort(reason="already_configured")
        if error:
            self._probing = None
            if error == "p2_capture_backup":
                self._capture_review = change, defaults.copy()
                return self._capture_form()
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=self._schema(defaults, entry),
                errors={"base": error},
            )
        return None

    def _capture_form(self) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="p2_capture_backup",
            data_schema=vol.Schema({vol.Required("saved", default=False): bool}),
        )

    async def async_step_p2_capture_backup(self, user_input=None) -> ConfigFlowResult:
        if self._probing is not None and self.cur_step is not None:
            return self.cur_step
        if user_input is None:
            return self._capture_form()
        review, self._capture_review = self._capture_review, None
        if review is None or user_input.get("saved") is not True:
            return await self.async_step_reconfigure()
        change, data = review
        change.accept_reviewed_captures()
        return await self._step("reconfigure", data, reviewed=change)

    async def _step(
        self,
        step: str,
        user_input: dict | None,
        *,
        reviewed: P2BindingChange | None = None,
    ) -> ConfigFlowResult:
        # A second submission of the same form is not a separate HA flow.
        # Leave the first probe in charge without aborting its dialog.
        if self._probing is not None and self.cur_step is not None:
            return self.cur_step
        errors = {}
        entry = self._get_reconfigure_entry() if step == "reconfigure" else None
        defaults = {**entry.data, CONF_NAME: entry.title} if entry else {}
        if user_input is not None:
            data = dict(user_input)
            data[CONF_HOST] = data[CONF_HOST].strip().lower()
            data[CONF_NAME] = data[CONF_NAME].strip()
            profile = data.setdefault(CONF_PROFILE, defaults.get(CONF_PROFILE, PROFILE))
            if profile == PROFILE_T300:
                data.setdefault(
                    CONF_UNIT_ID, defaults.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID)
                )
            else:
                data.pop(CONF_UNIT_ID, None)
            defaults = data
            endpoint = endpoint_key(data)
            if (
                profile not in (PROFILE, PROFILE_T300)
                or endpoint is None
                or not unambiguous(endpoint)
                or not data[CONF_NAME]
            ):
                errors["base"] = "invalid_input"
            elif entry and profile != entry.data.get(CONF_PROFILE):
                errors["base"] = "profile_change_not_supported"
            elif endpoint_in_use(self.hass, endpoint, exclude=entry):
                return self.async_abort(reason="already_configured")
            else:
                try:
                    # A one-client gateway is already owned by the loaded entry.
                    same_endpoint = entry and all(
                        data[key] == entry.data[key] for key in (CONF_HOST, CONF_PORT)
                    )
                    change = reviewed
                    if (
                        change is None
                        and entry
                        and profile == PROFILE
                        and not same_endpoint
                    ):
                        change = P2BindingChange(entry, data)
                    t300_entry_changed = False
                    if entry and profile == PROFILE_T300:
                        unit = entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID)
                        if not same_endpoint or unit != data[CONF_UNIT_ID]:
                            change = T300BindingChange(entry, data)
                        t300_entry_changed = change is not None or (
                            data[CONF_NAME] != entry.title
                        )
                    if t300_entry_changed and t300_acquiring(entry):
                        return self.async_show_form(
                            step_id=step,
                            data_schema=self._schema(defaults, entry),
                            errors={"base": "t300_acquisition_active"},
                        )
                    if not same_endpoint or change:
                        self._probing = endpoint
                        if self.hass.config_entries.flow.async_has_matching_flow(self):
                            return self.async_abort(reason="already_in_progress")
                        refusal = await self._check_assignment(
                            endpoint, change, defaults
                        )
                        if refusal:
                            return refusal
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
                        refusal = await self._check_assignment(
                            endpoint, change, defaults
                        )
                        if refusal:
                            return refusal
                except asyncio.CancelledError:
                    self._probing = None
                    raise
                except NoSupportedData:
                    errors["base"] = "no_supported_data"
                except OSError, TimeoutError:
                    errors["base"] = "cannot_connect"
                else:
                    # A restored or reconfigured entry may now own the endpoint.
                    if endpoint_in_use(self.hass, endpoint, exclude=entry):
                        return self.async_abort(reason="already_configured")
                    # A reference capture may start while the probe is awaited.
                    if t300_entry_changed and t300_acquiring(entry):
                        self._probing = None
                        return self.async_show_form(
                            step_id=step,
                            data_schema=self._schema(defaults, entry),
                            errors={"base": "t300_acquisition_active"},
                        )
                    title = data.pop(CONF_NAME)
                    if entry:
                        # The listener can start a reload while saving the entry.
                        state = entry.state
                        options = entry.options
                        if profile == PROFILE and not same_endpoint:
                            options = without_p2_selection(options)
                        elif profile == PROFILE_T300 and change is not None:
                            options = {
                                k: v
                                for k, v in options.items()
                                if k not in T300_CLOCK_CHECKS
                                and k != CONF_T300_CLOCK_AUTO_SYNC
                            }
                        result = self.async_update_and_abort(
                            entry, data_updates=data, title=title, options=options
                        )
                        if isinstance(change, P2BindingChange):
                            forget_captures(self.hass, entry)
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
        self._probing = None
        return self.async_show_form(
            step_id=step, data_schema=self._schema(defaults, entry), errors=errors
        )

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        return await self._step("user", user_input)

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        return await self._step("reconfigure", user_input)


class ProxonOptionsFlow(OptionsFlow):
    """Configure recording, display and P2 controls on the existing connection."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        from .outdoor_monitor import resolve_reference, valid_reference

        if not hasattr(self, "_revision"):
            self._revision = OptionsRevision(self.config_entry)
            self._binding = binding_for(self.config_entry)
            self._selected = self._revision.options.get(
                CONF_P2_REFERENCE_DISPLAY
            ) is True and binding_matches(self.config_entry)
        elif self._changed():
            return self.async_abort(reason="options_changed")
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
                elif (
                    reference in user_input
                    or user_input.get(_CONFIGURE_BDE) is not True
                ):
                    options.pop(reference, None)
                options[CONF_CAPTURE_DURATION] = duration
                options[CONF_EVENT_CAPTURE] = user_input.get(
                    CONF_EVENT_CAPTURE, options.get(CONF_EVENT_CAPTURE, False)
                )
                options[CONF_P2_REFERENCE_DISPLAY] = user_input.get(
                    CONF_P2_REFERENCE_DISPLAY, self._selected
                )
                selected = (
                    self._revision.data.get(CONF_PROFILE) == PROFILE
                    and options[CONF_P2_REFERENCE_DISPLAY] is True
                )
                if not selected or not self._selected:
                    options = without_write_permissions(options)
                # A pre-upgrade selection needs the journal check at setup.
                # Editing capture settings must not certify an old grant.
                if selected and not self._selected:
                    options[CONF_P2_BINDING] = self._binding
                if user_input.get(_CONFIGURE_BDE) is not True:
                    return self.async_create_entry(data=options)
                if selected:
                    self._pending_options = options
                    return await self.async_step_bde_controls()
                errors[CONF_P2_REFERENCE_DISPLAY] = "bde_reference_required"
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
                            default=self._selected,
                        ): bool,
                        vol.Optional(_CONFIGURE_BDE): bool,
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

    def _changed(self):
        return (
            not self._revision.matches(self.config_entry)
            or binding_for(self.config_entry) != self._binding
        )

    async def async_step_bde_controls(self, user_input=None) -> ConfigFlowResult:
        """Grant each capability explicitly without changing the active connection."""
        if self._changed():
            return self.async_abort(reason="options_changed")
        options = self._pending_options
        fields = BDE_CONTROL_OPTIONS.values()
        if user_input is not None:
            options = _without_bde_controls(options)
            for field in fields:
                if user_input.get(field) is True:
                    options[field] = True
            return self.async_create_entry(data=options)
        return self.async_show_form(
            step_id="bde_controls",
            data_schema=vol.Schema(
                {
                    vol.Required(key, default=options.get(key) is True): bool
                    for key in fields
                }
            ),
        )
