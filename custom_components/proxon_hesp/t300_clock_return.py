"""Correlate completed T300 polls and explicit D06 observations after a gap.

Passive history only. There is no scheduling, clock permission or I/O here.
Keep one observation per confirmed long gap within the current coordinator.
"""

from datetime import datetime, timedelta

from .t300_clock_pair import ClockReading, HostTimeline
from .t300_gap import minimum_gap


class ClockReturn:
    """Observe the first comparison after two regular polls on the same link."""

    def __init__(self, interval: timedelta) -> None:
        self._interval = interval.total_seconds()
        self._minimum = minimum_gap(interval).total_seconds()
        self._report: dict | None = None
        self._active = False
        self._generation: int | None = None
        self._first = self._last = 0.0
        self._second: float | None = None
        self._timeline: HostTimeline | None = None
        self._previous: ClockReading | None = None

    def snapshot(self) -> dict | None:
        return dict(self._report) if self._report is not None else None

    def stop(self, reason: str) -> None:
        """Never complete an interrupted comparison using a later connection."""
        if self._active:
            self._report["status"] = reason
            self._active = False
            self._previous = None

    def returned(self, gap: dict, generation: int | None) -> None:
        """Use completed block timestamps, independent of the I59/I60 value."""
        self.stop("poll_failed")
        elapsed = gap["sample_interval_ns"]
        if elapsed is None or elapsed < self._minimum * 1e9:
            return
        before, after = gap["before"], gap["after"]
        self._report = {
            "gap_seconds": round(elapsed / 1e9, 3),
            "failed_polls": gap["failed_cycles"],
            "first_poll_id": after["poll_id"],
            "first_poll_utc": after["request_end_utc"],
            "second_poll_id": None,
            "second_poll_utc": None,
            "first_check_utc": None,
            "second_check_utc": None,
            "status": "awaiting_second_poll",
        }
        self._active = True
        self._generation = generation
        self._second = None
        self._first = self._last = after["request_end_monotonic_ns"] / 1e9
        self._timeline = HostTimeline(
            self._first, datetime.fromisoformat(after["request_end_utc"])
        )
        if generation is None:
            self.stop("unknown_connection")
        elif not self._timeline.observe(
            self._first - elapsed / 1e9,
            datetime.fromisoformat(before["request_end_utc"]),
        ):
            self.stop("ha_time_discontinuity")

    def _continuous(self, generation: int | None, stamp: float, utc: datetime) -> bool:
        if not self._active:
            return False
        since = stamp - self._last
        if generation != self._generation:
            self.stop("connection_changed")
        elif since < 0 or not self._timeline.observe(stamp, utc):
            self.stop("ha_time_discontinuity")
        elif since >= 2 * self._interval:
            self.stop("previous_poll_too_old")
        elif self._second is not None and stamp - self._second >= 2 * self._interval:
            # A comparison much later in the day cannot be credited to this return.
            self.stop("clock_pair_missing")
        return self._active

    def poll(self, block: dict, generation: int | None) -> None:
        """Only the final block from a successful full poll can advance this."""
        if not self._active:
            return
        end = datetime.fromisoformat(block["request_end_utc"])
        stamp = block["request_end_monotonic_ns"] / 1e9
        if not self._continuous(generation, stamp, end):
            return
        self._last = stamp
        report = self._report
        if self._second is None and stamp - self._first >= self._interval:
            self._second = stamp
            report.update(
                second_poll_id=block["poll_id"],
                second_poll_utc=block["request_end_utc"],
                status="awaiting_clock_pair",
            )

    def observe(self, reading: ClockReading) -> None:
        """Never include a D06 observation taken before stable reception."""
        interval = reading.interval
        if not self._continuous(interval.generation, interval.sent, interval.start):
            return
        if not self._continuous(interval.generation, interval.received, interval.end):
            return
        if self._second is None:
            return
        if self._previous is None:
            self._previous = reading
            self._report.update(
                first_check_utc=interval.end.isoformat(),
                status="first_observation",
            )
            return
        self._report["second_check_utc"] = interval.end.isoformat()
        self.stop(reading.compare(self._previous))
