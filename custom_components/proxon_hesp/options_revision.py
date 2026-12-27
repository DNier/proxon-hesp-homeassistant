"""Keep a settings review bound to the HA entry and receiver that opened it."""

from copy import deepcopy

from homeassistant.config_entries import ConfigEntry, ConfigEntryState


def _loaded_runtime(entry: ConfigEntry):
    # A reload can replace the owner without editing the saved settings.
    if entry.state is ConfigEntryState.LOADED:
        return getattr(entry, "runtime_data", None)
    return None


class OptionsRevision:
    """Reject an interrupted review even after a change was undone."""

    def __init__(self, entry: ConfigEntry) -> None:
        # HA replaces the mappings on real edits, even within one clock tick.
        # Compare values too, since nested option lists can change in place.
        self._options = entry.options
        self._data = entry.data
        self.options = deepcopy(dict(entry.options))
        self.data = deepcopy(dict(entry.data))
        self.unique_id = entry.unique_id
        self._disabled_by = entry.disabled_by
        self._modified_at = entry.modified_at
        self._runtime = _loaded_runtime(entry)

    def matches(self, entry: ConfigEntry) -> bool:
        return (
            entry.options is self._options
            and entry.data is self._data
            and entry.modified_at == self._modified_at
            and _loaded_runtime(entry) is self._runtime
            and entry.unique_id == self.unique_id
            and entry.disabled_by == self._disabled_by
            and entry.options == self.options
            and entry.data == self.data
        )
