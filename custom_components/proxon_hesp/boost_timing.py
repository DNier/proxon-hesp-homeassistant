"""Passive P2 boost timing. Only a confirmed start can bind a duration."""

from dataclasses import dataclass
from math import isfinite

from .const import STALE_SECONDS
from .hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    Reading,
)

# One regular P2 rotation takes about five seconds. Never join two ON
# observations across a missed rotation, even while general telemetry is fresh.
MAX_FLAG_INTERVAL = 6.5
TIMER_STATES = ("off", "active_unknown", "active_estimated")
# Direct replies can contradict the current mode or request. Controller
# feedback (0192) can lag, and the stored Eco selection (0196) is independent.
_MODE_SOURCES = ("operating_mode", BDE_MODE_KEY)
_REQUEST_SOURCES = ("fan_level", BDE_FAN_POINTS[0x019D])
_SOURCES = frozenset(
    (
        "intensive_ventilation",
        *_MODE_SOURCES,
        *_REQUEST_SOURCES,
        BDE_BOOST_KEY,
        BDE_DURATION_KEY,
    )
)


@dataclass(slots=True)
class _FlagRun:
    """Keep bounds on one sequence of received flags, without buffering frames."""

    preceding_off: float
    first_on: float
    preset_before: int | None
    on_reports: int = 0
    longest_gap: float = 0
    confirmed_minutes: int | None = None
    preset_replies_during_run: int = 0
    unmapped_presets_during_run: int = 0

    def finish(self, last_on: float, first_off: float) -> dict:
        # This brackets the observed edges, not physical switching times.
        return {
            "on_reports": self.on_reports,
            "longest_flag_interval_s": round(self.longest_gap, 6),
            "first_on_to_first_off_s": round(first_off - self.first_on, 6),
            "first_on_to_last_on_s": round(last_on - self.first_on, 6),
            "preceding_off_to_first_off_s": round(first_off - self.preceding_off, 6),
            "preset_before_start_minutes": self.preset_before,
            "confirmed_start_minutes": self.confirmed_minutes,
            "preset_replies_during_run": self.preset_replies_during_run,
            "unmapped_presets_during_run": self.unmapped_presets_during_run,
        }


class BoostTiming:
    """Track one observed OFF -> ON edge, independent of fan rpm and wall time."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._last: float | None = None
        self._active: bool | None = None
        self._start: float | None = None
        self._minutes: int | None = None
        self._preset: tuple[int, float] | None = None
        self._run: _FlagRun | None = None
        self._completed: dict | None = None
        self.expires_at: float | None = None

    def _fresh(self, now: float) -> bool:
        return self._last is not None and 0 <= now - self._last <= MAX_FLAG_INTERVAL

    def last_run(self, now: float) -> dict | None:
        """Only report a whole observed OFF → ON … ON → OFF sequence."""
        if not self._fresh(now):
            return None
        return self._completed.copy() if self._completed is not None else None

    def _forget_estimate(self, *, keep_duration: bool = False) -> None:
        # A conflicting demand can precede the OFF flag. Keep the passive
        # observations independent of any countdown or command result.
        self._start = None
        if keep_duration and self._minutes is not None:
            # Keep the verified start setting only while this same run is fresh.
            self.expires_at = self._last + MAX_FLAG_INTERVAL
        else:
            self._minutes = self.expires_at = None

    def _observe_preset(self, value, now: float | None) -> None:
        mapped = type(value) is int and value > 0
        valid = mapped and now is not None
        if self._active is False:
            self._preset = (value, now) if valid else None
        elif self._run is not None:
            self._run.preset_replies_during_run += 1
            self._run.unmapped_presets_during_run += int(not mapped)
        if not valid:
            self._forget_estimate(keep_duration=True)

    def _observe_flag(self, active: bool, now: float) -> None:
        if self._last is None or not 0 < now - self._last <= MAX_FLAG_INTERVAL:
            self.reset()
        elif active and self._active is False:
            self._completed = None
            before = None
            if self._preset and 0 < now - self._preset[1] < STALE_SECONDS:
                before = self._preset[0]
            self._preset = None
            self._run = _FlagRun(self._last, now, before)
            self._start = now
        if self._run is not None:
            run = self._run
            run.longest_gap = max(run.longest_gap, now - self._last)
            if active:
                run.on_reports += 1
            else:
                self._completed = run.finish(self._last, now)
                self._run = None
        if not active:
            self._forget_estimate()
        self._active, self._last = active, now
        self.expire(now)

    def observe(
        self,
        source: str,
        readings: list[Reading],
        now: float | None,
        *,
        processed_at: float | None = None,
    ) -> None:
        if source not in _SOURCES:
            return
        # Use the transport delivery for spacing. A delayed or ambiguous
        # batch still supplies telemetry, but cannot bridge a missing rotation.
        if now is not None and (
            not isfinite(now)
            or (self._last is not None and now < self._last)
            or (
                processed_at is not None
                and not 0 <= processed_at - now <= MAX_FLAG_INTERVAL
            )
        ):
            now = None
        value = next((r.value for r in readings if r.key == source), None)
        if source != "intensive_ventilation":
            # Other sources can contradict a run but never start or end one.
            if source == BDE_DURATION_KEY:
                self._observe_preset(value, now)
            elif (
                (source in _MODE_SOURCES and value != "comfort")
                or (source in _REQUEST_SOURCES and value != 4)
                or (source == BDE_BOOST_KEY and value is not True)
            ):
                self._forget_estimate()
            return
        if now is None or type(value) is not bool:
            self.reset()
            return
        self._observe_flag(value, now)

    def confirm(self, sent: float, confirmed: float, minutes: int, now: float) -> None:
        """Attach only the preset verified by the same successful HA transaction."""
        if (
            self._minutes is None
            and self._start is not None
            and self._run is not None
            and self._fresh(now)
            and all(isfinite(t) for t in (sent, confirmed, now))
            # A stop and manual restart during a delayed confirmation must
            # not transfer the old preset to the new run.
            and self._run.preceding_off <= sent < self._start <= confirmed <= now
            and type(minutes) is int
            and minutes > 0
        ):
            self._minutes = minutes
            self._run.confirmed_minutes = minutes
            self.expire(now)

    def remaining(self, now: float) -> int | None:
        """Round up until the estimate expires. Only 01F8 can report OFF."""
        if self._minutes is None or self._start is None or not self._fresh(now):
            return None
        # Compare with the same absolute boundary used by expire(). Subtracting
        # now from the final deadline can round a whole minute slightly up.
        elapsed = round((now - self._start) / 60)
        if now < self._start + elapsed * 60:
            elapsed -= 1
        return self._minutes - elapsed if elapsed < self._minutes else None

    def expire(self, now: float) -> bool:
        """Schedule exact minute boundaries on the existing HA expiry timer."""
        previous = self.expires_at
        if not isfinite(now) or (self._last is not None and now < self._last):
            self.reset()
            return previous is not None
        if not self._fresh(now):
            # Invalidate even a pending start. A queued flag may still count
            # towards the passive report, but cannot revive this estimate.
            self._forget_estimate()
            return previous is not None
        if self._minutes is not None:
            left = self.remaining(now)
            if left is None:
                self._forget_estimate(keep_duration=True)
            else:
                change = self._start + (self._minutes - left + 1) * 60
                self.expires_at = min(change, self._last + MAX_FLAG_INTERVAL)
        return previous is not None and now >= previous

    def snapshot(self, active: bool, now: float) -> dict:
        if not active:
            return {"status": "off", "remaining_minutes": 0}
        left = self.remaining(now)
        result = {
            "status": "active_unknown" if left is None else "active_estimated",
            "remaining_minutes": left,
        }
        if self._minutes is not None and self._fresh(now):
            result["duration_at_start_minutes"] = self._minutes
        return result
