"""One panel change at a time, with its own preflight and independent readback."""

import math
import struct
from collections import deque

from .bde_feedback import NORMAL_VALVES, cyclic_sample, operating_context
from .bde_mode import PanelSettings
from .bde_transaction import TIMEOUT, BdeTransaction, FeedbackMismatch, _Step
from .bde_window import BdeWindow, DeliveryWindow, ModeWindow
from .decoder import BDE_TARGETS, MODES

_MODE, _TARGET, _COOL, _HEAT, _COPY = 0x0191, 0x0194, 0x022A, 0x023F, 0x028F
_CODES = {name: code for code, name in MODES.items()}
_FLAGS = {_COOL: "cooling", _HEAT: "ptc", _COPY: "ptc"}
_REPORT = bytes.fromhex("1180002c02000004")
_KNOWN_DRIVES = {
    struct.unpack_from("<f", operating_context("eco_level", level)["drive"])[0]: level
    for level in range(1, 5)
}


def _word(value):
    return struct.pack("<H", value)


def target_fan_context(runtime):
    """Pin reported values for a target without requiring a drive report."""
    result = {}
    level = runtime.control_input("fan_level")
    status = runtime.control_input("raw_0208")
    if level is not None:
        result["level"] = _word(level.value)
    if status is not None:
        result["stage"] = bytes.fromhex(status.value)
    supply = runtime.control_input("fan_supply_control")
    extract = runtime.control_input("fan_extract_control")
    if supply and extract:
        result["drive"] = struct.pack("<ff", supply.value, extract.value)
    return result


def target_fan_conflict(runtime, complete_reports):
    """Reject broken feedback while allowing heating to override the demand."""
    context = target_fan_context(runtime)
    stage, basis = runtime.controller_fan_level()
    if (
        "controller_fan_level" not in complete_reports
        or "stage" not in context
        or basis != "reported_status_word"
        or stage is None
    ):
        return "controller_fan_level"
    valves = runtime.control_input("raw_006c")
    rpm = runtime.control_input("compressor_rpm")
    normal = valves and valves.value == NORMAL_VALVES.hex() and rpm and rpm.value == 0
    if normal and context.get("level") != _word(stage):
        return "controller_fan_level"
    if "drive" not in context or "fan_controls" not in complete_reports:
        for key in ("fan_supply_control", "fan_extract_control"):
            if key in runtime.values or key in runtime._rejected_inputs:
                return "fan_controls"
        return None
    if normal:
        drives = struct.unpack("<ff", context["drive"])
        for direction, value in zip(("supply", "extract"), drives, strict=True):
            curve = runtime.control_input(f"fan_{direction}_stage_{stage}")
            if curve is not None:
                if not math.isclose(value / 100, curve.value, abs_tol=0.0001):
                    return "fan_controls"
            elif _KNOWN_DRIVES.get(value, stage) != stage:
                return "fan_controls"
    return None


class _SettingsWindow(BdeWindow):
    _replies = BdeWindow._replies | frozenset(
        _Step(dp, bytes(2), write).reply[:8]
        for dp in _FLAGS
        for write in (False, True)
        if dp != _COPY or not write
    )


class _Delivery(DeliveryWindow):
    _window = _SettingsWindow


class _PanelWindow(_SettingsWindow):
    _allow_delayed_telemetry = True


class _PanelDelivery(DeliveryWindow):
    _window = _PanelWindow


class _ModeWindow(ModeWindow):
    _replies = _SettingsWindow._replies


class ModeStream(DeliveryWindow):
    """Carry passive sequence and current reports, never a send reservation."""

    _window = _ModeWindow

    def __init__(self):
        super().__init__()
        self.samples = {}
        self._modes = deque(maxlen=3)

    def begin_read(self, action, now):
        """Reuse only fresh telemetry. Each GET needs its own live slot."""
        if (
            action.requested is not None
            or any(step.write for step in action._steps)
            or self.pending
            or not self.at_frame_boundary
        ):
            raise ValueError("Invalid BDE read stream")
        action.rolling_mode = True
        action._gate = self
        for key, (value, received) in self.samples.items():
            if key in action._initial and 0 <= now - received <= 5.5:
                if value != action._initial[key]:
                    raise FeedbackMismatch(key)
                action._counts[key] = 1
                action._observed[key] = received

    def stable_mode(self, now):
        """Reconcile only 020A, independently of demand and forced fan stage."""
        if len(self._modes) != 3 or not self.at_frame_boundary:
            return None
        values = {row[0] for row in self._modes}
        if len(values) != 1:
            return None
        for column in (1, 2):
            a, b, c = (row[column] for row in self._modes)
            if not (
                4.75 <= b - a <= 5.05 and 4.75 <= c - b <= 5.05 and 0 <= now - c < 5.05
            ):
                return None
        return MODES.get(int.from_bytes(self._modes[-1][0], "little"))

    def observe(self, data, now, delivered_at):
        if self.restart_after_pause(now, delivered_at, data):
            self.samples.clear()
            self._modes.clear()
        self.feed(data, now, delivered_at)

    def feed(self, data, now, delivered_at):
        """Continue observing regular reports while a mode change owns the stream."""
        frames = super().feed(data, now, delivered_at)
        for frame in frames:
            sample = cyclic_sample(frame)
            if sample and sample[0] in ("mode", "boost"):
                self.samples[sample[0]] = (sample[1], delivered_at)
                if sample[0] == "mode":
                    if frame == data and 0 <= now - delivered_at < 0.1:
                        self._modes.append((sample[1], delivered_at, now))
                    else:
                        self._modes.clear()
        return frames


class PanelChange(BdeTransaction):
    """Compare stored choices separately from heat output or fan activity.

    A standalone mode change only accesses 0191. A combined change also
    compares both stored permissions before applying explicit choices.
    """

    _delivery_window = _Delivery

    def __init__(
        self,
        key,
        requested,
        started,
        *,
        mode,
        previous,
        retained=None,
        fan_context=None,
    ):
        if mode not in _CODES or not math.isfinite(started):
            raise ValueError("Invalid panel mode")
        self.key = key
        self.requested = requested
        self.previous = previous
        self.deadline = started + TIMEOUT
        self.initial_mode = mode
        self.choices = dict(retained or {})
        self._target_fans = fan_context or {}
        self._initial = {"mode": _word(_CODES[mode]), "boost": b"\0"}
        self._final = self._initial.copy()
        context = _Step(_MODE, self._initial["mode"])
        if key == "target":
            if mode == "off" or any(
                type(v) is not float or v not in BDE_TARGETS
                for v in (previous, requested)
            ):
                raise ValueError("Invalid central target")
            self._initial["target"] = struct.pack("<f", previous)
            self._final["target"] = struct.pack("<f", requested)
            target = self._final["target"]
            self._steps = [
                _Step(_TARGET, self._initial["target"]),
                _Step(_TARGET, target, True),
                _Step(_TARGET, target),
            ]
        elif key == "mode":
            if (
                type(requested) is not str
                or requested not in _CODES
                or previous != mode
            ):
                raise ValueError("Invalid mode change")
            self._final["mode"] = _word(_CODES[requested])
            # A combined operation passes a retention map, initially empty.
            # Keep 0191 immediately before SET to veto a local change.
            flags = (
                [_Step(dp, bytes(2)) for dp in (_COOL, _HEAT, _COPY)]
                if retained is not None
                else []
            )
            self._steps = [
                *flags,
                context,
                _Step(_MODE, self._final["mode"], True),
                _Step(_MODE, self._final["mode"]),
                *flags,
            ]
        elif key in ("ptc", "cooling"):
            if requested is not None and (
                type(requested) is not bool
                or key not in PanelSettings(mode).menu_choices()
            ):
                raise ValueError("Option not on this menu")
            if previous is not None:
                if type(previous) is not bool:
                    raise ValueError("Invalid panel choice")
                if key in self.choices and self.choices[key] != previous:
                    raise FeedbackMismatch(key)
                self.choices[key] = previous
            if key == "cooling" and requested is not None:
                if type(previous) is not bool:
                    raise ValueError("Missing cooling report")
                self._initial["cooling"] = _word(previous)
                self._final["cooling"] = _word(requested)
            dp = _HEAT if key == "ptc" else _COOL
            order = (_COOL, _HEAT, _COPY) if dp == _HEAT else (_HEAT, _COPY, _COOL)
            self._steps = [context, *(_Step(p, bytes(2)) for p in order)]
            if requested is not None:
                follow = (_HEAT, _COPY, _COOL) if dp == _HEAT else (_COOL, _HEAT, _COPY)
                self._steps.extend(
                    [
                        _Step(dp, _word(requested), True),
                        *(_Step(p, bytes(2)) for p in follow),
                    ]
                )
        else:
            raise ValueError("Unknown panel setting")
        if key in ("mode", "target"):
            self._delivery_window = _PanelDelivery
        self._start_window(started)

    mode_readback: tuple[str, float] | None = None

    def completed_mode_stream(self) -> ModeStream | None:
        """Only return a verified cycle with no outstanding reply reservation."""
        if self.rolling_mode and self.confirmed and not self._gate.pending:
            return self._gate
        return None

    def use_mode_stream(self, stream, now):
        """Take over the same connection only after journal reservation."""
        if self.key != "mode" or stream.pending or not stream.at_frame_boundary:
            raise ValueError("Invalid mode stream")
        self.rolling_mode = True
        self._gate = stream
        for key, (value, received) in stream.samples.items():
            if 0 <= now - received <= 5.5:
                if value != self._initial[key]:
                    raise FeedbackMismatch(key)
                self._counts[key] = 1
                self._observed[key] = received

    # An unchanged Eco selection can authorize a dependent HA automation.
    # A fresh contradictory 0196 or a broken selection invalidates the receipt.
    eco_selection: int | None = None

    def guards_eco_selection(self, *, final: bool) -> bool:
        return self.eco_selection is not None

    def _sample(self, frame):
        if self.rolling_mode and self.write_attempted:
            # Valve operation can change as a consequence of 0191. After
            # this single SET only reads remain. Keep the 020A and 01F8 veto.
            sample = cyclic_sample(frame)
            return sample if sample and sample[0] in self._initial else None
        if frame.startswith(_REPORT) and "cooling" in self._initial:
            return "cooling", frame[8:-2]
        sample = super()._sample(frame)
        if sample and sample[0] in self._target_fans:
            if self._target_fans[sample[0]] != sample[1]:
                raise FeedbackMismatch(sample[0])
        return sample if sample and sample[0] in self._initial else None

    def check_reservation(self, frame, *, final=False):
        expected = self._final if final else self._initial
        sample = self._sample(frame)
        if sample and sample[1] != expected[sample[0]]:
            raise FeedbackMismatch(sample[0])
        if frame[:3] != bytes.fromhex("124000"):
            return
        dp = int.from_bytes(frame[3:7], "little")
        if (
            dp == 0x0196
            and self.eco_selection is not None
            and frame[8:-2] != _word(self.eco_selection)
        ):
            raise FeedbackMismatch("eco_level")
        key = {_MODE: "mode", _TARGET: "target", **_FLAGS}.get(dp)
        if key in expected and frame[8:-2] != expected[key]:
            raise FeedbackMismatch(key)
        if key in self.choices and frame[8:-2] != _word(self.choices[key]):
            raise FeedbackMismatch(key)

    def _matches_reply(self, point, frame):
        if point not in _FLAGS or self._steps[0].write:
            match = super()._matches_reply(point, frame)
            if (
                match
                and self.rolling_mode
                and point == _MODE
                and self.write_attempted
                and not self._steps[0].write
            ):
                # Release the selector on the solicited 0191 after the ACK.
                # A confirmed journal receipt still requires 020A and 01F8.
                self.mode_readback = (
                    MODES[int.from_bytes(frame[8:-2], "little")],
                    self._previous,
                )
            return match
        key = _FLAGS[point]
        raw = frame[8:-2]
        if raw not in (bytes(2), b"\1\0"):
            raise FeedbackMismatch(key)
        value = bool(raw[0])
        if self.write_attempted and key == self.key:
            if value != self.requested:
                raise FeedbackMismatch(key)
            self.choices[key] = value
        elif self.choices.setdefault(key, value) != value:
            raise FeedbackMismatch(key)
        if not self.write_attempted and key == self.key:
            self.previous = value
        # The following regular request still has to close this response.
        if (
            len(self._steps) > 1
            and self._steps[1].write
            and self.previous == self.requested
        ):
            del self._steps[1:]
        return True
