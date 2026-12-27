"""Transfer bounded P2 recordings across reloads in this HA process only."""

from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .capture import Capture
from .const import DOMAIN
from .event_capture import EventCapture
from .p2_binding import binding_for

if TYPE_CHECKING:
    from .coordinator import ProxonRuntime

_RECORDINGS = f"{DOMAIN}.p2_recordings"


def stored_captures(
    hass: HomeAssistant, entry: ConfigEntry
) -> tuple[Capture, EventCapture] | None:
    """Only the same entry, device identity, profile and gateway can resume."""
    saved = hass.data.get(_RECORDINGS, {}).get(entry.entry_id)
    if saved is not None and saved[0] == binding_for(entry):
        return saved[1]
    return None


def forget_captures(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A removed entry or a confirmed move must not leave raw data behind."""
    hass.data.get(_RECORDINGS, {}).pop(entry.entry_id, None)


def retain_captures(runtime: ProxonRuntime, entry: ConfigEntry | None) -> None:
    """Move the recordings, never a timer, listener, pre-roll or detector state."""
    manual, events = runtime.capture, runtime.event_capture
    manual.on_change = events.on_change = events.capture.on_change = None
    manual.stop("disconnected")
    events.disconnect()
    if not manual.size and not manual.observations:
        manual.clear()
    if entry is None or runtime.p2_binding != binding_for(entry):
        manual.clear()
        events.clear()
        return
    if manual.reason == "idle" and events.capture.reason == "idle":
        return
    # Keep one bounded pair per entry. A retired runtime must not be able to
    # clear recordings in the next one via a stale button or diagnostic call.
    runtime.capture = Capture(manual.duration)
    runtime.event_capture = EventCapture()
    runtime.hass.data.setdefault(_RECORDINGS, {})[entry.entry_id] = (
        runtime.p2_binding,
        (manual, events),
    )


def restore_captures(runtime: ProxonRuntime, entry: ConfigEntry) -> None:
    """Restore before starting reception, including after a failed setup."""
    if runtime.p2_binding != binding_for(entry):
        return
    pair = stored_captures(runtime.hass, entry)
    forget_captures(runtime.hass, entry)
    if pair is None:
        return
    manual, events = pair
    manual.duration = runtime.capture.duration
    events.configure(runtime.event_capture.enabled)
    manual.on_change = events.on_change = events.capture.on_change = (
        runtime._notify_diagnostics
    )
    runtime.capture, runtime.event_capture = pair
