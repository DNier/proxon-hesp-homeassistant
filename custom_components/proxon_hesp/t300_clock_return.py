"""Correlate completed T300 polls and explicit D06 observations after a gap.

Passive history only. There is no scheduling, clock permission or I/O here.
Keep one observation per confirmed long gap within the current coordinator.
"""

from collections.abc import Iterator, Sequence
from copy import deepcopy
from datetime import datetime, timedelta

from .t300_clock_pair import ClockReading, HostTimeline
from .t300_gap import minimum_gap


def _poll_times(blocks: Sequence[dict]) -> Iterator[tuple[float, datetime]]:
    """Include both edges of every available block, even for an early clock jump."""
    for block in blocks:
        # A summary from a historical gap can contain only the final receipt.
        if "request_start_monotonic_ns" in block:
            yield (
                block["request_start_monotonic_ns"] / 1e9,
                datetime.fromisoformat(block["request_start_utc"]),
            )
        yield (
            block["request_end_monotonic_ns"] / 1e9,
            datetime.fromisoformat(block["request_end_utc"]),
        )


class GapTimeline:
    """Keep clock bounds across failed cycles without retaining their history."""

    def __init__(self, before: dict) -> None:
        self._stamp = before["request_end_monotonic_ns"] / 1e9
        self._host = HostTimeline(
            self._stamp, datetime.fromisoformat(before["request_end_utc"])
        )
        self.valid = True

    def record(self, stamp: float, utc: datetime) -> bool:
        # A reversal invalidates the run even inside the drift tolerance.
        self.valid = (
            self.valid and stamp >= self._stamp and self._host.observe(stamp, utc)
        )
        self._stamp = stamp
        return self.valid

    def failed(self, failure: dict, blocks: Sequence[dict] = ()) -> None:
        """A failed reopen has a failure receipt but no block timestamps."""
        for stamp, utc in _poll_times(blocks):
            if not self.record(stamp, utc):
                return
        self.record(
            failure["observed_monotonic_ns"] / 1e9,
            datetime.fromisoformat(failure["observed_utc"]),
        )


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
        self._timeline: GapTimeline | None = None
        self._previous: ClockReading | None = None

    def snapshot(self) -> dict | None:
        return deepcopy(self._report)

    def stop(self, reason: str) -> None:
        """Never complete an interrupted comparison using a later connection."""
        if self._active:
            self._report["status"] = reason
            self._active = False
            self._previous = None

    def returned(
        self,
        gap: dict,
        generation: int | None,
        *,
        blocks: Sequence[dict] = (),
        timeline: GapTimeline | None = None,
    ) -> None:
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
        self._timeline = timeline or GapTimeline(before)
        if generation is None:
            self.stop("unknown_connection")
            return
        if timeline is None and (failure := gap.get("first_failure")):
            # A historical summary has no in-memory failure timeline.
            self._timeline.failed(failure)
        for stamp, utc in _poll_times(blocks or (after,)):
            if not self._record_time(stamp, utc):
                return

    def _record_time(self, stamp: float, utc: datetime) -> bool:
        # Only a complete poll can refresh the separate freshness deadline.
        if not self._timeline.record(stamp, utc):
            self.stop("ha_time_discontinuity")
            return False
        return True

    def _continuous(self, generation: int | None, stamp: float, utc: datetime) -> bool:
        if not self._active:
            return False
        since = stamp - self._last
        if generation != self._generation:
            self.stop("connection_changed")
        elif not self._record_time(stamp, utc):
            return False
        elif since >= 2 * self._interval:
            self.stop("previous_poll_too_old")
        elif self._second is not None and stamp - self._second >= 2 * self._interval:
            # A comparison much later in the day cannot be credited to this return.
            self.stop("clock_pair_missing")
        return self._active

    def poll(self, blocks: Sequence[dict] | dict, generation: int | None) -> None:
        """Only the final block from a successful full poll can advance this."""
        if not self._active or not blocks:
            return
        if isinstance(blocks, dict):
            blocks = (blocks,)
        for stamp, utc in _poll_times(blocks):
            if not self._continuous(generation, stamp, utc):
                return
        block = blocks[-1]
        stamp = block["request_end_monotonic_ns"] / 1e9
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
        # A previous observation cannot count as a post-return reading,
        # but a proven stall on this same connection vetoes the comparison.
        if reading.progress_error:
            field = "first_check_utc" if self._previous is None else "second_check_utc"
            self._report[field] = interval.end.isoformat()
            self.stop(reading.progress_error)
            return
        if self._previous is None:
            self._previous = reading
            self._report.update(
                first_check_utc=interval.end.isoformat(),
                status="first_observation",
            )
            return
        self._report["second_check_utc"] = interval.end.isoformat()
        # A later manual comparison may replace the general clock diagnostic.
        # Keep the assessment of this particular pair with the gap it followed.
        pair = reading.describe_pair(self._previous)
        if "time_change" in pair:
            self._report["time_change"] = pair["time_change"]
        self.stop(pair["status"])
