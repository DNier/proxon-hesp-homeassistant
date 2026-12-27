"""Cross-check consecutive explicit T300 readings. No scheduling or permissions."""

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .clock_observation import (
    ClockSample,
    check_pair,
    dst_shift_minutes,
    matches_dst_shift,
)
from .t300_clock import T300Clock
from .t300_reference import REFERENCE_TIMEOUT_SECONDS

# Provisional observation limits, aligned with the P2 comparison. A second
# sample cannot be inferred from the seven fields in a single D06 response.
MIN_SEPARATION = 4
MAX_SPAN = 30
HOST_TOLERANCE = timedelta(seconds=1)


@dataclass(slots=True)
class HostTimeline:
    """Bound wall-time drift across all receipts and dispatches in one comparison."""

    stamp: float
    utc: datetime
    _low: timedelta = field(init=False, default=timedelta())
    _high: timedelta = field(init=False, default=timedelta())

    def observe(self, stamp: float, utc: datetime) -> bool:
        # Comparing only neighbouring events can hide a sequence of small
        # clock adjustments. Two extrema cover all pairs in constant space.
        elapsed = stamp - self.stamp
        if not math.isfinite(elapsed):
            return False
        drift = (utc - self.utc) - timedelta(seconds=elapsed)
        self._low = min(self._low, drift)
        self._high = max(self._high, drift)
        return self._high - self._low <= HOST_TOLERANCE


@dataclass(frozen=True, slots=True)
class SnapshotInterval:
    """Bound the acquisition itself, excluding any wait for the minute guard."""

    start: datetime
    end: datetime
    sent: float
    received: float
    generation: int

    @property
    def reason(self) -> str | None:
        elapsed = self.received - self.sent
        if (
            not math.isfinite(elapsed)
            or elapsed < 0
            or abs((self.end - self.start).total_seconds() - elapsed)
            > HOST_TOLERANCE.total_seconds()
        ):
            return "ha_time_discontinuity"
        if elapsed >= REFERENCE_TIMEOUT_SECONDS:
            return "slow_clock_read"
        return None


@dataclass(frozen=True, slots=True)
class ClockReading:
    """A single valid manual observation on one coordinator and connection."""

    clock: T300Clock
    interval: SnapshotInterval

    def _sample(self) -> ClockSample:
        return ClockSample(
            self.clock.device_minute.replace(tzinfo=None),
            self.clock.observed_at_local,
            self.interval.received,
        )

    def compare(self, previous: ClockReading | None) -> str:
        """Review direction only. Never authorize a write or clear an old command."""
        if reason := self.interval.reason or self._sample().reason:
            return reason
        if previous is None:
            return "first_observation"
        if previous.interval.generation != self.interval.generation:
            return "connection_changed"
        if (
            previous.clock.observed_at_local.tzinfo
            != self.clock.observed_at_local.tzinfo
        ):
            return "ha_timezone_changed"
        if self.interval.sent - previous.interval.received < MIN_SEPARATION:
            return "too_close"
        if self.interval.received - previous.interval.sent >= MAX_SPAN:
            return "previous_too_old"
        if previous.interval.reason:
            return "inconsistent_samples"
        earlier = previous.interval
        times = HostTimeline(earlier.sent, earlier.start)
        if not (
            times.observe(earlier.received, earlier.end)
            and times.observe(self.interval.sent, self.interval.start)
            and times.observe(self.interval.received, self.interval.end)
        ):
            return "inconsistent_samples"
        return check_pair(previous._sample(), self._sample())

    def describe_pair(self, previous: ClockReading | None) -> dict:
        """Explain a time-change offset without scheduling a read or correction."""
        status = self.compare(previous)
        report = {
            "status": status,
            "previous_at_utc": previous.interval.end.isoformat() if previous else None,
            "current_at_utc": self.interval.end.isoformat(),
        }
        local = self.clock.observed_at_local
        if (shift := dst_shift_minutes(local)) is not None:
            result = status
            if previous is not None and status in ("device_behind", "device_ahead"):
                result = (
                    "matches_expected_shift"
                    if matches_dst_shift(previous._sample(), self._sample(), local)
                    else "unexpected_dst_offset"
                )
            report["time_change"] = {
                "expected_change_minutes": shift,
                "status": result,
            }
        return report
