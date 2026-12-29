"""Choose T300 features directly. Keep saved reader settings internal."""

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_T300_CLOCK_AUTO_SYNC,
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_CONTROL_SETTINGS,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_RECOVERY,
    CONF_T300_REFERENCE_RESET,
    CONF_T300_REFERENCE_STOPPED,
    T300_CLOCK_CHECKS,
    T300_READ_ESPHOME_COMBINED,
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
    runtime_strategy,
    with_reader_profile,
)
from .t300_settings import SETTINGS

_EXTRA = "t300_extra_readings"
_MENU_ORDER = sorted(SETTING_KEYS, key=lambda key: SETTINGS[key].menu)
_LEGACY = (CONF_T300_LEGIONELLA_CONTROL, CONF_T300_CLOCK_MINUTE_QUALIFICATION)
_ALL = "t300_select_all"
_INACTIVE = {
    CONF_T300_CLOCK_MINUTE_QUALIFICATION: "remove_clock_minute",
    CONF_T300_LEGIONELLA_CONTROL: "remove_inactive_legionella",
}


def t300_acquiring(entry) -> bool:
    """Do not interrupt an opted-in reference recording via an options reload."""
    runtime = getattr(entry, "runtime_data", None)
    acquisition = getattr(runtime, "acquisition", None)
    return acquisition is not None and acquisition.recording


def _settings_selector():
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=_MENU_ORDER,
            translation_key=CONF_T300_CONTROL_SETTINGS,
            multiple=True,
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
        # A basic reader cannot use D06. A dormant value from an older
        # configuration must not start extra reads when the profile changes.
        self._checks = {
            key: not self._basic and self._original.get(key) is True
            for key in T300_CLOCK_CHECKS
        }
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
        if self._stopped:
            fields = (
                {vol.Optional(CONF_T300_REFERENCE_RESET): bool}
                if self._can_reset()
                else {}
            )
            return self._show(
                "t300",
                fields,
                error=error or (None if fields else "t300_reference_stopped"),
            )
        fields = {
            vol.Optional(_EXTRA): bool,
            vol.Optional(CONF_T300_CONTROL_SETTINGS): _settings_selector(),
            vol.Optional(_ALL): bool,
            vol.Optional(CONF_T300_REFERENCE_RECOVERY): bool,
            **{vol.Optional(key): bool for key in T300_CLOCK_CHECKS},
            vol.Optional(CONF_T300_CLOCK_AUTO_SYNC): bool,
        }
        for flag, name in _INACTIVE.items():
            if flag in self._inactive:
                fields[vol.Optional(name)] = bool
        return self._show(
            "t300",
            fields,
            {
                _EXTRA: not self._basic,
                CONF_T300_CONTROL_SETTINGS: sorted(self._grants.settings),
                CONF_T300_REFERENCE_RECOVERY: self._recovery,
                **self._checks,
                CONF_T300_CLOCK_AUTO_SYNC: self._grants.clock_sync,
            },
            error,
        )

    async def async_step_t300(self, user_input=None) -> ConfigFlowResult:
        if user_input is None:
            return self._main()
        if self._stopped:
            if self._can_reset() and user_input.get(CONF_T300_REFERENCE_RESET) is True:
                return self._save(
                    {**self._original, CONF_T300_REFERENCE_STOPPED: False}
                )
            return self._main("t300_reference_stopped")

        key = CONF_T300_CONTROL_SETTINGS
        recovery = CONF_T300_REFERENCE_RECOVERY
        active = self._grants.settings
        selected = user_input.get(key, active)
        if len(set(selected)) != len(selected):
            return self._main("invalid_input")
        grants = SETTING_KEYS if user_input.get(_ALL) is True else frozenset(selected)
        retry = user_input.get(recovery, self._recovery)
        extra = user_input.get(_EXTRA, not self._basic)
        # Read-only checks are independent of "select all" and old D06 flags.
        checks = {
            name: user_input[name]
            for name in T300_CLOCK_CHECKS
            if name in user_input and user_input[name] != self._checks[name]
        }
        checking = any((self._checks | checks).values())
        if checking:
            extra = True
        sync = CONF_T300_CLOCK_AUTO_SYNC
        requested = user_input.get(sync, self._grants.clock_sync)
        if requested and not (grants and checking):
            if not self._grants.clock_sync:
                return self._main("t300_clock_auto_requirements")
            requested = False
        # A dormant flag on a reader must not become a write permission
        # when a setting or a clock check is enabled later.
        if requested != (self._original.get(sync) is True):
            checks[sync] = requested
        # Clearing the readings checkbox alone cannot change a reader still
        # required by enabled features. Preserve its exact legacy options.
        if not self._basic and (grants or retry):
            extra = True
        unchanged = (grants, retry, extra) == (active, self._recovery, not self._basic)
        removed = {
            flag for flag in self._inactive if user_input.get(_INACTIVE[flag]) is True
        }
        if removed:
            if not unchanged or checks:
                return self._main("t300_keep_profile")
            return self._save(remove_inactive_flags(self._original, removed))
        if unchanged and (
            not requested
            or runtime_strategy(self._original) == T300_READ_ESPHOME_COMBINED
        ):
            # Saving unchanged options preserves legacy entries.
            return await self._review({**self._original, **checks})

        if not (extra or grants or retry):
            if self._basic:
                # The only active setting of an old basic reader can be D04.
                options = dict(self._original)
                if active:
                    options[CONF_T300_LEGIONELLA_CONTROL] = False
            else:
                options = with_reader_profile(self._without_legacy_flags(), basic=True)
                options.pop(key, None)
        else:
            options = with_reader_profile(self._without_legacy_flags())
            options[key] = sorted(grants)
        if retry or recovery in options:
            options[recovery] = retry
        if self._basic:
            for name in T300_CLOCK_CHECKS:
                options.pop(name, None)
        return await self._review({**options, **checks})

    def _without_legacy_flags(self):
        options = dict(self._original)
        for key in _LEGACY:
            if key in options:
                options[key] = False
        return options

    async def _review(self, options):
        proposed = configured_permissions(options)
        if proposed == self._grants and not (
            proposed.clock_sync
            and any(
                options.get(key) != self._original.get(key) for key in T300_CLOCK_CHECKS
            )
        ):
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
        for key in T300_CLOCK_CHECKS:
            summary[key] = _summary(
                before.clock_sync and self._checks[key],
                after.clock_sync and self._pending.get(key) is True,
            )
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
