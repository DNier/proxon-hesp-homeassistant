"""T300 read profiles with independent, explicitly reviewed setting grants."""

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_CONTROL_SETTINGS,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_RECOVERY,
    CONF_T300_REFERENCE_RESET,
    CONF_T300_REFERENCE_STOPPED,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_STANDARD,
)
from .options_revision import OptionsRevision
from .t300_permissions import (
    SETTING_KEYS,
    configured_permissions,
    inactive_flags,
    reference_recovery_enabled,
    remove_inactive_flags,
    rollback_reader,
    with_reader_profile,
)
from .t300_settings import SETTINGS

_PROFILES = (T300_READ_STANDARD, T300_READ_ESPHOME_REFERENCE)
_MENU_ORDER = sorted(SETTING_KEYS, key=lambda key: SETTINGS[key].menu)
_LEGACY = (CONF_T300_LEGIONELLA_CONTROL, CONF_T300_CLOCK_MINUTE_QUALIFICATION)
_ALL = "t300_select_all"
_REMOVE_D04 = "remove_legionella"
_INACTIVE = {
    CONF_T300_CLOCK_MINUTE_QUALIFICATION: "remove_clock_minute",
    CONF_T300_LEGIONELLA_CONTROL: "remove_inactive_legionella",
}


def t300_acquiring(entry) -> bool:
    """Do not interrupt an opted-in reference recording via an options reload."""
    runtime = getattr(entry, "runtime_data", None)
    acquisition = getattr(runtime, "acquisition", None)
    return acquisition is not None and acquisition.recording


def _choices(key, values, *, multiple=False):
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(values),
            translation_key=key,
            multiple=multiple,
            mode=selector.SelectSelectorMode.LIST,
        )
    )


def _summary(before: bool, after: bool) -> str:
    return f"{'✓' if before else '–'} → {'✓' if after else '–'}"


class T300OptionsFlow(OptionsFlow):
    """Preserve old profiles until the user actually changes their selection."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        self._revision = OptionsRevision(self.config_entry)
        self._original = self._revision.options
        self._stopped = self._original.get(CONF_T300_REFERENCE_STOPPED) is True
        self._basic = (
            self._original.get(CONF_T300_READ_STRATEGY, T300_READ_STANDARD)
            == T300_READ_STANDARD
        )
        self._active = (
            T300_READ_STANDARD if self._basic else T300_READ_ESPHOME_REFERENCE
        )
        # Validate what an explicit reset would restore, never clear the actual
        # marker while opening the dialog or allow other edits during a stop.
        previous = dict(self._original)
        if self._stopped:
            previous[CONF_T300_REFERENCE_STOPPED] = False
        try:
            self._grants = configured_permissions(previous)
            self._recovery = reference_recovery_enabled(previous)
        except ValueError:
            try:
                self._reader = rollback_reader(previous)
            except ValueError:
                return self.async_abort(reason="invalid_t300_options")
            if self._stopped:
                self._reader[CONF_T300_REFERENCE_STOPPED] = True
            return await self.async_step_t300_restore_readonly()
        self._inactive = set() if self._stopped else inactive_flags(self._original)
        return await self.async_step_t300(user_input)

    async def async_step_t300_restore_readonly(self, user_input=None):
        """Repair a mixed rollback profile without granting any permissions."""
        error = None
        if user_input is not None:
            entry = self.config_entry
            if user_input.get("confirm") is not True:
                error = "confirmation_required"
            elif t300_acquiring(entry):
                error = "t300_acquisition_active"
            else:
                result = self._save(self._reader)
                if (
                    result["type"] == "create_entry"
                    and entry.state is ConfigEntryState.SETUP_ERROR
                    and entry.disabled_by is None
                    and not self._stopped
                ):
                    # The failed setup installed no update listener. Wait for
                    # HA to commit the reviewed options before retrying setup.
                    self.hass.loop.call_soon(self._reload_repaired_entry, entry)
                return result
        return self._show(
            "t300_restore_readonly", {vol.Optional("confirm"): bool}, error=error
        )

    @callback
    def _reload_repaired_entry(self, entry):
        entries = self.hass.config_entries
        if (
            not self.hass.is_stopping
            and entries.async_get_entry(entry.entry_id) is entry
            and entry.state is ConfigEntryState.SETUP_ERROR
            and entry.disabled_by is None
            and entry.data == self._revision.data
            and entry.options == self._reader
            and entry.unique_id == self._revision.unique_id
        ):
            entries.async_schedule_reload(entry.entry_id)

    def _can_reset(self):
        return (
            self._stopped
            and self.config_entry.disabled_by is not None
            and self.config_entry.options.get(CONF_T300_REFERENCE_STOPPED) is True
        )

    def _show(self, step, fields, suggested=None, error=None, summary=None):
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), suggested or {}
            ),
            description_placeholders=summary,
            errors={"base": error} if error else {},
        )

    def _main(self, error=None):
        fields = {
            vol.Optional(CONF_T300_READ_STRATEGY): _choices(
                CONF_T300_READ_STRATEGY, _PROFILES
            )
        }
        if self._can_reset():
            fields[vol.Optional(CONF_T300_REFERENCE_RESET)] = bool
        for flag, name in _INACTIVE.items():
            if flag in self._inactive:
                fields[vol.Optional(name)] = bool
        return self._show(
            "t300", fields, {CONF_T300_READ_STRATEGY: self._active}, error
        )

    async def async_step_t300(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._main()
        choice = user_input.get(CONF_T300_READ_STRATEGY, self._active)
        if user_input.get(CONF_T300_REFERENCE_RESET) is True:
            if not self._can_reset() or choice != self._active:
                return self._main("t300_reference_reset_requires_disabled")
            return self._save({**self._original, CONF_T300_REFERENCE_STOPPED: False})
        if self._stopped:
            return self._main("t300_reference_stopped")
        removed = {
            flag for flag in self._inactive if user_input.get(_INACTIVE[flag]) is True
        }
        if removed:
            if choice != self._active:
                return self._main("t300_keep_profile")
            return self._save(remove_inactive_flags(self._original, removed))
        if choice == T300_READ_ESPHOME_REFERENCE:
            return await self.async_step_t300_read()
        if self._basic:
            if self._grants.settings:
                return await self.async_step_t300_permissions()
            return self._save(self._original)
        options = with_reader_profile(self._without_legacy_flags(), basic=True)
        options.pop(CONF_T300_CONTROL_SETTINGS, None)
        return await self._review(options)

    async def async_step_t300_permissions(self, user_input=None):
        """Basic can keep or revoke each existing permission, never add one."""
        fields = {}
        if self._grants.settings:
            fields[vol.Optional(_REMOVE_D04)] = bool
        if user_input is None:
            return self._show("t300_permissions", fields)
        options = dict(self._original)
        if user_input.get(_REMOVE_D04) is True:
            options[CONF_T300_LEGIONELLA_CONTROL] = False
        return await self._review(options)

    async def async_step_t300_read(self, user_input=None):
        """Only preselect rights already effective in this extended profile."""
        key = CONF_T300_CONTROL_SETTINGS
        recovery = CONF_T300_REFERENCE_RECOVERY
        active = frozenset() if self._basic else self._grants.settings
        fields = {
            vol.Optional(key): _choices(key, _MENU_ORDER, multiple=True),
            vol.Optional(_ALL): bool,
            vol.Optional(recovery): bool,
        }
        suggested = {key: sorted(active), recovery: self._recovery}
        if user_input is None:
            return self._show("t300_read", fields, suggested)
        selected = user_input.get(key, suggested[key])
        if len(set(selected)) != len(selected):
            return self._show("t300_read", fields, suggested, "invalid_input")
        grants = SETTING_KEYS if user_input.get(_ALL) is True else frozenset(selected)
        retry = user_input.get(recovery, self._recovery)
        if not self._basic and grants == active and retry == self._recovery:
            return self._save(self._original)
        options = with_reader_profile(self._without_legacy_flags())
        options[key] = sorted(grants)
        if retry or recovery in options:
            options[recovery] = retry
        return await self._review(options)

    def _without_legacy_flags(self):
        options = dict(self._original)
        for key in _LEGACY:
            if key in options:
                options[key] = False
        return options

    async def _review(self, options):
        proposed = configured_permissions(options)
        if proposed == self._grants:
            return self._save(options)
        self._proposed = proposed
        self._pending = options
        return await self.async_step_t300_controls()

    async def async_step_t300_controls(self, user_input=None):
        """Confirm the frozen selection. Never accept grants from this step."""
        before, after = self._grants, self._proposed
        fields = {vol.Optional("confirm"): bool}
        if user_input is not None and all(user_input.get(k) is True for k in fields):
            return self._save(self._pending)
        summary = {
            key: _summary(key in before.settings, key in after.settings)
            for key in _MENU_ORDER
        }
        return self._show(
            "t300_controls",
            fields,
            error="confirmation_required" if user_input is not None else None,
            summary=summary,
        )

    def _save(self, options):
        entry = self.config_entry
        if not self._revision.matches(entry):
            return self.async_abort(reason="options_changed")
        if options != self._original and t300_acquiring(entry):
            return self._main("t300_acquisition_active")
        return self.async_create_entry(data=options)
