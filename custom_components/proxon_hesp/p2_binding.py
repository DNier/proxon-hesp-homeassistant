"""Keep P2 display and control consent on the selected HA entry and gateway."""

import hashlib
import json

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback

from .const import (
    BDE_CONTROL_OPTIONS,
    CONF_AUTO_CLOCK_SYNC,
    CONF_BDE_AUTO_READ,
    CONF_P2_BINDING,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    CONF_RECONNECT_CLOCK_SYNC,
)


def binding_for(entry: ConfigEntry) -> str:
    """Compare the exact saved identity locally, without resolving the host."""
    identity = [
        entry.entry_id,
        entry.unique_id,
        entry.data.get(CONF_PROFILE),
        entry.data.get(CONF_HOST),
        entry.data.get(CONF_PORT),
    ]
    return hashlib.sha256(
        json.dumps(identity, separators=(",", ":")).encode()
    ).hexdigest()


def binding_matches(entry: ConfigEntry) -> bool:
    """Older versions did not persist a binding. Setup pins those selections."""
    if CONF_P2_BINDING not in entry.options:
        return True
    return entry.options[CONF_P2_BINDING] == binding_for(entry)


def without_write_permissions(options):
    """Clear control grants, automatic reads and clock preferences together."""
    exclude = {
        *BDE_CONTROL_OPTIONS.values(),
        CONF_BDE_AUTO_READ,
        CONF_AUTO_CLOCK_SYNC,
        CONF_RECONNECT_CLOCK_SYNC,
        CONF_P2_BINDING,
    }
    return {k: v for k, v in options.items() if k not in exclude}


def without_p2_selection(options):
    """The reference display alone also enables manual clock correction."""
    remaining = without_write_permissions(options)
    remaining.pop(CONF_P2_REFERENCE_DISPLAY, None)
    return remaining


@callback
def reconcile_selection(
    hass: HomeAssistant, entry: ConfigEntry, *, moved: bool, journal=None
) -> None:
    """Keep legacy consent only if available evidence agrees on the endpoint."""
    options = entry.options
    if moved or not binding_matches(entry):
        updated = without_p2_selection(options)
    elif (
        CONF_P2_BINDING not in options
        and options.get(CONF_P2_REFERENCE_DISPLAY) is True
    ):
        # An unreadable record is not evidence that this is a first setup.
        if journal is None or journal.error:
            return
        if journal.record is not None and not journal.record.matches(entry):
            updated = without_p2_selection(options)
        else:
            updated = {**options, CONF_P2_BINDING: binding_for(entry)}
    else:
        return
    if updated != options:
        hass.config_entries.async_update_entry(entry, options=updated)
