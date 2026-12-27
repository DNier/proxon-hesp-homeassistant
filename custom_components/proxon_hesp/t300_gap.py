"""Compare complete T300 0038 settings across gaps in observed block readings."""

from copy import deepcopy
from datetime import datetime, timedelta

from .t300_settings import SETTINGS

_MIN_GAP = timedelta(minutes=5)
_FIELDS = {item.data_key: item for item in SETTINGS.values()}


def minimum_gap(interval: timedelta) -> timedelta:
    """Common threshold for comparing settings and observing clock recovery."""
    return max(_MIN_GAP, 3 * interval)


def _valid(key: str, value: object) -> bool:
    """Use read limits, not the narrower range allowed for control."""
    field = _FIELDS[key]
    if field.kind == "flag":
        return type(value) is bool
    if field.kind == "minutes":
        return type(value) is int and field.valid_read(value)
    if type(value) not in (int, float) or not 5 <= value <= 80:
        return False
    return field.decode(round(value * field.scale)) == value


def _snapshot(data: dict) -> dict | None:
    if data.get("software") != "0038" or not all(
        _valid(k, data.get(k)) for k in _FIELDS
    ):
        return None
    return {k: data[k] for k in _FIELDS}


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


class SettingsGap:
    """Retain one baseline and at most one unresolved difference per field."""

    def __init__(self) -> None:
        self._last: datetime | None = None
        self._values: dict = {}
        self._changes: dict[str, dict] = {}
        self._seen: tuple = ()

    @property
    def attributes(self) -> dict:
        return {"changed_count": len(self._changes), "changes": deepcopy(self._changes)}

    def matches(self, data: dict) -> bool:
        """A command notification cannot turn a readback into a new baseline."""
        return self._seen == tuple(data.get(k) for k in _FIELDS)

    def invalidate(self) -> None:
        """Do not attribute a known intervening edit to a subsequent gap."""
        self._last = None
        self._values = {}

    def observe(self, at: datetime, data: dict, interval: timedelta) -> bool | None:
        """Only compare complete observations, without inferring the cause."""
        # Duplicate listener notifications for a partial poll must not
        # invalidate the last complete pre-gap comparison point.
        self._seen = tuple(data.get(k) for k in _FIELDS)
        values = _snapshot(data)
        if data.get("software") != "0038" or (self._last and at < self._last):
            self.invalidate()
            self._changes.clear()
        if values is None:
            return None

        gap = self._last is not None and at - self._last >= minimum_gap(interval)
        for key, current in values.items():
            previous = self._changes.get(key)
            if previous is not None:
                # The original pair is historical. Keep it until the setting
                # returns, even if a later gap affects an unrelated setting.
                if current == previous["before"]:
                    del self._changes[key]
            elif gap and self._values[key] != current:
                self._changes[key] = {
                    "before": self._values[key],
                    "after": current,
                    "last_before": self._last.isoformat(),
                    "first_after": at.isoformat(),
                }
        self._last, self._values = at, values
        return bool(self._changes)

    def dump(self) -> dict:
        if self._last is None:
            return {}
        return {
            "time": self._last.isoformat(),
            "settings": {"software": "0038", **self._values},
            "changes": deepcopy(self._changes),
        }

    def restore(self, history: dict) -> None:
        """Treat unknown, partial or inconsistent restore data as a cold start."""
        stamp = _timestamp(history.get("time"))
        data, changes = history.get("settings"), history.get("changes")
        if stamp is None or not isinstance(data, dict) or not isinstance(changes, dict):
            return
        values = _snapshot(data)
        if values is None:
            return
        for key, pair in changes.items():
            if (
                key not in _FIELDS
                or not isinstance(pair, dict)
                or pair.keys() != {"before", "after", "last_before", "first_after"}
            ):
                return
            start = _timestamp(pair["last_before"])
            end = _timestamp(pair["first_after"])
            if (
                start is None
                or end is None
                or end > stamp
                or end - start < _MIN_GAP
                or not _valid(key, pair["before"])
                or not _valid(key, pair["after"])
                or pair["before"] in (pair["after"], values[key])
            ):
                return
        self._last, self._values, self._changes = stamp, values, deepcopy(changes)
