"""Cross-check consecutive explicit T300 readings. No scheduling or permissions."""

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from .clock_observation import (
    ClockSample,
    MinuteBounds,
    check_pair,
    dst_shift_minutes,
    matches_dst_shift,
)
from .t300_clock import T300Clock
from .t300_reference import REFERENCE_TIMEOUT_SECONDS
from .t300_write_plan import ClockProposal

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
    _last_utc: datetime = field(init=False)
    _low: timedelta = field(init=False, default=timedelta())
    _high: timedelta = field(init=False, default=timedelta())

    def __post_init__(self) -> None:
        self._last_utc = self.utc

    def observe(self, stamp: float, utc: datetime) -> bool:
        # Comparing only neighbouring events can hide a sequence of small
        # clock adjustments. Two extrema cover all pairs in constant space.
        # A reversal invalidates the run even inside the drift tolerance.
        elapsed = stamp - self.stamp
        if not math.isfinite(elapsed) or utc < self._last_utc:
            return False
        self._last_utc = utc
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
            or self.end < self.start
            or abs((self.end - self.start).total_seconds() - elapsed)
            > HOST_TOLERANCE.total_seconds()
        ):
            return "ha_time_discontinuity"
        if elapsed >= REFERENCE_TIMEOUT_SECONDS:
            return "slow_clock_read"
        return None


def _continuous_host(first: SnapshotInterval, *later: SnapshotInterval) -> bool:
    """Keep the one-second allowance for the entire observation sequence."""
    timeline = HostTimeline(first.sent, first.start)
    if not timeline.observe(first.received, first.end):
        return False
    return all(
        timeline.observe(interval.sent, interval.start)
        and timeline.observe(interval.received, interval.end)
        for interval in later
    )


@dataclass(frozen=True, slots=True)
class ClockReading:
    """A single valid manual observation on one coordinator and connection."""

    clock: T300Clock
    interval: SnapshotInterval
    _bounds: MinuteBounds | None = None
    progress_error: str | None = None

    def _sample(self) -> ClockSample:
        return ClockSample(
            self.clock.device_minute.replace(tzinfo=None),
            self.clock.observed_at_local,
            self.interval.received,
        )

    def _continuity(self, previous: ClockReading | None) -> str | None:
        """Only comparable observations constrain progress of the same clock."""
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
        if previous.interval.reason or self.interval.sent < previous.interval.received:
            return "inconsistent_samples"
        if not _continuous_host(previous.interval, self.interval):
            return "inconsistent_samples"
        return None

    def preceded_by(self, previous: ClockReading | None) -> ClockReading:
        """Keep two bounds, never a chain of readings or a cached comparison."""
        if previous is None or self._continuity(previous):
            return self
        if (
            self.clock.observed_at_local.utcoffset()
            != previous.clock.observed_at_local.utcoffset()
            or self.clock.device_minute.utcoffset()
            != previous.clock.device_minute.utcoffset()
        ):
            return self
        advance = self.clock.device_minute - previous.clock.device_minute
        if advance < timedelta():
            return self
        if previous.progress_error and not advance:
            return replace(self, progress_error=previous.progress_error)
        prior = MinuteBounds.observed(
            previous.interval.sent, previous.interval.received
        )
        current = MinuteBounds.observed(self.interval.sent, self.interval.received)
        if advance > timedelta(minutes=1) and isinstance(
            current.follow(prior, advance), str
        ):
            # A jump incompatible even with the adjacent reading starts a
            # new series. A plausible gap must preserve older constraints.
            return self
        bounds = current.follow(previous._bounds or prior, advance)
        if isinstance(bounds, str):
            return replace(self, progress_error=bounds)
        return replace(self, _bounds=bounds)

    def compare(self, previous: ClockReading | None) -> str:
        """Review direction only. Never authorize a write or clear an old command."""
        if reason := self._continuity(previous):
            return reason
        if self.progress_error:
            return self.progress_error
        if previous.progress_error:
            return "first_observation"
        if self.interval.sent - previous.interval.received < MIN_SEPARATION:
            return "too_close"
        if self.interval.received - previous.interval.sent >= MAX_SPAN:
            return "previous_too_old"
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


@dataclass(frozen=True, slots=True)
class PairMinute:
    """One HA reference for the next explicit D06 reading, never an intent."""

    first: SnapshotInterval
    second: SnapshotInterval
    proposal: ClockProposal

    @classmethod
    def from_pair(
        cls, previous: ClockReading | None, current: ClockReading, pair: dict
    ) -> PairMinute | None:
        if (
            previous is None
            or pair["status"] not in ("device_behind", "device_ahead")
            or pair.get("time_change", {}).get("status") == "unexpected_dst_offset"
        ):
            return None
        clock = current.clock
        return cls(
            previous.interval,
            current.interval,
            ClockProposal(
                current.interval.end, clock.observed_at_local.tzinfo, clock.raw_words[6]
            ),
        )

    def describe(self, clock: T300Clock) -> dict:
        return {
            "local": self.proposal.target_minute.isoformat(timespec="minutes"),
            "first_at_utc": self.first.end.isoformat(),
            "second_at_utc": self.second.end.isoformat(),
            "differences": [
                address
                for address, expected in self.proposal.readback_expectation
                if clock.raw_words[address - 200] != expected
            ],
        }

    def follow_up(self, reading: ClockReading) -> dict | None:
        """Check all seven fields independently of an apparent device jump."""
        interval = reading.interval
        host = reading.clock.observed_at_local
        if (
            interval.generation != self.second.generation
            or host.tzinfo != self.proposal.timezone
            or host.replace(second=0, microsecond=0) != self.proposal.target_minute
            or interval.sent <= self.second.received
            or interval.start <= self.second.end
            or interval.received - self.first.sent >= MAX_SPAN
            or not _continuous_host(self.first, self.second, interval)
            or reading.progress_error
        ):
            return None
        report = self.describe(reading.clock)
        report["checked_at_utc"] = interval.end.isoformat()
        report["status"] = (
            "observed_difference" if report["differences"] else "observed_match"
        )
        return report
