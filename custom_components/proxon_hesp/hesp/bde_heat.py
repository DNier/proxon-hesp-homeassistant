"""One explicit P2 Comfort permission check or change, never a room PTC."""

from math import isfinite

from .bde_feedback import operating_context
from .bde_mode import PANEL_MAX_AGE_SECONDS
from .bde_ptc import (
    _ACK,
    _CONTROL,
    _CONTROL_REPLY,
    _COOLING,
    _COOLING_REPORT,
    _MODE,
    _PRIMARY,
    _PRIMARY_REPLY,
    _REQUIRED,
    PtcObservation,
)
from .bde_transaction import TIMEOUT, BdeTransaction, FeedbackMismatch, _Step
from .bde_window import (
    CYCLE_START,
    MAX_ROTATION_MS,
    BdeWindow,
    DeliveryWindow,
    rotation_in_time,
)

_YES = b"\x01\0"
_NO = bytes(2)
_CONTEXT = {body[:8]: body for body in _REQUIRED}
_COOLING_REPLY = bytes.fromhex("1240002a02000004")


class _HeatWindow(BdeWindow):
    _replies = frozenset(
        (
            bytes.fromhex("1240009101000004"),
            _COOLING_REPLY,
            _PRIMARY_REPLY,
            _CONTROL_REPLY,
            _ACK,
        )
    )


class _HeatDelivery(DeliveryWindow):
    _window = _HeatWindow


def _panel_reads(word: bytes) -> list[_Step]:
    return [
        _Step(_MODE, b"\x03\0"),
        _Step(_COOLING, _YES),
        _Step(_PRIMARY, word),
        _Step(_CONTROL, word),
    ]


class HeatPermission(BdeTransaction):
    """Read both choices, optionally change 023F once, then compare again.

    The initial reads establish the actual baseline even when HA has never
    seen either word. Only a fresh complete comparison can release SET. The
    following pair is its immediate readback. A separate panel comparison
    verifies that the mode and cooling choice survived the operation.
    """

    _delivery_window = _HeatDelivery

    def __init__(self, requested: bool | None, started: float, previous: bool | None):
        if not isfinite(started) or any(
            x is not None and type(x) is not bool for x in (requested, previous)
        ):
            raise ValueError("Invalid heat-element permission")
        self.key = "ptc"
        self.requested = requested
        self.previous = previous
        self.deadline = started + TIMEOUT
        self._initial = operating_context(self.key, False)
        self._final = self._initial.copy()
        self._panel = PtcObservation()
        self._delivery_at = None
        self._steps = _panel_reads(_YES if previous else _NO)
        if requested is not None:
            word = _YES if requested else _NO
            self._steps.extend(
                [
                    _Step(_PRIMARY, word, write=True),
                    _Step(_PRIMARY, word),
                    _Step(_CONTROL, word),
                    *_panel_reads(word),
                ]
            )
        self._start_window(started)

    def _send_limit(self) -> float | None:
        if self._steps and self._steps[0].write:
            limit = super()._send_limit()
            if limit is None:
                return None
            # Reserve the six following reads and the final closing trigger.
            return min(limit, self.deadline - 7 * MAX_ROTATION_MS / 1000)
        return super()._send_limit()

    def _sample(self, frame: bytes) -> tuple[str, bytes] | None:
        sample = super()._sample(frame)
        body = _CONTEXT.get(frame[:8])
        if body is not None and frame[:-2] != body:
            field = "cooling" if body == _COOLING_REPORT else "ptc"
            raise FeedbackMismatch(sample[0] if sample else field)
        return sample

    def check_reservation(self, frame: bytes, *, final: bool = False) -> None:
        super().check_reservation(frame, final=final)
        if frame[:8] == _COOLING_REPLY and frame[8:-2] != _YES:
            raise FeedbackMismatch("cooling")
        if frame[:7] in (_PRIMARY_REPLY[:7], _CONTROL_REPLY[:7], _ACK[:7]):
            # An unrelated direct exchange cannot extend a pending reservation.
            raise FeedbackMismatch("ptc")

    def _receive(
        self, data: bytes, now: float, delivered_at: float, queued_past_slot: bool
    ) -> bytes | None:
        self._panel.receive(data, delivered_at)
        trigger = data.startswith(CYCLE_START)
        if self._first is not None:
            if len(data) < 10 or len(data) != 10 + data[7] // 2:
                raise ValueError("Interrupted permission comparison")
            if trigger and not all(
                rotation_in_time(round(end * 1e9) - round(start * 1e9))
                for start, end in ((self._last, now), (self._delivery_at, delivered_at))
            ):
                raise ValueError("Non-consecutive permission reads")

        if self._response and not self.write_attempted:
            if data[:8] == _COOLING_REPLY and data[8:-2] != _YES:
                raise FeedbackMismatch("cooling")
            if self._response[:8] == _PRIMARY_REPLY and data[:8] == _PRIMARY_REPLY:
                # The parser still checks the entire reply, checksum and timing.
                word = data[8:-2]
                if word not in (_NO, _YES):
                    raise FeedbackMismatch("ptc")
                if self.previous is None:
                    self.previous = word == _YES
                    self._response = _PRIMARY_REPLY + word
                    self._steps[1] = _Step(_CONTROL, word)
                if self.requested is self.previous:
                    # Still require the second word and the complete rotation.
                    del self._steps[2:]

        closing = trigger and not self._steps
        changing = (
            trigger and self._steps and self._steps[0].write and not self._response
        )
        if closing or changing:
            evidence = self._panel.permission_comparison(now, PANEL_MAX_AGE_SECONDS)
            expected = self.requested if self.write_attempted else self.previous
            if evidence is None or evidence["ptc"] is not expected:
                raise FeedbackMismatch("ptc")
        elif trigger and self.write_attempted and len(self._steps) == 4:
            pair = self._panel.snapshot(now, PANEL_MAX_AGE_SECONDS)
            if pair is None or pair["value_at_readback"] is not self.requested:
                raise FeedbackMismatch("ptc")

        packet = super()._receive(data, now, delivered_at, queued_past_slot)
        if self._first is not None and self._gate.irregular_close:
            raise ValueError("Irregular permission reply boundary")
        if packet is not None:
            self._delivery_at = delivered_at
        elif trigger and self._first is not None and not closing:
            raise ValueError("Missed permission slot")
        # A regular 02DF only closes one answer. Require the complete final
        # rotation and its next trigger before crediting either a read or a SET.
        self.confirmed = bool(closing and self.confirmed)
        return packet
