"""T300 options. Map a small set of user choices to the existing wire profiles."""

import voluptuous as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers import selector

from .const import (
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_RECOVERY,
    CONF_T300_REFERENCE_RESET,
    CONF_T300_REFERENCE_STOPPED,
    T300_READ_ESPHOME_CLOCK,
    T300_READ_ESPHOME_COMBINED,
    T300_READ_ESPHOME_D04,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_ESPHOME_TARGET,
    T300_READ_STANDARD,
)

# Only the options flow knows this group. Never store it as a read strategy.
_INDIVIDUAL = "individual"
_MAIN = (
    T300_READ_STANDARD,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_ESPHOME_COMBINED,
    _INDIVIDUAL,
)
_SPECIAL = (
    T300_READ_ESPHOME_TARGET,
    T300_READ_ESPHOME_D04,
    T300_READ_ESPHOME_CLOCK,
    T300_READ_STANDARD,
)
_PERMISSIONS = (CONF_T300_LEGIONELLA_CONTROL, CONF_T300_CLOCK_MINUTE_QUALIFICATION)


def t300_acquiring(entry) -> bool:
    """Do not interrupt an opted-in reference recording via an options reload."""
    runtime = getattr(entry, "runtime_data", None)
    acquisition = getattr(runtime, "acquisition", None)
    return acquisition is not None and acquisition.recording


def _profiles(choices):
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(choices),
            translation_key="t300_read_strategy" if choices == _MAIN else "t300_single",
            mode=selector.SelectSelectorMode.LIST,
        )
    )


class T300OptionsFlow(OptionsFlow):
    """Keep inactive permissions separate from the active profile."""

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        self._original = dict(self.config_entry.options)
        self._endpoint = dict(self.config_entry.data)
        self._current = self._original.get(CONF_T300_READ_STRATEGY, T300_READ_STANDARD)
        self._active = self._current
        if self._current not in _MAIN or (
            self._current == T300_READ_STANDARD
            and any(self._original.get(k) is True for k in _PERMISSIONS)
        ):
            self._active = _INDIVIDUAL
        return await self.async_step_t300(user_input)

    def _can_reset(self):
        return (
            self.config_entry.disabled_by is not None
            and self.config_entry.options.get(CONF_T300_REFERENCE_STOPPED) is True
        )

    def _show(self, step, fields, suggested=None, error=None):
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), suggested or {}
            ),
            errors={"base": error} if error else {},
        )

    def _main(self, error=None):
        fields = {vol.Optional(CONF_T300_READ_STRATEGY): _profiles(_MAIN)}
        if self._can_reset():
            fields[vol.Optional(CONF_T300_REFERENCE_RESET)] = bool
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
            return self._save(self._current, {CONF_T300_REFERENCE_STOPPED: False})
        if choice == _INDIVIDUAL:
            return await self.async_step_t300_single()
        if choice == T300_READ_ESPHOME_REFERENCE:
            return await self.async_step_t300_read()
        if choice == T300_READ_ESPHOME_COMBINED:
            if self._current != choice:
                return await self.async_step_t300_controls()
            return self._save(choice)
        # Standard uses its saved permissions directly. A switch back to
        # read-only must never silently reactivate either permission.
        if any(self._original.get(k) is True for k in _PERMISSIONS):
            return await self.async_step_t300_revoke()
        return self._save(T300_READ_STANDARD)

    async def async_step_t300_read(self, user_input=None):
        key = CONF_T300_REFERENCE_RECOVERY
        if user_input is not None:
            return self._save(T300_READ_ESPHOME_REFERENCE, user_input)
        return self._show(
            "t300_read",
            {vol.Optional(key): bool},
            {key: self._original.get(key) is True},
        )

    async def async_step_t300_single(self, user_input=None):
        if not user_input or CONF_T300_READ_STRATEGY not in user_input:
            previous = {}
            if self._active == _INDIVIDUAL and self._current in _SPECIAL:
                previous[CONF_T300_READ_STRATEGY] = self._current
            return self._show(
                "t300_single",
                {vol.Optional(CONF_T300_READ_STRATEGY): _profiles(_SPECIAL)},
                previous,
                "select_permission" if user_input is not None else None,
            )
        choice = user_input[CONF_T300_READ_STRATEGY]
        if choice == T300_READ_STANDARD:
            return await self.async_step_t300_permissions()
        if choice == T300_READ_ESPHOME_D04:
            return await self.async_step_t300_d04()
        if choice == T300_READ_ESPHOME_CLOCK:
            return await self.async_step_t300_clock()
        if choice == T300_READ_ESPHOME_TARGET and self._current == choice:
            return self._save(choice)
        return await self.async_step_t300_target()

    async def async_step_t300_target(self, user_input=None):
        return self._confirm("t300_target", T300_READ_ESPHOME_TARGET, user_input)

    async def async_step_t300_permissions(self, user_input=None):
        if user_input is not None:
            return self._save(
                T300_READ_STANDARD, {k: user_input.get(k, False) for k in _PERMISSIONS}
            )
        return self._show(
            "t300_permissions",
            {vol.Optional(k): bool for k in _PERMISSIONS},
            {
                k: self._current == T300_READ_STANDARD and self._original.get(k) is True
                for k in _PERMISSIONS
            },
        )

    async def async_step_t300_d04(self, user_input=None):
        return self._confirm(
            "t300_d04",
            T300_READ_ESPHOME_D04,
            user_input,
            CONF_T300_LEGIONELLA_CONTROL,
            "t300_d04_permission_required",
        )

    async def async_step_t300_clock(self, user_input=None):
        return self._confirm(
            "t300_clock",
            T300_READ_ESPHOME_CLOCK,
            user_input,
            CONF_T300_CLOCK_MINUTE_QUALIFICATION,
            "t300_clock_permission_required",
        )

    async def async_step_t300_controls(self, user_input=None):
        return self._confirm("t300_controls", T300_READ_ESPHOME_COMBINED, user_input)

    async def async_step_t300_revoke(self, user_input=None):
        return self._confirm("t300_revoke", T300_READ_STANDARD, user_input)

    def _confirm(
        self, step, strategy, data, key="confirm", error="confirmation_required"
    ):
        if data is not None and data.get(key) is True:
            if key in _PERMISSIONS:
                return self._save(strategy, {key: True})
            if strategy == T300_READ_STANDARD:
                return self._save(strategy, dict.fromkeys(_PERMISSIONS, False))
            return self._save(strategy)
        return self._show(
            step, {vol.Optional(key): bool}, error=error if data is not None else None
        )

    def _save(self, strategy, updates=None):
        entry = self.config_entry
        if self._original != entry.options or self._endpoint != entry.data:
            return self.async_abort(reason="options_changed")
        options = dict(entry.options)
        if strategy != T300_READ_STANDARD or CONF_T300_READ_STRATEGY in options:
            options[CONF_T300_READ_STRATEGY] = strategy
        for key, value in (updates or {}).items():
            if value is True or key in options:
                options[key] = value
        options.pop(CONF_T300_REFERENCE_RESET, None)
        if options != self._original and t300_acquiring(entry):
            return self._main("t300_acquisition_active")
        return self.async_create_entry(data=options)
