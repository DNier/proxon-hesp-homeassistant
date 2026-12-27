"""Validate a proposed T300 connection against local history before saving it."""

from copy import deepcopy
from types import SimpleNamespace

from homeassistant.config_entries import ConfigEntryState

from .const import (
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_REFERENCE_STOPPED,
)
from .t300_permissions import configured_permissions


class T300BindingChange:
    """Keep the original entry intact until the proposed binding is proven safe."""

    def __init__(self, entry, proposed):
        self.entry = entry
        self._original = dict(entry.data)
        self._disabled = entry.disabled_by
        self._title = entry.title
        self._state = entry.state
        self._runtime = getattr(entry, "runtime_data", None)
        self._candidate = SimpleNamespace(
            domain=entry.domain,
            entry_id=entry.entry_id,
            unique_id=entry.unique_id,
            data=dict(proposed),
            options=deepcopy(dict(entry.options)),
        )

    def _current(self, hass) -> bool:
        entry = self.entry
        return (
            not hass.is_stopping
            and hass.config_entries.async_get_entry(entry.entry_id) is entry
            and entry.state == self._state
            and entry.state
            not in (
                ConfigEntryState.SETUP_IN_PROGRESS,
                ConfigEntryState.UNLOAD_IN_PROGRESS,
                ConfigEntryState.FAILED_UNLOAD,
            )
            and getattr(entry, "runtime_data", None) is self._runtime
            and entry.unique_id == self._candidate.unique_id
            and entry.title == self._title
            and entry.data == self._original
            and entry.options == self._candidate.options
            and entry.disabled_by == self._disabled
        )

    async def error(self, hass) -> str | None:
        """Check the target twice around a probe, never move or reset a ledger."""
        from .t300_control_setup import async_load_control_guard
        from .t300_write_guard import WriteGuardError

        if not self._current(hass):
            return "t300_binding_changed"
        try:
            # Use the same entry lock, marker validation and full ledger replay
            # as read-only setup. This path cannot create a missing journal.
            guard = await async_load_control_guard(hass, self._candidate)
            if not self._current(hass):
                return "t300_binding_changed"
            active = getattr(self._runtime, "reference_guard", None)
            if active is not None and (
                guard is None or guard.binding != active.binding
            ):
                return "t300_binding_locked"
            if guard is not None:
                # This also permits restoring the original binding after an
                # earlier reconfiguration failure. Any pending lock survives.
                return None
            # A stopped reader may be corrected. Check which permissions a
            # reset would restore, without changing the saved stop marker.
            options = dict(self._candidate.options)
            if options.get(CONF_T300_REFERENCE_STOPPED) is True:
                options[CONF_T300_REFERENCE_STOPPED] = False
            if (
                configured_permissions(options).settings
                or options.get(CONF_T300_LEGIONELLA_CONTROL)
                or options.get(CONF_T300_CLOCK_MINUTE_QUALIFICATION)
            ):
                return "t300_revoke_before_move"
        except WriteGuardError, ValueError:
            return "t300_binding_locked"
        return None
