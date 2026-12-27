"""Check a P2 endpoint change against the entry's durable write interlocks."""

from types import SimpleNamespace

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT

from .bde_journal import BdeJournal
from .clock_journal import ClockJournal
from .p2_capture_retention import stored_captures


class P2BindingChange:
    """Keep the original binding throughout both checks and the receive probe."""

    def __init__(self, entry, proposed):
        self.entry = entry
        self._title = entry.title
        self._data = entry.data
        self._options = entry.options
        self._disabled = entry.disabled_by
        self._state = entry.state
        self._runtime = getattr(entry, "runtime_data", None)
        self._reviewed = None
        self._accepted = None
        self._candidate = SimpleNamespace(
            entry_id=entry.entry_id,
            unique_id=entry.unique_id,
            data=dict(proposed),
        )

    def capture_error(self, hass) -> str | None:
        """Check the same recordings before probing and immediately before saving."""
        if self._state == ConfigEntryState.LOADED:
            manual, event = self._runtime.capture, self._runtime.event_capture
        elif parked := stored_captures(hass, self.entry):
            manual, event = parked
        else:
            return None
        if manual.reason == "recording" or event.status == "recording":
            return "p2_capture_active"
        if not (
            manual.started
            or event.capture.started
            or event.previous_captures
            or event.ring
        ):
            return None
        # A new window (even one that already ended during the probe) needs
        # fresh consent. Ordinary traffic advances the rolling buffer forever.
        current = (manual.window_token, event.capture.window_token, bool(event.ring))
        if self._accepted == current:
            return None
        self._reviewed = current
        return "p2_capture_backup"

    def accept_reviewed_captures(self) -> None:
        """Acknowledge only what was present when the question was shown."""
        self._accepted = self._reviewed

    def _idle(self, hass) -> bool:
        entry = self.entry
        if (
            hass.is_stopping
            or hass.config_entries.async_get_entry(entry.entry_id) is not entry
            or entry.state != self._state
            or entry.state
            in (
                ConfigEntryState.SETUP_IN_PROGRESS,
                ConfigEntryState.UNLOAD_IN_PROGRESS,
                ConfigEntryState.FAILED_UNLOAD,
            )
            or entry.unique_id != self._candidate.unique_id
            or entry.title != self._title
            or entry.data != self._data
            or entry.options != self._options
            or entry.disabled_by != self._disabled
            or getattr(entry, "runtime_data", None) is not self._runtime
        ):
            return False
        if entry.state != ConfigEntryState.LOADED:
            return True
        rt = self._runtime
        return (
            rt is not None
            and rt.host == entry.data.get(CONF_HOST)
            and rt.port == entry.data.get(CONF_PORT)
            and rt._clock_pending is None
            and rt.clock._worker is None
            and rt._bde_session.pending is None
            and not rt._bde_session._settling
        )

    async def allowed(self, hass) -> bool:
        """Validate stored evidence even for unloaded and disabled entries."""
        if not self._idle(hass):
            return False
        panel = BdeJournal()
        await panel.open(hass, self._candidate)
        if panel.error or (
            panel.record
            and panel.record.unresolved
            and not panel.record.matches(self._candidate)
        ):
            return False
        # Calendar setup checks the binding even for completed attempts.
        # Opening against the candidate lets a misplaced entry return home.
        clock = ClockJournal()
        await clock.open(hass, self._candidate)
        if clock.error or not self._idle(hass):
            return False
        if self._state != ConfigEntryState.LOADED:
            return True
        # A concurrent reservation may have finished during disk I/O. Also
        # refuse to discard a live interlock if its file has disappeared.
        active = self._runtime._bde_session.journal
        calendar = self._runtime.clock.journal
        if active.error or active.record != panel.record:
            return False
        if calendar.error:
            return clock.record is not None and not clock.record.matches(self.entry)
        return calendar.record == clock.record
