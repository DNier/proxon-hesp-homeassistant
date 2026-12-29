"""Passive comparison of closed P2 gaps with verified starting conditions."""

import struct
from collections import deque

from .bde_feedback import (
    CYCLIC_FIELDS,
    NORMAL_VALVES,
    cyclic_sample,
    operating_context,
    room_sample,
)
from .bde_window import (
    CYCLE_START,
    MAX_GAP_MS,
    MAX_REGULAR_CLOSE_MS,
    MAX_ROTATION_MS,
    MIN_ROTATION_MS,
    MIN_STREAM_MS,
    regular_close,
)

# The action names refer to the transition whose *starting* state was seen.
_BASELINES = {
    "boost": {
        action: {**operating_context("boost", active), "valves": NORMAL_VALVES}
        for action, active in (("turn_on", False), ("turn_off", True))
    },
    "target": {
        action: {**operating_context("target", previous), "valves": NORMAL_VALVES}
        for action, previous in (("decrease", 21.0), ("increase", 20.5))
    },
    # Cyclic evidence can identify a request, never a saved 0196 choice.
    "eco_level": {
        f"from_request_{level}": {
            **operating_context("eco_level", level),
            "valves": NORMAL_VALVES,
        }
        for level in (2, 3)
    },
}
TIMING_SETTINGS = tuple(_BASELINES)
_FAN_SPEEDS = bytes.fromhex("224000c900000010")
_MS = 1_000_000


class ActionTiming:
    """Compare already validated isolated frames. Holds no commands or samples."""

    def __init__(self, setting: str) -> None:
        self._baselines = _BASELINES[setting]
        self._needs_room = setting == "target"
        self._needs_fans = setting == "boost"
        self._required = CYCLIC_FIELDS
        if self._needs_room:
            self._required |= {"room"}
        if self._needs_fans:
            self._required |= {"fan_speeds"}
        # One entry per closed slot. No values or raw traffic retained.
        self._closed: deque[tuple[int, str, int]] = deque(
            maxlen=600_000 // MIN_ROTATION_MS + 1
        )
        self.reset("collecting")

    def reset(self, reason: str) -> None:
        """A new series or undated block has no usable receipt timestamp."""
        self._last_delivery: int | None = None
        self._reset_run(reason)

    def _reset_run(self, reason: str, field: str | None = None) -> None:
        """A dated contradiction ends the run but must still expire on silence."""
        self._status, self._field = reason, field
        self._since: int | None = None
        self._fields: set[str] | None = None
        self._action: str | None = None
        self._rotations = self._run = 0
        self._pending: tuple[int, int] | None = None
        self._last_slot: int | None = None

    def observe(
        self, frame: bytes, now: float, delivery: float, *, ready: bool, fast: bool
    ) -> None:
        """Both timestamps come from the receiver. Never fill in missing clocks."""
        at, received = round(now * 1e9), round(delivery * 1e9)
        self._last_delivery = received
        if self._since is None:
            # Start at the later clock, end at the earlier one. This can only
            # shorten the observation after a reset, never borrow queue time.
            self._since = at
        if self._pending is not None:
            start, wire = self._pending
            self._pending = None
            if regular_close(frame, at - start) and regular_close(
                frame, received - wire
            ):
                self._run += 1
                self._last_slot = wire
                self._status = "matched"
                if self._action is not None:
                    self._closed.append((at, self._action, self._run))
            else:
                self._run = 0
                self._status = "irregular_close"
        if frame.startswith(CYCLE_START):
            if self._fields is not None:
                if self._fields != self._required or self._action is None:
                    self._reset_run("incomplete")
                    return
                self._rotations += 1
                self._field = None
                if self._rotations < 3 or received - self._since < MIN_STREAM_MS * _MS:
                    self._status = "collecting"
                elif not ready or not fast:
                    self._status = "timing" if not ready else "local_delay"
                    self._run = 0
                else:
                    self._pending = (at, received)
                    self._status = "awaiting_close"
            self._fields = set()
            return
        # A partial first rotation can contradict the baseline even though it
        # cannot earn credit towards the three complete rotations.
        if self._needs_fans and frame.startswith(_FAN_SPEEDS):
            # The drive percentages in 00D7 cannot prove either fan is turning.
            supply, extract = struct.unpack_from("<ff", frame, 8)
            if not 0 < supply <= 10000:
                self._reset_run("mismatch", "fan_supply_rpm")
            elif not 0 < extract <= 10000:
                self._reset_run("mismatch", "fan_extract_rpm")
            elif self._fields is not None:
                self._fields.add("fan_speeds")
            return
        if (
            self._needs_room
            and (valid := room_sample(frame, reference_trial=True)) is not None
        ):
            if not valid:
                self._reset_run("mismatch", "room")
            elif self._fields is not None:
                self._fields.add("room")
            return
        if (sample := cyclic_sample(frame)) is None:
            return
        name, value = sample
        if self._fields is not None:
            self._fields.add(name)
        if self._action is not None:
            if self._baselines[self._action][name] != value:
                self._reset_run("mismatch", name)
            return
        matches = [
            key for key, fields in self._baselines.items() if fields[name] == value
        ]
        if len(matches) == 1:
            self._action = matches[0]
        elif not matches:
            self._reset_run("mismatch", name)

    def restart_series(self) -> None:
        """Discard both historical and in-progress diagnostic comparisons."""
        self._closed.clear()
        self.reset("collecting")

    def peaks(self, now: float) -> dict[str, int]:
        """Count only closures in the last ten minutes of this receive series."""
        peaks = dict.fromkeys(self._baselines, 0)
        end = round(now * 1e9)
        length = 0
        for at, action, consecutive in self._closed:
            if 0 <= end - at < 600_000 * _MS:
                # The first retained slot may be mid-run. A new run always
                # starts at one, even if it has exactly the same direction.
                length = min(length + 1, consecutive)
                peaks[action] = max(peaks[action], length)
        return peaks

    def report(self, now: float) -> dict:
        """An expired series cannot stand in for the current operating state."""
        at = round(now * 1e9)
        stale = (
            (
                self._last_delivery is not None
                and not 0 <= at - self._last_delivery <= MAX_GAP_MS * _MS
            )
            or (
                self._pending is not None
                and at - self._pending[1] > MAX_REGULAR_CLOSE_MS * _MS
            )
            or (
                self._pending is None
                and self._run
                and self._last_slot is not None
                and at - self._last_slot > MAX_ROTATION_MS * _MS
            )
        )
        return {
            "status": "stale" if stale else self._status,
            "mismatch_field": None if stale else self._field,
            "action": self._action if not stale and self._run else None,
            "consecutive_closed_slots": 0 if stale else self._run,
        }
