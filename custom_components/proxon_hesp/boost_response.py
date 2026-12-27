"""Short passive P2 fan observations around 01F8 changes. Never a write guard."""

from dataclasses import dataclass, field
from math import isfinite
from uuid import uuid4

from .boost_timing import MAX_FLAG_INTERVAL
from .hesp.bde_transaction import BoostReceipt
from .hesp.decoder import BDE_BOOST_KEY, Reading

_FLAG = "intensive_ventilation"
# In the recorded P2 rotation these precede 01F8. Subsequent 00E1, 00C9
# and 00D7 belong to that same rotation, even if a TCP read contains several.
_LEADING = {
    "raw_051c": "compressor_rpm",
    "controller_fan_level": "controller_fan_level",
}
_PAIRS = {
    "fan_speeds": ("fan_supply_rpm", "fan_extract_rpm"),
    "fan_controls": ("fan_supply_control", "fan_extract_control"),
}
_TRAILING = {"fan_level": ("fan_level",), **_PAIRS}
# Conservative receipt windows for the observed ~4.9 s rotation. Losing
# an adjacent flag must not attach its readings to the previous transition.
# These are association limits, never deadlines for sending to the device.
_LEAD_LIMIT = {"compressor_rpm": 2.25, "controller_fan_level": 1.0}
_FOLLOW_LIMIT = {"fan_level": 1.0, "fan_speeds": 2.0, "fan_controls": 2.0}
_MIN_INTERVAL = 3.5


@dataclass(slots=True)
class _Sample:
    at: float
    active: bool
    values: dict = field(default_factory=dict)
    conflicts: set[str] = field(default_factory=set)
    operation: tuple[str, BoostReceipt] | None = None

    def add(self, key: str, value) -> None:
        # Never choose between contradictory samples in one rotation.
        if key in self.values and self.values[key] != value:
            self.conflicts.add(key)
            self.values[key] = None
        else:
            self.values[key] = value

    def export(self, edge: float) -> dict:
        return {
            "offset_s": round(self.at - edge, 6),
            "active": self.active,
            "requested": self.values.get("fan_level"),
            "controller": self.values.get("controller_fan_level"),
            "compressor_rpm": self.values.get("compressor_rpm"),
            "supply_rpm": self.values.get("fan_supply_rpm"),
            "extract_rpm": self.values.get("fan_extract_rpm"),
            "supply_control_raw": self.values.get("fan_supply_control"),
            "extract_control_raw": self.values.get("fan_extract_control"),
            "conflicting_inputs": sorted(self.conflicts),
        }


class BoostFanResponse:
    """Hold only the last ON/OFF pair, from one continuous stream of flags."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._series: str | None = None
        self._previous: _Sample | None = None
        self._pending_direct: bool | None = None
        self._leading: dict[str, float] = {}
        self._pending = _Sample(0, False)
        self._closed = False
        self._last: float | None = None
        self._edges: dict[bool, list[_Sample]] = {}

    def observe(
        self, source: str, readings: list[Reading], received: float | None, now: float
    ) -> None:
        if (
            source not in (_FLAG, BDE_BOOST_KEY)
            and source not in _LEADING
            and source not in _TRAILING
        ):
            return
        if (
            received is None
            or not isfinite(received)
            or not 0 <= now - received <= MAX_FLAG_INTERVAL
            or (self._last is not None and received < self._last)
        ):
            self.reset()
            return
        self._last = received
        values = {r.key: r.value for r in readings}
        if source in _LEADING:
            self._closed = True
            key = _LEADING[source]
            self._leading.setdefault(key, received)
            self._pending.add(key, values.get(key))
        elif source in (_FLAG, BDE_BOOST_KEY):
            active = values.get(source)
            if type(active) is not bool:
                self.reset()
                return
            # A direct reply can lead its cyclic flag, but never defines an
            # edge. A reversal back before that flag breaks the entire pair.
            if self._pending_direct is not None and active != self._pending_direct:
                self.reset()
                self._last = received
            if source == BDE_BOOST_KEY:
                if self._previous is not None and active != self._previous.active:
                    self._pending_direct = active
                    self._closed = True
                return
            self._pending_direct = None
            self._flag(received, active)
        elif self._closed:
            # A trailing report after the next leading fields, but without
            # a valid flag between them, cannot be assigned to either side.
            self._leading.clear()
            self._pending = _Sample(0, False)
        elif (
            self._previous is not None
            and received - self._previous.at <= _FOLLOW_LIMIT[source]
        ):
            for key in _TRAILING[source]:
                self._previous.add(key, values.get(key))

    def _flag(self, received: float, active: bool) -> None:
        current = _Sample(received, active)
        for key, stamp in self._leading.items():
            if received - stamp <= _LEAD_LIMIT[key]:
                current.add(key, self._pending.values[key])
                if key in self._pending.conflicts:
                    current.conflicts.add(key)
        self._leading.clear()
        self._pending = _Sample(0, False)
        self._closed = False
        previous, self._previous = self._previous, current
        if (
            previous is None
            or not _MIN_INTERVAL <= received - previous.at <= MAX_FLAG_INTERVAL
        ):
            self._series = None
            self._edges.clear()
        elif previous.active != active:
            if active:
                self._edges.clear()
            self._edges[active] = [previous, current]
        elif active in self._edges and len(self._edges[active]) < 4:
            self._edges[active].append(current)

    def bind(self, operation_id: str, receipt: BoostReceipt) -> None:
        """Associate only the exact flag delivery, never the latest state alone."""
        samples = self._edges.get(receipt.active)
        if (
            samples
            and self._previous is not None
            and self._pending_direct is None
            and self._previous.active is receipt.active
            and samples[1].at == receipt.flag
            and samples[1].operation is None
        ):
            samples[1].operation = (operation_id, receipt)

    def series(self, now: float) -> str | None:
        """Bind even a pre-trial export to this uninterrupted series of flags."""
        if not self._current(now):
            return None
        if self._series is None:
            self._series = uuid4().hex
        return self._series

    def _fresh(self, now: float) -> bool:
        return bool(self._edges) and self._current(now)

    def _current(self, now: float) -> bool:
        return (
            self._previous is not None
            and self._pending_direct is None
            and 0 <= now - self._previous.at <= MAX_FLAG_INTERVAL
        )

    def operations(self, now: float) -> dict | None:
        """Bounded, in-memory association. No raw frames or HA user context."""
        if not self._fresh(now):
            return None
        operations = {}
        for active, samples in self._edges.items():
            if not (operation := samples[1].operation):
                continue
            operation_id, receipt = operation
            operations["on" if active else "off"] = {
                "operation_id": operation_id,
                "preset_minutes": receipt.minutes,
                "previous": not active,
                "readback": active,
                "ms_from_set": {
                    key: round(1000 * (getattr(receipt, key) - receipt.dispatch), 3)
                    for key in (
                        "preset",
                        "previous",
                        "acknowledgement",
                        "flag",
                        "readback",
                        "confirmed",
                    )
                },
            }
        return operations or None

    def snapshot(self, now: float) -> dict | None:
        if not self._fresh(now):
            return None
        return {
            "on" if active else "off": [s.export(samples[1].at) for s in samples]
            for active, samples in self._edges.items()
        }
