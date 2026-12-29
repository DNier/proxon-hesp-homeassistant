"""Comfort boost duration. The switch and number share the boost setting."""

import math
from dataclasses import dataclass

from .bde_feedback import operating_context
from .bde_transaction import TIMEOUT, BdeTransaction, FeedbackMismatch, _Step
from .bde_window import BdeWindow, DeliveryWindow
from .decoder import BDE_PRESET_MENU

# PROXON P series manual, section D.4. Other panels may accept values
# off this grid. They are not selectable presets for this panel.
MINUTES = BDE_PRESET_MENU
# The menu is established. The P2 write and readback are still pending.
P2_PRESET_VERIFIED = False


@dataclass(frozen=True, slots=True)
class PresetChange:
    """Keep the saved value separate from the duration of a running boost."""

    previous: int
    requested: int

    def __post_init__(self):
        for value in (self.previous, self.requested):
            if type(value) is not int or value not in MINUTES:
                raise ValueError("Invalid Comfort preset")

    def prepare(self, started: float, *, active: bool) -> PresetTrial | None:
        if self.previous == self.requested:
            return None
        return PresetTrial(self, started, active=active)


class _PresetWindow(BdeWindow):
    """Only the isolated duration trial expects a SET acknowledgement for 0195."""

    _replies = frozenset(
        (bytes.fromhex("1240009501000002"), bytes.fromhex("13c0009501000000"))
    )


class _PresetDelivery(DeliveryWindow):
    _window = _PresetWindow


class PresetTrial(BdeTransaction):
    """Read, change only 0195, then require a fresh exact direct readback.

    Unchanged cyclic signals establish that the panel context persisted.
    They cannot confirm the preset. The P2 live allowlist stays separate.
    """

    _delivery_window = _PresetDelivery

    def __init__(self, change: PresetChange, started: float, *, active: bool):
        if (
            type(change) is not PresetChange
            or change.previous == change.requested
            or type(active) is not bool
            or not math.isfinite(started)
        ):
            raise ValueError("Invalid duration trial")
        self.key = "duration"
        self.previous = change.previous
        self.requested = change.requested
        self.deadline = started + TIMEOUT
        self._initial = operating_context("boost", active)
        self._final = self._initial.copy()
        desired = bytes([change.requested])
        self._steps = [
            _Step(0x0195, bytes([change.previous])),
            _Step(0x0195, desired, write=True),
            _Step(0x0195, desired),
        ]
        self._start_window(started)

    def check_reservation(self, frame: bytes, *, final: bool = False) -> None:
        super().check_reservation(frame, final=final)
        if frame[:8] == bytes.fromhex("1240009501000002"):
            expected = self.requested if final else self.previous
            if frame[8:-2] != bytes([expected]):
                raise FeedbackMismatch("duration")

    @property
    def verified_minutes(self) -> int | None:
        """Neither the initial read nor the empty acknowledgement sets the UI."""
        return self.requested if self.confirmed else None
