"""One bounded user action on the observed P2. No transport, polling or retry."""

import math
import struct
from collections.abc import Callable
from dataclasses import dataclass, field

from .bde_feedback import (
    CONTROL_MODES,
    CYCLIC_FIELDS,
    comfort_stage,
    cyclic_sample,
    operating_context,
    room_sample,
)
from .bde_window import (
    CONFIRMATION_SECONDS,
    CYCLE_START,
    MAX_ROTATION_MS,
    MIN_CLOSING_MS,
    MIN_ROTATION_MS,
    READBACK_SECONDS,
    REQUIRED_GAPS,
    SEND_BUDGET,
    DeliveryWindow,
    handoff_timing,
)
from .checksum import checksum
from .decoder import (
    BDE_PRESET_MENU,
    DEFROST_VALVE_WORDS,
    ECO_LEVELS,
    ECO_MODES,
    MODES,
    known_preset,
)

TIMEOUT = 90
_PREREQUISITE = 30
_BASELINE = 11
# Only Eco has more than two choices. Pin its mode and previous level before
# reserving, then require the exact matching panel response before SET.
_SETTINGS = {
    "mode": (0x0191, str, ("comfort", "eco_winter"), "<H"),
    "eco_level": (0x0196, int, ECO_LEVELS, "<H"),
    "boost": (0x019A, bool, (False, True), "<?"),
    "target": (0x0194, float, (20.5, 21.0), "<f"),
}
FEEDBACK_FIELDS = frozenset(
    {*CYCLIC_FIELDS, "room", "eco_level", "duration", "ptc", "cooling"}
)


class FeedbackMismatch(ValueError):
    """The first incompatible measurement, without inferring who changed it."""

    def __init__(
        self, field: str, message: str = "Unexpected change at panel or controller"
    ):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class _Step:
    address: int
    payload: bytes
    write: bool = False
    request: bytes = field(init=False, repr=False)
    reply: bytes = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # Prepare only the immutable bytes here. Permission, timing and live
        # feedback must still be checked in the actual delivery window.
        address = self.address.to_bytes(4, "little")
        route = b"\x31\x40\0" if self.write else b"\x10\x40\0"
        body = self.payload if self.write else b"\x01\0"
        data = route + address + bytes([2 * len(body)]) + body
        reply = (
            b"\x13\xc0\0" + address + b"\0"
            if self.write
            else b"\x12\x40\0" + address + bytes([2 * len(self.payload)]) + self.payload
        )
        object.__setattr__(self, "request", data + checksum(data).to_bytes(2, "little"))
        object.__setattr__(self, "reply", reply)


@dataclass(frozen=True, slots=True)
class BoostReceipt:
    """Local monotonic times for one fully verified switch operation."""

    active: bool
    minutes: int
    preset: float
    previous: float
    dispatch: float
    acknowledgement: float
    flag: float
    readback: float
    confirmed: float


class BdeTransaction:
    """Preconditions, immediate ACK, independent cyclic echo and direct readback."""

    rolling_mode = False

    def __init__(
        self,
        key: str,
        value,
        started: float,
        *,
        previous_level: int | None = None,
        eco_mode: str = "eco_winter",
    ) -> None:
        if type(key) is not str or key not in _SETTINGS or not math.isfinite(started):
            raise ValueError("Invalid BDE request")
        dp, kind, choices, fmt = _SETTINGS[key]
        if type(value) is not kind or value not in choices:
            raise ValueError("Unsupported BDE setting")
        if key == "eco_level":
            old = previous_level
            if (
                type(old) is not int
                or old not in ECO_LEVELS
                or eco_mode not in ECO_MODES
            ):
                raise ValueError("Invalid Eco baseline")
        else:
            old = choices[1 - choices.index(value)]
        self.key = key
        self.requested = value
        self.deadline = started + TIMEOUT
        self._initial = operating_context(key, old, eco_mode=eco_mode)
        self._final = operating_context(key, value, eco_mode=eco_mode)
        previous = struct.pack(fmt, CONTROL_MODES[old] if key == "mode" else old)
        desired = struct.pack(fmt, CONTROL_MODES[value] if key == "mode" else value)
        self._steps = []
        if key == "mode":
            self._steps.append(_Step(0x0196, b"\x03\0"))
        if key == "boost":
            self._steps.append(_Step(0x0195, bytes(1)))
        self._steps.extend(
            [_Step(dp, previous), _Step(dp, desired, True), _Step(dp, desired)]
        )
        self._start_window(started)

    _delivery_window = DeliveryWindow

    def _start_window(self, started: float) -> None:
        """Start the single-use delivery window after fixing the entire plan."""
        self._gate = self._delivery_window()
        self._first = self._last = self._pre_read = self._sent_at = None
        self._previous = started
        self._observed = {}
        self._needed_after_stage: set[str] = set()
        self._counts = dict.fromkeys(self._initial, 0)
        self._response = None
        self._preset_minutes = None
        self._valve_word: bytes | None = None
        self.preset_reply: tuple[int, float] | None = None
        self._starting_boost = self.key == "boost" and self.requested is True
        self.waiting_for_baseline = False
        self._boost_replies: list[float] = []
        self._first_boost_flag: float | None = None
        self._echoed = False
        self.write_attempted = False
        self.handoff_budget: dict | None = None
        self.confirmed = False
        self._failed = False

    @property
    def silence_deadline_ns(self) -> int:
        """A missing frame fails even if the TCP connection stays open."""
        return self._gate.silence_deadline_ns

    def latest_pre_read(self) -> float | None:
        """Last possible start, even with every following rotation on time."""
        if self.rolling_mode:
            # Even a cold receiver can observe a complete reference cycle
            # and all its candidate pairs in the next cycle.
            return self.deadline - TIMEOUT + 2 * MAX_ROTATION_MS / 1000
        for index, step in enumerate(self._steps):
            if step.write:
                return (
                    self.deadline
                    - CONFIRMATION_SECONDS
                    - index * MIN_ROTATION_MS / 1000
                )
        return None

    def _send_limit(self) -> float | None:
        """Inclusive step limit. The delivery and operation deadlines are strict."""
        if not self._steps:
            return None
        if self._steps[0].write:
            if self._pre_read is None or self._first is None:
                return None
            return min(
                self._pre_read + _BASELINE,
                self._first + _PREREQUISITE,
                self.deadline - CONFIRMATION_SECONDS,
            )
        # Both intervals start at the trigger, not at the later socket check.
        if self.write_attempted:
            closing = self._previous + MIN_CLOSING_MS / 1000
            possible = (
                closing < self.deadline
                and closing <= self._sent_at + READBACK_SECONDS
                and (self._echoed or closing < self._sent_at + CONFIRMATION_SECONDS)
            )
            return math.inf if possible else None
        # Each remaining pre-read needs its own rotation before SET. This
        # lower bound cannot grant a slot or replace the actual timing checks.
        pre_reads = next(
            (index for index, step in enumerate(self._steps) if step.write), 0
        )
        earliest = self._previous
        if not self.rolling_mode:
            earliest += pre_reads * MIN_ROTATION_MS / 1000
        possible = self.deadline - earliest >= CONFIRMATION_SECONDS and (
            self._first is None or earliest <= self._first + _PREREQUISITE
        )
        return math.inf if possible else None

    def transmission_limit(self) -> float | None:
        """Re-evaluate the step limit after the serial turnaround interval."""
        return self._send_limit() if not self._failed and not self.confirmed else None

    def observe_pause(self, now: float, delivered_at: float, data: bytes = b"") -> None:
        """A stalled reader before the first query earns no qualification credit."""
        if self._first is None and self._gate.restart_after_pause(
            now, delivered_at, data
        ):
            self._counts = dict.fromkeys(self._initial, 0)
            self._observed.clear()

    def can_wait_for_set(self, now: float) -> bool:
        """Only before an unsent SET, while the same direct read stays fresh."""
        if (
            self.write_attempted
            or self._pre_read is None
            or self._response is not None
            or not self._steps
            or not self._steps[0].write
            or self.key == "ptc"  # This comparison requires consecutive rotations.
        ):
            return False
        limit = self._send_limit()
        # A second missed rotation cannot fit the 11 s baseline. All actual
        # deadlines are checked again at reservation and at the socket.
        return limit is not None and now + MAX_ROTATION_MS / 1000 < limit

    def discard_unsent_slot(self) -> None:
        """Drop a reservation before socket handoff, preserving all deadlines."""
        initial = self._first == self._last and not self.write_attempted
        if (
            self._failed
            or self._response is None
            or not (initial or self.rolling_mode)
            or (self._steps[0].write and self.write_attempted)
        ):
            raise ValueError("Cannot discard an active BDE request")
        self._gate.discard_unsent_slot()
        if initial:
            self._first = self._last = None
        self._response = self.handoff_budget = None

    def mark_write_attempted(self) -> None:
        """Start the independent feedback check once, at the reserved trigger."""
        self._observed.clear()
        self._sent_at = self._last
        self.write_attempted = True

    def dispatch_time(
        self,
        earliest: float,
        evaluated: float,
        clock: Callable[[], float],
        *,
        delivered_at: float | None = None,
    ) -> float | None:
        """Reserve the trigger only after all handoff budget calculations."""
        limit = self._send_limit()
        if limit is None:
            self.handoff_budget = {"limits": ["step_unavailable"]}
            return None
        self._gate.limit_reply(earliest)
        end = min(earliest + SEND_BUDGET, self.deadline)
        now = clock()
        if earliest <= evaluated <= now < end and now <= limit:
            return now
        # Only account for a denied handoff. No extra clock read or analysis
        # between a successful check and the synchronous transport write.
        if delivered_at is not None:
            self.handoff_budget = self._missed_limits(
                earliest, delivered_at, evaluated, now, limit
            )
        return None

    def _missed_limits(self, empty, delivery, evaluated, checked, limit) -> dict:
        stage, elapsed = handoff_timing(empty, delivery, evaluated, checked)
        if elapsed is None:
            return {"limits": ["invalid_order"]}
        limits = [] if stage == "within_budget" else [stage]
        if checked >= self.deadline:
            limits.append("operation_deadline")
        # A finite step limit belongs to SET. Equality still permits the
        # write for these three limits, unlike the exclusive local budget.
        if checked > limit:
            if checked > self._pre_read + _BASELINE:
                limits.append("baseline_expired")
            if checked > self._first + _PREREQUISITE:
                limits.append("prerequisite_expired")
            if checked > self.deadline - CONFIRMATION_SECONDS:
                limits.append("confirmation_reserve")
        return {"limits": limits, "elapsed_us": elapsed}

    @property
    def confirmed_boost(self) -> tuple[float, float, int] | None:
        """Bound the observed start to this successful, pre-read ON operation."""
        if self.confirmed and self._starting_boost and self._preset_minutes is not None:
            return self._sent_at, self._previous, self._preset_minutes
        return None

    def boost_receipt(self, dispatch: float | None) -> BoostReceipt | None:
        """Correlate the first changed 01F8 with the four exact replies.

        A cyclic 0208 may catch up after the direct readback. Only a
        completed transaction has verified all four closing frames.
        """
        if (
            self.key != "boost"
            or not self.confirmed
            or self._preset_minutes is None
            or self._first_boost_flag is None
            or self._sent_at is None
            or dispatch is None
            or len(self._boost_replies) != 4
        ):
            return None
        preset, previous, ack, readback = self._boost_replies
        if not (
            preset
            < previous
            < self._sent_at
            <= dispatch
            < ack
            < self._first_boost_flag
            < readback
            <= self._previous
        ):
            return None
        return BoostReceipt(
            self.requested,
            self._preset_minutes,
            preset,
            previous,
            dispatch,
            ack,
            self._first_boost_flag,
            readback,
            self._previous,
        )

    @property
    def prepared_step(self) -> str:
        """Name the prepared frame. This does not imply a transport handoff."""
        if self._steps[0].write:
            return "set"
        if self.write_attempted:
            return "readback"
        return "prerequisite" if len(self._steps) > 3 else "baseline"

    @property
    def missing_confirmation(self) -> str | None:
        """First unresolved check, including the closing reply boundary."""
        if not self.write_attempted or self.confirmed:
            return None
        if self._steps and self._steps[0].write:
            return "acknowledgement"
        if self._steps and (self._response is not None or self._echoed):
            return "readback"
        return "cyclic_values"

    def pin_boost_context(self, target: float, rpm: float, valves: bytes) -> None:
        """Hold the actual setpoint and compressor state throughout a fan command."""
        if self.key not in ("boost", "duration") or self.requested is None:
            raise ValueError("Invalid boost context")
        self._pin_fan_context(target, rpm)
        self._valve_word = valves

    def pin_eco_context(self, target: float, rpm: float) -> None:
        """Verify the saved level and demand even when the controller overrides it."""
        if self.key != "eco_level" or self.requested is None:
            raise ValueError("Invalid Eco context")
        self._pin_fan_context(target, rpm)
        for baseline in (self._initial, self._final):
            # Neither 0208 nor the two fan drive signals encode the menu choice.
            del baseline["stage"], baseline["drive"]
        self._counts = dict.fromkeys(self._initial, 0)

    def _pin_fan_context(self, target: float, rpm: float) -> None:
        for baseline in (self._initial, self._final):
            baseline["target"] = struct.pack("<f", target)
            baseline["rpm"] = bytes([rpm > 0]) + bytes(3)

    def _sample(self, frame: bytes) -> tuple[str, bytes] | None:
        # The session checks the valve word in the previous HA cache. Check
        # every new word before a later frame can mask it or complete an echo.
        sample = cyclic_sample(frame)
        if (
            self.key == "eco_level"
            and sample
            and sample[0] in ("stage", "drive")
            and sample[0] not in self._initial
        ):
            return None
        if (
            self.key in ("boost", "duration", "eco_level")
            and sample
            and sample[0] == "rpm"
        ):
            # Speed may modulate during a run. A start, stop or invalid
            # reading still vetoes the request before it can use another slot.
            rpm = struct.unpack("<f", sample[1])[0]
            if not 0 <= rpm <= 10000:
                raise FeedbackMismatch("rpm")
            return "rpm", bytes([rpm > 0]) + bytes(3)
        if self.key in ("boost", "duration") and sample and sample[0] == "stage":
            return "stage", comfort_stage(sample[1], self._valve_word)
        if sample is not None and sample[0] == "valves":
            # A known heating state can start a transaction. Pin the first
            # word, including during reservation, to catch even a brief change.
            word = sample[1]
            if word.hex() not in DEFROST_VALVE_WORDS or (
                self._valve_word is not None and word != self._valve_word
            ):
                raise FeedbackMismatch(
                    "valves", "Unexpected valve state during BDE action"
                )
            self._valve_word = word
            return None
        # A corrupt reading can be discarded by the telemetry decoder while
        # the previous cached temperature is still fresh. Check every sample.
        if self.key == "target" and room_sample(frame) is False:
            raise FeedbackMismatch("room", "Invalid room temperature during BDE action")
        return sample

    def guards_eco_selection(self, *, final: bool) -> bool:
        """Staying in Comfort says nothing about the independent Eco choice."""
        return self.key == "eco_level" or (
            self.key == "mode"
            and (not final or self.confirmed or self.requested == "eco_winter")
        )

    def check_reservation(self, frame: bytes, *, final: bool = False) -> None:
        """Veto contradictory verified frames while persistence yields to HA.

        No pre-reservation or unsolicited reading earns timing or echo credit.
        For a stable initial state the controller and demand must agree. Their
        allowed divergence following a SET is handled separately by _observe.
        """
        baseline = self._final if final else self._initial
        if sample := self._sample(frame):
            name, data = sample
            if data != baseline[name]:
                raise FeedbackMismatch(name)
        elif frame[:3] == b"\x12\x40\0":
            # The decoder has checked the exact route, address, length and
            # checksum. An unknown value at one of these points also vetoes.
            point = int.from_bytes(frame[3:7], "little")
            expected = {
                0x0191: ("mode", baseline["mode"]),
                0x0192: ("stage", baseline["level"]),
                0x0194: ("target", baseline["target"]),
                0x019A: ("boost", bytes([bool(baseline["boost"][0])])),
                0x019D: ("level", baseline["level"]),
            }
            if self.key == "boost" and point == 0x0195:
                preset = frame[8:-2]
                if len(preset) != 1 or not known_preset(preset[0]):
                    raise FeedbackMismatch("duration")
                if (
                    self._preset_minutes is not None
                    and preset[0] != self._preset_minutes
                ):
                    raise FeedbackMismatch("duration")
            # A mode change requires stored 3 in both directions. An already
            # satisfied Eco winter step also guards the following Eco choice.
            if self.guards_eco_selection(final=final):
                expected[0x0196] = ("eco_level", baseline["level"])
            if point in expected and frame[8:-2] != expected[point][1]:
                raise FeedbackMismatch(expected[point][0])

    def _observe(self, frame: bytes, now: float, delivered_at: float) -> None:
        if (sample := self._sample(frame)) is None:
            return
        name, data = sample
        if self.write_attempted and data == self._final[name]:
            if self.key == name == "boost" and self._first_boost_flag is None:
                self._first_boost_flag = delivered_at
            self._observed[name] = now
            # One receive can span two rotations with identical timestamps.
            # Keep prior observations for detecting a reversal, but require
            # all three matching frames to follow the latest 0208 in byte order.
            if name == "stage":
                self._needed_after_stage = {"boost", "level", "drive"}
            else:
                self._needed_after_stage.discard(name)
            return
        if data != self._initial[name] or (
            self.write_attempted and name in self._observed
        ):
            raise FeedbackMismatch(name)
        if not self.write_attempted:
            self._observed[name] = now
            self._counts[name] += 1

    def feed(
        self,
        data: bytes,
        now: float,
        *,
        delivered_at: float | None = None,
        queued_past_slot: bool = False,
    ) -> bytes | None:
        """Consume one receive. Return at most one frame for this exact instant."""
        try:
            # A single timestamp is sufficient for recorded offline timelines.
            # The live session rejects missing or ambiguous delivery times.
            if delivered_at is None:
                delivered_at = now
            if (
                self._failed
                or self.confirmed
                or not self._previous <= delivered_at <= now < self.deadline
            ):
                raise ValueError("BDE action expired or closed")
            self._previous = now
            # The panel can reply to a later single read only if a complete
            # cyclic echo was already seen within the original time limit.
            if self._sent_at is not None and (
                now - self._sent_at > READBACK_SECONDS
                or (now - self._sent_at > CONFIRMATION_SECONDS and not self._echoed)
            ):
                raise ValueError("No timely independent confirmation")
            if (
                self._first is not None
                and not self.write_attempted
                and now - self._first > _PREREQUISITE
            ):
                raise ValueError("BDE prerequisite expired")
            if (
                self._pre_read is not None
                and not self.write_attempted
                and now - self._pre_read > _BASELINE
            ):
                raise ValueError("BDE pre-read expired")
            return self._receive(data, now, delivered_at, queued_past_slot)
        except ValueError:
            self._failed = True
            raise

    def _matches_reply(self, point: int, frame: bytes) -> bool:
        return frame[:-2] == self._response

    def _receive(
        self, data: bytes, now: float, delivered_at: float, queued_past_slot: bool
    ) -> bytes | None:
        frames = self._gate.feed(data, now, delivered_at)
        if self.waiting_for_baseline and (
            len(frames) != 1
            or frames[0] != data
            or self._gate.irregular_close
            or (data.startswith(CYCLE_START) and not self._gate.ready)
        ):
            raise ValueError("No clean next rotation for the boost baseline")
        if self._response is not None:
            if self._gate.pending:
                if len(frames) != 1 or frames[0][:8] != self._response[:8]:
                    raise ValueError("BDE value or acknowledgement mismatch")
                point = self._steps[0].address
                if isinstance(self, SelectionRead):
                    # Only the solicited, isolated reply. Interpreting a menu
                    # code and confirming a write are separate operations.
                    self.raw_selection = int.from_bytes(frames[0][8:-2], "little")
                    self.received_at = delivered_at
                elif self.key == "boost" and point == 0x0195:
                    # Pin the exact direct reply to this run. Later changes
                    # affect only the next start, never its current countdown.
                    if frames[0][8] not in BDE_PRESET_MENU:
                        raise FeedbackMismatch("duration")
                    self._preset_minutes = frames[0][8]
                elif not self._matches_reply(point, frames[0]):
                    raise FeedbackMismatch(
                        {0x0195: "duration", 0x0196: "eco_level"}.get(point, self.key),
                        "BDE value or acknowledgement mismatch",
                    )
                if point == 0x0195 and not self._steps[0].write:
                    self.preset_reply = frames[0][8], delivered_at
                if self.key == "boost" and self.requested is not None:
                    self._boost_replies.append(delivered_at)
                return None
            # A cyclic report can both close a mode slot and change the
            # device state. Never discard it or the second frame of a pair.
            if self.rolling_mode:
                for frame in frames:
                    self._observe(frame, now, delivered_at)
                if self.write_attempted and not self._echoed:
                    self._echoed = self._converged(now)
            self._response = None
            self._steps.pop(0)
            if self._steps and self._steps[0].write:
                # A valid reply can still reset the clean gaps on either
                # clock. Even starting at the very next trigger, rebuilding
                # them takes longer than the final pre-read stays valid.
                if (
                    self._gate.irregular_close
                    and REQUIRED_GAPS * MIN_ROTATION_MS > _BASELINE * 1000
                ):
                    raise ValueError("No SET window before BDE pre-read expires")
                # Preserve the baseline timestamp when SET takes over _last.
                self._pre_read = self._last
            if not self._steps:
                self.confirmed = self._converged(now)
            return None
        for frame in frames:
            self._observe(frame, now, delivered_at)
        if self.write_attempted and not self._echoed:
            self._echoed = self._converged(now)
        if not self._steps:
            # 019A can answer before 0208 has caught up. Stay passive, even
            # when another trigger arrives, until the controller corroborates it.
            self.confirmed = self._converged(now)
            return None
        if not self._gate.ready:
            return None
        if self.rolling_mode:
            # One live cycle supplies the baseline. Read 0191 directly after
            # ACK, independently of when the next 020A reaches Home Assistant.
            # _converged still requires a new cyclic mode and boost report.
            if queued_past_slot or min(self._counts.values()) < 1:
                return None
            if not self.write_attempted and now - min(self._observed.values()) > 5.5:
                return None
        else:
            if min(self._counts.values()) < 3:
                return None
            missing = self._initial.keys() - self._observed.keys()
            if missing and not (
                self.key == "boost" and self.write_attempted and missing == {"stage"}
            ):
                return None
            if self._last is not None and (
                now - self._last < 4.5 or min(self._observed.values()) <= self._last
            ):
                return None
            if now - min(self._observed.values()) > 5.5:
                raise ValueError("Stale cyclic reports")
        step = self._steps[0]
        limit = self._send_limit()
        if limit is None or not now <= limit:
            raise ValueError("No time left for confirmation")
        if queued_past_slot and (
            isinstance(self, SelectionRead) or self.can_wait_for_set(now)
        ):
            return None
        if (
            queued_past_slot
            and self.key == "boost"
            and self.prepared_step == "baseline"
            and self._preset_minutes is not None
            and not self.waiting_for_baseline
        ):
            # Nothing reserved or sent for 019A yet. Allow exactly the next
            # rotation, preserving the original 0195 and overall deadlines.
            # Leave room for both the read and SET even at the slowest cadence.
            latest_set = now + 2 * MAX_ROTATION_MS / 1000 + SEND_BUDGET
            if latest_set <= min(
                self._first + _PREREQUISITE, self.deadline - CONFIRMATION_SECONDS
            ):
                self.waiting_for_baseline = True
                return None
        self.waiting_for_baseline = False
        if self._first is None:
            self._first = now
        self._last = now
        # The mode session can release a missed slot before socket handoff.
        # Until then retain the live preconditions and the original budget.
        if step.write and not self.rolling_mode:
            self.mark_write_attempted()
        self._response = step.reply
        self._gate.expect(self._response[:8])
        return step.request

    def _converged(self, now: float) -> bool:
        return (
            self._gate.at_frame_boundary
            and not self._needed_after_stage
            and self._final.keys() == self._observed.keys()
            and now - min(self._observed.values()) <= 5.5
        )


class SelectionRead(BdeTransaction):
    """The saved selection depends on mode, demand and boost, not compressor RPM."""

    def _send_limit(self) -> float | None:
        # A standalone GET ends at 02DF. It has no SET or cyclic confirmation
        # to reserve another 22 seconds for. Both reply clocks still apply.
        closing = self._previous + MIN_CLOSING_MS / 1000
        return math.inf if self._steps and closing < self.deadline else None

    def _start_read(self, baseline: dict[str, bytes], step: _Step, started: float):
        if step.write or not math.isfinite(started):
            raise ValueError("Invalid BDE query")
        self.raw_selection: int | None = None
        self.received_at: float | None = None
        self.requested = None
        self.deadline = started + TIMEOUT
        fields = ("mode",) if self.key == "mode" else ("mode", "level", "boost")
        self._initial = {k: baseline[k] for k in fields}
        self._final = self._initial
        self._steps = [step]
        self._start_window(started)

    def _sample(self, frame: bytes) -> tuple[str, bytes] | None:
        sample = super()._sample(frame)
        return sample if sample and sample[0] in self._initial else None


class ModeRead(SelectionRead):
    """Compare one direct 0191 word with the independent 020A broadcast."""

    def __init__(self, mode: str, started: float):
        code = next((k for k, v in MODES.items() if v == mode), None)
        if code is None:
            raise ValueError("Unknown operating mode")
        self.key = "mode"
        self._start_read(
            {"mode": struct.pack("<H", code)}, _Step(0x0191, bytes(2)), started
        )


class BoostPresetRead(SelectionRead):
    """Query 0195 once without starting boost or changing its duration."""

    def __init__(self, active: bool, started: float):
        if type(active) is not bool or not math.isfinite(started):
            raise ValueError("Invalid boost read context")
        self.key = "boost"
        self._start_read(
            operating_context(self.key, active), _Step(0x0195, bytes(1)), started
        )


class EcoSelectionRead(SelectionRead):
    """One bounded 0196 query, allowing the controller to override demand."""

    def __init__(self, mode: str, requested_level: int, started: float):
        if (
            (mode not in ECO_MODES and not (mode == "comfort" and requested_level == 3))
            or type(requested_level) is not int
            or requested_level not in ECO_LEVELS
            or not math.isfinite(started)
        ):
            raise ValueError("Invalid Eco read context")
        self.key = "eco_level"
        baseline = (
            operating_context("mode", "comfort")
            if mode == "comfort"
            else operating_context(self.key, requested_level, eco_mode=mode)
        )
        self._start_read(baseline, _Step(0x0196, bytes(2)), started)
