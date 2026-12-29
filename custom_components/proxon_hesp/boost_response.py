"""Short passive P2 fan observations around 01F8 changes. Never a write guard."""

from dataclasses import dataclass, field
from math import isfinite
from uuid import uuid4

from .boost_timing import MAX_FLAG_INTERVAL
from .hesp.bde_feedback import NORMAL_VALVES
from .hesp.bde_transaction import BoostReceipt
from .hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    BDE_TARGET_KEY,
    Reading,
)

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
_DIRECT_LEVELS = (BDE_FAN_POINTS[0x0192], BDE_FAN_POINTS[0x019D])
# Conservative receipt windows for the observed ~4.9 s rotation. Losing
# an adjacent flag must not attach its readings to the previous transition.
# These are association limits, never deadlines for sending to the device.
_LEAD_LIMIT = {"compressor_rpm": 2.25, "controller_fan_level": 1.0}
_FOLLOW_LIMIT = {"fan_level": 1.0, "fan_speeds": 2.0, "fan_controls": 2.0}
_MIN_INTERVAL = 3.5

# These are fixed conditions for the first supervised Comfort trial only.
# Separate observations keep a reversion out of the two short edge traces.
_FIXED = {
    "operating_mode": "comfort",
    "target_temperature": 21.0,
    "raw_006c": NORMAL_VALVES.hex(),
}
_DIRECT = {BDE_MODE_KEY: "operating_mode", BDE_TARGET_KEY: "target_temperature"}
_CONTEXT = (*_FIXED, *_PAIRS["fan_speeds"])


class _TrialContext:
    """Track contradictions and missed rotations without retaining readings."""

    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._breaks = dict.fromkeys(_CONTEXT, 0)

    def _interrupt(self, key: str) -> None:
        self._last.pop(key, None)
        self._breaks[key] += 1

    def observe(
        self, source: str, readings: list[Reading], received: float | None, now: float
    ) -> None:
        if source not in _FIXED and source not in _DIRECT and source != "fan_speeds":
            return
        values = {r.key: r.value for r in readings}
        valid = (
            received is not None
            and isfinite(received)
            and 0 <= now - received <= MAX_FLAG_INTERVAL
        )
        if source in _DIRECT:
            # A direct reply can disprove a setting, never renew a cyclic value.
            key = _DIRECT[source]
            if not valid or values.get(source) != _FIXED[key]:
                self._interrupt(key)
            return
        for key in _PAIRS["fan_speeds"] if source == "fan_speeds" else (source,):
            value = values.get(key)
            if key in _FIXED:
                matches = value == _FIXED[key]
            else:
                # The decoder omits a rejected channel. A later valid frame
                # may clear rejected_inputs before export, so count it here.
                matches = type(value) is float and 0 < value <= 10000
            previous = self._last.get(key)
            if not valid or not matches:
                self._interrupt(key)
                continue
            if (
                previous is not None
                and not 0 <= received - previous <= MAX_FLAG_INTERVAL
            ):
                self._interrupt(key)
            self._last[key] = received

    def export(self, now: float) -> dict:
        return {
            "unconfirmed": [
                key
                for key in _CONTEXT
                if key not in self._last
                or not 0 <= now - self._last[key] <= MAX_FLAG_INTERVAL
            ],
            "interruptions": self._breaks.copy(),
        }


@dataclass(slots=True)
class _Sample:
    at: float
    active: bool
    values: dict = field(default_factory=dict)
    conflicts: set[str] = field(default_factory=set)
    operation: tuple[str, BoostReceipt] | None = None
    steady_conflicts: set[str] = field(default_factory=set)
    unrelated: bool = False

    def check_extra(self, key: str, value, normal: int, boost: int) -> None:
        """A later reply can veto a round, never complete a missing sample."""
        if value != (boost if self.active else normal):
            self.steady_conflicts.add(key)
            if value not in (normal, boost):
                self.unrelated = True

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


@dataclass(slots=True)
class _CompressorRounds:
    """Audit the rounds between the two short fan traces. Never gate commands."""

    rounds: int = 0
    running: int = 0
    unverified: int = 0
    _stopped: bool = False
    _last: float | None = None
    _pending: int = 0
    _positive: bool = False

    def observe(self, rpm: float | None) -> None:
        self._pending += 1
        self._positive |= rpm is not None and rpm > 0
        if self._pending > 1 or rpm != 0:
            # A later zero cannot hide this report, even before the next flag.
            self._stopped = False

    def finish(self, sample: _Sample, stamp: float | None, *, restart: bool) -> None:
        if restart:
            self.rounds = self.running = self.unverified = 0
            self._last = None
        self.rounds += 1
        self._stopped = (
            self._pending == 1
            and sample.values.get("compressor_rpm") == 0
            and stamp is not None
            and (
                self._last is None
                or _MIN_INTERVAL <= stamp - self._last <= MAX_FLAG_INTERVAL
            )
        )
        if self._positive:
            self.running += 1
        elif not self._stopped:
            self.unverified += 1
        self._last = stamp
        self._pending = 0
        self._positive = False

    def export(self, now: float) -> dict:
        return {
            "rounds": self.rounds,
            "running": self.running,
            "unverified": self.unverified,
            "latest_stopped": self._stopped
            and self._last is not None
            and 0 <= now - self._last <= MAX_FLAG_INTERVAL,
        }


class BoostFanResponse:
    """Hold only the last ON/OFF pair, from one continuous stream of flags."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._series: str | None = None
        self._flag_changes = 0
        self._compressor = _CompressorRounds()
        self._context = _TrialContext()
        self._previous: _Sample | None = None
        self._steady_rounds = 0
        self._steady_unverified = 0
        self._off_rounds = self._off_unverified = 0
        self._pending_direct: bool | None = None
        self._leading: dict[str, float] = {}
        self._pending = _Sample(0, False)
        self._closed = False
        self._last: float | None = None
        self._edges: dict[bool, list[_Sample]] = {}

    def observe(
        self, source: str, readings: list[Reading], received: float | None, now: float
    ) -> None:
        self._context.observe(source, readings, received, now)
        if source in _DIRECT_LEVELS:
            # Veto only. A 0192/019D answer cannot replace cyclic feedback.
            if (previous := self._previous) is not None:
                level = next((r.value for r in readings if r.key == source), None)
                # The cyclic controller is checked separately at either edge.
                lagging = (
                    source == BDE_FAN_POINTS[0x0192]
                    and level == (3 if previous.active else 4)
                    and previous.values.get("controller_fan_level") == level
                )
                if not lagging:
                    previous.check_extra(source, level, 3, 4)
            return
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
        # A second demand or drive may fall outside the short association
        # window. It cannot fill a missing sample, but a conflicting value
        # between two identical flags still invalidates that rotation.
        if (previous := self._previous) is not None:
            if source == "fan_level":
                previous.check_extra(source, values.get(source), 3, 4)
            elif source == "fan_controls":
                for key in _PAIRS[source]:
                    previous.check_extra(key, values.get(key), 5200, 10000)
        if source in _LEADING:
            self._closed = True
            key = _LEADING[source]
            if key == "compressor_rpm":
                self._compressor.observe(values.get(key))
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

    def _close_off(self, previous: _Sample, starting: bool) -> None:
        """Count both OFF periods, allowing a single settling edge after ON."""
        self._off_rounds += 1
        stop = self._edges.get(False)
        lagging = (
            stop is not None
            and len(stop) in (2, 3)
            and previous is stop[-1]
            and all(row.values.get("controller_fan_level") == 4 for row in stop[1:])
        )
        values = previous.values
        if (
            previous.conflicts
            or previous.unrelated
            or (not starting and previous.steady_conflicts)
            or (not lagging and values.get("controller_fan_level") != 3)
            or values.get("fan_level") != 3
            or values.get("fan_supply_control") != 5200
            or values.get("fan_extract_control") != 5200
        ):
            self._off_unverified += 1

    def _flag(self, received: float, active: bool) -> None:
        current = _Sample(received, active)
        for key, stamp in self._leading.items():
            if received - stamp <= _LEAD_LIMIT[key]:
                current.add(key, self._pending.values[key])
                if key in self._pending.conflicts:
                    current.conflicts.add(key)
        compressor_at = self._leading.get("compressor_rpm")
        self._leading.clear()
        self._pending = _Sample(0, False)
        self._closed = False
        previous, self._previous = self._previous, current
        restart = (
            previous is None
            or not _MIN_INTERVAL <= received - previous.at <= MAX_FLAG_INTERVAL
        )
        self._compressor.finish(current, compressor_at, restart=restart)
        # Close the previous rotation only at the next flag, after its
        # trailing demand and both fan controls had time to arrive.
        if restart or (active and not previous.active):
            self._steady_rounds = self._steady_unverified = 0
        elif previous.active and (start := self._edges.get(True)):
            # A new demand can precede the OFF flag. Only the next ON
            # flag confirms a conflict, including on the last startup row.
            if active:
                previous.conflicts.update(previous.steady_conflicts)
            # The first three ON rotations are checked via the edge trace.
            if previous is not start[-1]:
                self._steady_rounds += 1
                values = previous.values
                if (
                    previous.conflicts
                    or values.get("controller_fan_level") != 4
                    or values.get("fan_level") != 4
                    or values.get("fan_supply_control") != 10000
                    or values.get("fan_extract_control") != 10000
                ):
                    self._steady_unverified += 1
        if restart:
            self._off_rounds = self._off_unverified = 0
        elif not previous.active:
            self._close_off(previous, active)
        if restart:
            self._series = None
            self._flag_changes = 0
            self._edges.clear()
        elif previous.active != active:
            # Keep the count when a new ON replaces both old fan traces.
            # Only cyclic flags on this uninterrupted series count.
            self._flag_changes += 1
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

    def compressor(self, now: float) -> dict | None:
        """Report counts for the same unbroken flag series as the exports."""
        return self._compressor.export(now) if self._current(now) else None

    def trial_context(self, now: float) -> dict | None:
        """Only compare differences within the same continuous flag series."""
        if not self._current(now):
            return None
        return {
            **self._context.export(now),
            "flag_changes": self._flag_changes,
            "steady_off": {
                "rounds": self._off_rounds,
                "unverified": self._off_unverified,
                "open_conflict": not self._previous.active
                and bool(
                    self._previous.steady_conflicts
                    or self._previous.conflicts
                    or self._pending.conflicts
                ),
            },
            "steady_boost": {
                "rounds": self._steady_rounds,
                "unverified": self._steady_unverified,
            },
        }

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
