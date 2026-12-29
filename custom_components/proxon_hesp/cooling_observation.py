"""Receive-only P2 cooling comparisons, with a selection proven in Comfort only."""

from collections import deque
from math import isfinite
from typing import NamedTuple

from .const import STALE_SECONDS
from .hesp.bde_window import (
    CYCLE_START,
    P2Sequence,
    reply_close,
    reply_in_time,
    valid_cooling_timing,
)
from .hesp.decoder import (
    BDE_COOLING_KEY,
    BDE_COOLING_REPORT,
    BDE_MODE_KEY,
    BDE_MODES,
    MODES,
    Reading,
)

_MODE = "operating_mode"
# Require a direct answer between two complete neighbouring reports, in order.
_SEQUENCE = (_MODE, BDE_COOLING_REPORT, BDE_COOLING_KEY, _MODE, BDE_COOLING_REPORT)
_COOLING_REPLY = bytes.fromhex("1240002a02000004")
_SECOND_NS = 1_000_000_000
_STALE_NS = round(STALE_SECONDS * _SECOND_NS)


def _ns(seconds: float | None) -> int | None:
    """Round each monotonic instant before subtracting at a time boundary."""
    if seconds is None or not isfinite(seconds):
        return None
    return round(seconds * _SECOND_NS)


class CoolingSlot(NamedTuple):
    """One intact exchange on a single receiver clock."""

    start_ns: int
    answer_ns: int
    end_ns: int

    def within(self, lower_ns: int, upper_ns: int) -> bool:
        # Adjacent receipts may share a timestamp on a coarse clock.
        return lower_ns <= self.start_ns and self.end_ns <= upper_ns


class CoolingReplyWindow:
    """Observe three consecutive P2 deliveries without granting any send rights."""

    def __init__(self) -> None:
        self._start: int | None = None
        self._answer: int | None = None

    def feed(self, data: bytes, at_ns: int | None) -> CoolingSlot | None:
        """Return all three receipt times only on the immediate regular close."""
        start, answer = self._start, self._answer
        self._start = self._answer = None
        if at_ns is None:
            return None
        if data.startswith(CYCLE_START):
            if P2Sequence.complete_frames(data) == [data]:
                self._start = at_ns
        elif start is not None:
            if answer is None:
                if (
                    data.startswith(_COOLING_REPLY)
                    and reply_in_time(at_ns - start)
                    and P2Sequence.complete_frames(data) == [data]
                ):
                    self._start, self._answer = start, at_ns
            elif reply_close(data, at_ns - start, at_ns - answer) and (
                P2Sequence.complete_frames(data) == [data]
            ):
                return CoolingSlot(start, answer, at_ns)
        return None


class _Sample(NamedTuple):
    source: str
    value: int | str
    received_ns: int


class _Comparison(NamedTuple):
    """Keep the original neighbours even if a later report has the same value."""

    mode: _Sample
    before: _Sample
    readback: _Sample
    next_mode: _Sample
    after: _Sample


class CoolingObservation:
    """Keep independent wire observations, never a setting for command planning."""

    def __init__(self) -> None:
        self._window: deque[_Sample] = deque(maxlen=len(_SEQUENCE))
        self._words: dict[str, _Sample] = {}
        self._comparison: _Comparison | None = None
        self._slot = CoolingReplyWindow()
        self._closed: CoolingSlot | None = None

    def receive(self, data: bytes, received: float | None) -> None:
        """Before decoding, check the exact next block even for non-sensor traffic."""
        slot = self._slot.feed(data, _ns(received))
        if slot is not None:
            direct = self._words.get(BDE_COOLING_KEY)
            if direct is not None and direct.received_ns == slot.answer_ns:
                self._closed = slot

    def reset(self) -> None:
        self._words.clear()
        self._slot = CoolingReplyWindow()
        self._closed = None
        self._break_sequence()

    def _break_sequence(self) -> None:
        self._window.clear()
        self._comparison = None

    def reject(self, source: str) -> None:
        """A damaged candidate must not disappear between two usable reports."""
        if source == BDE_COOLING_KEY:
            self._closed = None
        if source in _SEQUENCE or source == BDE_MODE_KEY:
            self._break_sequence()
            self._words.pop(source, None)

    def observe(
        self, source: str, readings: list[Reading], received: float | None, now: float
    ) -> None:
        if source not in _SEQUENCE and source != BDE_MODE_KEY:
            return
        value = next((r.value for r in readings if r.key == source), None)
        if source == _MODE:
            valid = value in MODES.values()
        elif source == BDE_MODE_KEY:
            valid = value in BDE_MODES.values()
        else:
            valid = type(value) is int and value in (0, 1)
        stamp, now_ns = _ns(received), _ns(now)
        if (
            not valid
            or stamp is None
            or now_ns is None
            or not 0 <= now_ns - stamp < _STALE_NS
        ):
            self.reject(source)
            return
        if source in (_MODE, BDE_MODE_KEY):
            mode = next(
                (s.value for s in reversed(self._window) if s.source == _MODE), None
            )
            if mode != value:
                self._break_sequence()
            # A direct response may veto, but never replace a periodic 020A.
            if source == BDE_MODE_KEY:
                return
        if self._window:
            previous = self._window[-1]
            # HA can receive 020A and the following 022C in a single read.
            # The direct reply must still be strictly between the two cycles.
            same_cycle = previous.source == _MODE and source == BDE_COOLING_REPORT
            if stamp < previous.received_ns or (
                stamp == previous.received_ns and not same_cycle
            ):
                self._break_sequence()
        sample = _Sample(source, value, stamp)
        self._window.append(sample)
        if source == _MODE:
            return
        self._words[source] = sample
        if source == BDE_COOLING_KEY:
            self._closed = None
            self._comparison = None
            return
        if self._comparison is not None and self._comparison.after.value != value:
            self._comparison = None
        if tuple(item.source for item in self._window) != _SEQUENCE:
            return
        if valid_cooling_timing(
            (item.received_ns for item in self._window), units_per_second=_SECOND_NS
        ):
            self._comparison = _Comparison(*self._window)

    def snapshot(self, now: float) -> dict | None:
        """Only attribute a selection to the instant of the observed reply."""
        now_ns = _ns(now)
        if now_ns is None:
            return None

        def word(key: str) -> dict | None:
            sample = self._words.get(key)
            if sample is None or not 0 <= now_ns - sample.received_ns < _STALE_NS:
                return None
            return {
                "value": sample.value,
                "age_seconds": (now_ns - sample.received_ns) // _SECOND_NS,
            }

        direct = word(BDE_COOLING_KEY)
        report = word(BDE_COOLING_REPORT)
        if direct is None and report is None:
            return None
        comparison = None
        selection = None
        slot = self._closed
        trace = self._comparison
        if (
            trace
            and direct
            and report
            and 0 <= now_ns - trace.mode.received_ns < _STALE_NS
        ):
            comparison = {
                "mode": trace.mode.value,
                "report_before": trace.before.value,
                "readback": trace.readback.value,
                "report_after": trace.after.value,
            }
            if (
                slot is not None
                and slot.within(trace.before.received_ns, trace.next_mode.received_ns)
                and trace.mode.value == "comfort"
                and trace.before.value == trace.readback.value == trace.after.value
            ):
                selection = bool(trace.readback.value)
        return {
            "readback": direct,
            "reply_window_confirmed": slot is not None if direct else None,
            "report": report,
            "comparison": comparison,
            "comfort_selection_at_readback": selection,
        }
