"""Compare minute-resolution local calendars without inventing device seconds."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class MinuteBounds:
    """Monotonic limits on the start of the displayed minute, in seconds.

    A sample obtained between send and receipt puts the minute start in
    (send - 60, receipt]. Shift the accumulated bounds by the calendar
    advance and intersect them with each new observation. No history list
    or inferred seconds on the device are needed.
    """

    after: float
    by: float

    @classmethod
    def observed(cls, sent: float, received: float, *, rollover=False):
        # A P2 batch carrying both sides of a rollover has one receipt.
        # Compare its earlier minute to prior batches and its later one to
        # subsequent batches, without treating it as two separate samples.
        return cls(sent if rollover else sent - 60, received)

    def follow(self, previous: MinuteBounds, advance: timedelta) -> MinuteBounds | str:
        seconds = advance.total_seconds()
        after = previous.after + seconds
        by = previous.by + seconds
        if self.after >= by:
            return "stalled_calendar"
        if self.by <= after:
            return "inconsistent_samples"
        return MinuteBounds(max(self.after, after), min(self.by, by))


def unique_local(minute: datetime, zone: ZoneInfo) -> bool:
    """Reject the skipped spring hour and both occurrences of a repeated hour."""
    local = minute.replace(tzinfo=zone)
    return local.replace(fold=0).utcoffset() == local.replace(fold=1).utcoffset()


@dataclass(frozen=True, slots=True)
class ClockSample:
    device: datetime
    host_time: datetime
    stamp: float

    @property
    def difference(self) -> int:
        """Displayed minutes, positive when the device is ahead."""
        host = self.host_time.replace(tzinfo=None, second=0, microsecond=0)
        return (self.device - host) // timedelta(minutes=1)

    @property
    def reason(self) -> str | None:
        zone = self.host_time.tzinfo
        if not isinstance(zone, ZoneInfo) or not 2000 <= self.host_time.year <= 2127:
            return "invalid_host_time"
        if not unique_local(self.host_time, zone) or not unique_local(
            self.device, zone
        ):
            return "ambiguous_local_time"
        return None

    def follows(self, earlier: ClockSample) -> bool:
        """Require two distinct receipts and continuous host and wall time."""
        elapsed = self.stamp - earlier.stamp
        if (
            self.reason
            or earlier.reason
            or self.host_time.tzinfo != earlier.host_time.tzinfo
            or self.host_time.utcoffset() != earlier.host_time.utcoffset()
            or elapsed <= 0
            or abs(
                (
                    self.host_time.astimezone(UTC) - earlier.host_time.astimezone(UTC)
                ).total_seconds()
                - elapsed
            )
            > 1
        ):
            return False
        # The two reported device minutes each cover a half-open 60 s interval.
        advance = (self.device - earlier.device).total_seconds()
        return abs(advance - elapsed) < 60


def check_pair(first: ClockSample, second: ClockSample) -> str:
    """Give a reason even when it would be unsafe to infer the direction."""
    if reason := first.reason or second.reason:
        return reason
    if not second.follows(first):
        return "inconsistent_samples"
    # 01:59 and 03:00 in spring can be just one minute apart. The signed
    # display difference is useful, but cannot authorize a correction here.
    if any(
        sample.device.replace(tzinfo=sample.host_time.tzinfo).utcoffset()
        != sample.host_time.utcoffset()
        for sample in (first, second)
    ):
        return "offset_transition"
    a, b = first.difference, second.difference
    if b == 0:
        return "already_current"
    if abs(a) <= 1 or abs(b) <= 1:
        return "minute_boundary"
    if a * b < 0 or abs(a - b) > 1:
        return "inconsistent_samples"
    return "device_behind" if b < 0 else "device_ahead"


def dst_shift_minutes(local: datetime) -> int | None:
    """Expected signed change of the local clock at the 04:15 check."""
    zone = local.tzinfo
    if not isinstance(zone, ZoneInfo) or (local.hour, local.minute) != (4, 15):
        return None
    previous = local - timedelta(days=1)
    if (
        not unique_local(local, zone)
        or not unique_local(previous, zone)
        or local.dst() == previous.dst()
    ):
        return None
    shift = local.utcoffset() - previous.utcoffset()
    minutes, remainder = divmod(shift, timedelta(minutes=1))
    return minutes if minutes and not remainder else None


def matches_dst_shift(first: ClockSample, second: ClockSample, local: datetime) -> bool:
    """Check both offsets of an already qualified pair, never grant permission."""
    shift = dst_shift_minutes(local)
    return shift is not None and all(
        sample.host_time.tzinfo == local.tzinfo
        and sample.host_time.utcoffset() == local.utcoffset()
        and sample.difference * shift < 0
        and abs(sample.difference + shift) <= 2
        for sample in (first, second)
    )
