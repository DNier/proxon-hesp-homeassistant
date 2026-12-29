"""Re-establish a setting from fresh P2 cycles without confirming a past SET."""

import math
import struct
from collections import deque
from dataclasses import dataclass, replace

from .bde_window import CYCLE_START, P2Sequence, reply_close, reply_in_time
from .decoder import CONTROLLER_FAN_LEVELS, ECO_LEVELS, ECO_MODES, MODES, intensive_flag
from .p2_fan_reference import (
    MAX_COMPLETE_FAN_SOURCE_AGE,
    MAX_SOURCE_AGE,
    P2_CONTEXT_CONTROLLER_FAN_LEVELS,
    P2_CONTROLLER_FAN_LEVELS,
)

# Observation uses the same complete, checksum-checked P2 rotations as the
# transaction. It neither consumes a send slot nor accepts solicited replies.
_MODE = bytes.fromhex("1180000a02000004")
_TARGET = bytes.fromhex("1180002702000008")
_BOOST = bytes.fromhex("118000f801000008")
_STORED = bytes.fromhex("1240009601000004")
_REQUEST = bytes.fromhex("118000e100000004")
_STATUS = bytes.fromhex("2240000802000008")
_FIELDS = {_MODE, _TARGET, _BOOST, _REQUEST, _STATUS}
# Match the lifetime of the regular inputs to FanObservation.comparison.
_FAN_FEEDBACK = {_MODE, _BOOST, _REQUEST, _STATUS}
_VALVES = bytes.fromhex("2240006c00000008")
_RPM = bytes.fromhex("2240001c05000008")
_REFERENCE_FIELDS = _FIELDS | {_VALVES, _RPM}


def _running(payload: bytes) -> bool | None:
    (rpm,) = struct.unpack("<f", payload)
    return rpm > 0 if 0 <= rpm <= 10000 else None


@dataclass(frozen=True)
class _FanContext:
    status: bytes
    valves: bytes
    running: bool


@dataclass(frozen=True, slots=True)
class _CycleStart:
    """Bounds of the read(s) containing one checksum-verified 02D9."""

    first: float
    complete: float

    def follows(self, prior: _CycleStart, minimum: float, maximum: float) -> bool:
        # A split can hide either a short or a long interval. Require the
        # whole range to qualify rather than dating the frame at its checksum.
        return (
            self.first - prior.complete >= minimum
            and self.complete - prior.first <= maximum
        )


@dataclass(frozen=True)
class Snapshot:
    mode: str
    target: float
    boost: bool
    level: int
    context: _FanContext | None = None
    stored_level: int | None = None

    def setting(
        self, key: str, *, reference_boost: bool = False
    ) -> str | float | bool | None:
        if self.context is not None and key != "boost":
            return None
        if key == "mode":
            return self.mode
        if key == "eco_level":
            return self.stored_level
        # A local change to Eco winter can end an interrupted Comfort run.
        # 01F8 and matching 00E1/0208 establish OFF only, never a stored
        # Eco selection, a successful HA command or permission to write.
        if (
            reference_boost
            and key == "boost"
            and self.mode == "eco_winter"
            and not self.boost
            and self.level in (2, 3)
        ):
            return False
        # A different programme may have its own setpoint or boost rules.
        if self.mode != "comfort":
            return None
        return {"target": self.target, "boost": self.boost}.get(key)


def _snapshot(values: dict[bytes, bytes]) -> Snapshot | None:
    if not _FIELDS.issubset(values):
        return None
    mode = MODES.get(int.from_bytes(values[_MODE], "little"))
    (target,) = struct.unpack("<f", values[_TARGET])
    boost = intensive_flag(values[_BOOST])
    if boost is None:
        return None
    level = int.from_bytes(values[_REQUEST], "little")
    stage = CONTROLLER_FAN_LEVELS.get(int.from_bytes(values[_STATUS], "little"))
    context = None
    if stage is None and not boost and mode in ("comfort", "eco_winter"):
        # Only the bound P2 boost observer collects these two extra words.
        # Require the actual same-cycle context, never a derived stage or hold.
        if values.keys() != _REFERENCE_FIELDS:
            return None
        order = list(values)
        running = _running(values[_RPM])
        if running is None or order.index(_MODE) >= order.index(_STATUS):
            return None
        context = _FanContext(values[_STATUS], values[_VALVES], running)
        stage = P2_CONTEXT_CONTROLLER_FAN_LEVELS.get(
            (mode, context.status.hex(), context.valves.hex(), running)
        )
        if stage is None and mode == "eco_winter":
            stage = P2_CONTROLLER_FAN_LEVELS.get(context.status.hex())
    if (
        mode is None
        or not 18 <= target <= 30
        or not (target * 2).is_integer()
        or level not in range(1, 5)
        or (boost and level != 4)
        or (mode == "comfort" and not boost and level != 3)
        or stage != level
    ):
        return None
    return Snapshot(mode, target, boost, level, context)


class BdeRecovery(P2Sequence):
    """Require three identical complete post-failure rotations on one link."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        super().__init__()
        self._reference_boost = False
        self._reference_eco = False
        self._isolated_start = False
        self._reply_ns: int | None = None
        self._stored: int | None = None
        self._received: float | None = None
        self._partial_at: float | None = None
        self._feedback_at: dict[bytes, float] = {}
        self._matches: deque[_CycleStart] = deque(maxlen=3)
        self._start: _CycleStart | None = None
        self._values: dict[bytes, bytes] = {}
        self._last: Snapshot | None = None

    def stable(self, now: float) -> Snapshot | None:
        # A fourth trigger may share a read with the start of a contrary
        # panel update. Wait for its checksum before either kind of repair.
        if (
            not self._partial
            and len(self._matches) == 3
            and self._received is not None
            and 0 <= now - self._received <= 1.5
            and self._start is not None
            and self._start.follows(self._matches[0], 13, 17)
            and 0 <= now - self._start.first <= 6.5
            and self._last is not None
            # Unrelated frames keep the link alive, not the fan comparison.
            and now < min(self._feedback_at.values()) + MAX_SOURCE_AGE
            # A late partial frame may keep the link fresh but not the last
            # complete context. Bound even its earliest possible source.
            and (
                self._last.context is None
                or now - self._matches[-1].first <= MAX_COMPLETE_FAN_SOURCE_AGE
            )
        ):
            if self._stored is not None:
                return replace(self._last, stored_level=self._stored)
            return self._last
        return None

    def _eco_reply(self, data: bytes, now: float) -> bool:
        """Match a single panel reply between two independent regular reads."""
        if self._start is None:
            return False
        at = round(now * 1e9)
        elapsed = at - round(self._start.complete * 1e9)
        if self._reply_ns is not None:
            if not reply_close(data, elapsed, at - self._reply_ns):
                raise ValueError("Missing or ambiguous end of Eco reply")
            self._reply_ns = None
        elif (
            self._isolated_start
            and data.startswith(_STORED)
            and reply_in_time(elapsed)
            and self._last is not None
            and self._last.mode in ECO_MODES
            and not self._last.boost
            and self._last.level in ECO_LEVELS
            and int.from_bytes(data[8:-2], "little") == self._last.level
        ):
            # The preceding rotation establishes the mode. Require another
            # three after the reply, even if the request was already stable.
            self._matches.clear()
            self._stored = self._last.level
            self._reply_ns = at
            return True
        return False

    def feed(
        self,
        data: bytes,
        now: float,
        *,
        reference_boost: bool = False,
        reference_eco: bool = False,
    ) -> Snapshot | None:
        if (
            reference_boost != self._reference_boost
            or reference_eco != self._reference_eco
        ):
            self.reset()
            self._reference_boost = reference_boost
            self._reference_eco = reference_eco
        fields = _REFERENCE_FIELDS if self._reference_boost else _FIELDS
        # Bundled HA reads can be usable for observation even when they
        # can never qualify a transmission. Never infer per-frame timestamps.
        if (
            not data
            or len(data) > 65536
            or not math.isfinite(now)
            or (self._received is not None and not 0 < now - self._received <= 1.5)
        ):
            self.reset()
            return None
        self._received = now
        try:
            first_at = self._partial_at if self._partial_at is not None else now
            frames = self._split(data)
            self._partial_at = (now if frames else first_at) if self._partial else None
            if reference_eco:
                isolated = len(frames) == 1 and frames[0] == data
                if self._reply_ns is not None and isolated and data[:8] == CYCLE_START:
                    # The expected close never arrived. Discard the choice
                    # but count this independent start towards manual evidence.
                    self.reset()
                    self._reference_eco = True
                    self._received = now
                if self._reply_ns is not None and not isolated:
                    raise ValueError("Split or bundled end of Eco reply")
                matched = isolated and self._eco_reply(data, now)
                self._isolated_start = isolated and data[:8] == CYCLE_START
                if matched:
                    return None
            for frame in frames:
                self._regular(frame)
        except ValueError:
            self.reset()
            return None
        for index, frame in enumerate(frames):
            header = frame[:8]
            received = first_at if index == 0 else now
            if header == CYCLE_START:
                start = _CycleStart(received, now)
                if self._start is not None:
                    snapshot = _snapshot(self._values)
                    if not start.follows(self._start, 3.5, 6.5):
                        snapshot = None
                    if snapshot is None or snapshot != self._last:
                        self._matches.clear()
                        self._stored = None
                    if snapshot is not None:
                        self._matches.append(self._start)
                    self._last = snapshot
                self._start = start
                self._values.clear()
            elif header in fields and self._start is not None:
                self._values[header] = frame[8:-2]
                if header in _FAN_FEEDBACK:
                    # The end of a split frame cannot renew its first byte.
                    self._feedback_at[header] = received
                # A partially received next cycle may already contradict a
                # manual comparison, including in the same TCP receive.
                if self._last and not self._matches_last(header):
                    self._matches.clear()
                    self._stored = None
        return self.stable(now)

    def _matches_last(self, header: bytes) -> bool:
        assert self._last is not None
        payload = self._values[header]
        value = int.from_bytes(payload, "little")
        if header == _MODE:
            return MODES.get(value) == self._last.mode
        if header == _TARGET:
            return struct.unpack("<f", payload)[0] == self._last.target
        if header == _BOOST:
            return intensive_flag(payload) is self._last.boost
        context = self._last.context
        if header == _RPM:
            return context is None or _running(payload) is context.running
        if header == _VALVES:
            return context is None or payload == context.valves
        if header == _STATUS:
            if context is not None:
                return payload == context.status
            return CONTROLLER_FAN_LEVELS.get(value) == self._last.level
        return value == self._last.level


class DeliveryRecovery:
    """Only reconcile if both observations cover three fresh matching cycles."""

    def __init__(self) -> None:
        self._delivery = BdeRecovery()
        self._dispatch = BdeRecovery()

    def reset(self) -> None:
        self._delivery.reset()
        self._dispatch.reset()

    def stable(self, now: float) -> Snapshot | None:
        sample = self._delivery.stable(now)
        return (
            sample
            if sample is not None and sample == self._dispatch.stable(now)
            else None
        )

    def feed(
        self,
        data: bytes,
        now: float,
        delivered_at: float | None,
        *,
        reference_boost: bool = False,
        reference_eco: bool = False,
    ) -> Snapshot | None:
        if delivered_at is None or not 0 <= now - delivered_at <= 1.5:
            self.reset()
            return None
        self._delivery.feed(
            data,
            delivered_at,
            reference_boost=reference_boost,
            reference_eco=reference_eco,
        )
        self._dispatch.feed(
            data, now, reference_boost=reference_boost, reference_eco=reference_eco
        )
        # A buffered final trigger may already be stale at dispatch.
        return self.stable(now)
