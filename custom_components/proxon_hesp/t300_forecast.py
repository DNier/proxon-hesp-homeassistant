"""Estimate a normal T300 compressor stop from completed, cached observations."""

from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

MAX_GAP = timedelta(seconds=90)
_MINUTE = timedelta(minutes=1)
_KEPT_CYCLES = 7
# Rounded median from nine 0038 heating windows. See docs/T300_FORECAST.md.
_INITIAL_PACE = 50.0  # minutes per kelvin of weighted temperature deficit


def _number(value: object, low: float, high: float) -> bool:
    return type(value) in (float, int) and low <= value <= high


@dataclass(frozen=True, slots=True)
class _Sample:
    time: datetime
    bottom: float
    middle: float
    target: float

    @property
    def deficit(self) -> float:
        # The middle often passes the target well before R2 stops. The offset
        # estimates the weighted temperature at that edge, not a control setting.
        return round(self.target + 0.15 - (2 * self.bottom + self.middle) / 3, 6)


class HeatingForecast:
    """One tank. Learn only from uninterrupted tails ending at an observed R2 off."""

    def __init__(self) -> None:
        self._rates: deque[float] = deque(maxlen=_KEPT_CYCLES)
        self._samples: deque[_Sample] = deque(maxlen=185)
        self._last: _Sample | None = None
        self._bottom_peaks: deque[tuple[datetime, float]] = deque()
        self._middle_peaks: deque[tuple[datetime, float]] = deque()
        self._eligible_since: datetime | None = None

    @property
    def rates(self) -> list[float]:
        """Only these bounded aggregates may cross a restart."""
        return list(self._rates)

    def restore(self, rates: object) -> None:
        if (
            isinstance(rates, list)
            and len(rates) <= _KEPT_CYCLES
            and all(_number(rate, 25, 90) for rate in rates)
        ):
            self._rates = deque(rates, maxlen=_KEPT_CYCLES)

    def reset(self) -> None:
        """A missing poll is never a stop event."""
        self._samples.clear()
        self._last = None
        self._bottom_peaks.clear()
        self._middle_peaks.clear()
        self._eligible_since = None

    def observe(self, now: datetime, data: dict) -> datetime | None:
        """Consume one complete poll. Return an approximate UTC time, if supported."""
        bottom, middle, target = (
            data.get(key)
            for key in ("tank_bottom", "tank_middle", "target_temperature")
        )
        running = data.get("compressor_relay")
        if (
            data.get("software") != "0038"
            or data.get("operation_enabled") is not True
            or data.get("boost_configured") is not False
            or data.get("heat_rod_relay") is not False
            or data.get("defrost_relay") is not False
            or type(running) is not bool
            or not _number(target, 48, 50)
            or not _number(bottom, 0, 80)
            or not _number(middle, 0, 80)
        ):
            self.reset()
            return None

        sample = _Sample(now, bottom, middle, target)
        prev = self._last
        if prev is not None and (
            prev.target != target
            or not timedelta(0) < now - prev.time < MAX_GAP
            or abs(bottom - prev.bottom) > 0.5
            or abs(middle - prev.middle) > 0.5
        ):
            self.reset()
        if not running:
            self._learn(sample)
            self.reset()
            return None

        # Keep continuity and five-minute peaks at full resolution. A newer
        # equal or higher reading always outlives the older one. At 0.1 K
        # resolution each probe can retain at most one entry per temperature.
        self._last = sample
        for peaks, value in (
            (self._bottom_peaks, bottom),
            (self._middle_peaks, middle),
        ):
            while peaks and now - peaks[0][0] > 5 * _MINUTE:
                peaks.popleft()
            while peaks and peaks[-1][1] <= value:
                peaks.pop()
            peaks.append((now, value))
        # Only the trend is thinned so a burst cannot crowd out a full hour.
        if not self._samples or now - self._samples[-1].time >= timedelta(seconds=20):
            self._samples.append(sample)
        # A single favourable reading at the edge of a plateau should not
        # flash an end time. Withdraw immediately if any condition fails.
        estimate = self._predict(sample)
        if estimate is None:
            self._eligible_since = None
            return None
        if self._eligible_since is None:
            self._eligible_since = now
        return estimate if now - self._eligible_since >= 2 * _MINUTE else None

    def _learn(self, stop: _Sample) -> None:
        prev = self._last
        if prev is None:
            return
        if (
            round(abs(stop.bottom - stop.target), 6) > 0.3
            or round(abs(prev.bottom - stop.target), 6) > 0.3
            or not stop.target - 0.3 <= stop.middle <= stop.target + 1
        ):
            return
        # One vote per stop, even if the polling cadence differs across cycles.
        # Avoid dividing by a very small deficit near the relay transition.
        points = [
            ((stop.time - s.time) / _MINUTE, s.deficit)
            for s in self._samples
            if 30 * _MINUTE <= stop.time - s.time <= 60 * _MINUTE
            and s.deficit >= 0.4
            and abs(s.middle - s.bottom) <= 2
        ]
        if (
            points
            and points[0][0] - points[-1][0] >= 10
            and round(median(gap for _, gap in points) - prev.deficit, 6) >= 0.2
        ):
            rate = median(minutes / gap for minutes, gap in points)
            if 25 <= rate <= 90:
                self._rates.append(round(rate, 2))

    def _predict(self, current: _Sample) -> datetime | None:
        now = current.time
        if (
            now - self._samples[0].time < 20 * _MINUTE
            or current.bottom >= current.target
            or abs(current.middle - current.bottom) > 2
            or current.middle > current.target + 1
        ):
            return None

        recent = [s for s in self._samples if now - s.time <= 5 * _MINUTE]
        older = [
            s for s in self._samples if 15 * _MINUTE <= now - s.time <= 20 * _MINUTE
        ]
        gap = median(s.deficit for s in recent)
        if (
            round(median(s.deficit for s in older) - gap, 6) < 0.1
            or round(self._bottom_peaks[0][1] - current.bottom, 6) > 0.2
            or round(self._middle_peaks[0][1] - current.middle, 6) > 0.2
        ):
            return None

        # Use the reference pace until three independent stops are available.
        pace = median(self._rates) if len(self._rates) >= 3 else _INITIAL_PACE
        # Smooth end times, not remaining durations: the clock continues to
        # advance between temperature changes at 0.1 K resolution.
        remaining = median(
            (s.time - now) / _MINUTE + s.deficit * pace
            for s in self._samples
            if now - s.time <= 10 * _MINUTE
        )
        estimate = now + remaining * _MINUTE
        if not 5 * _MINUTE <= estimate - now <= 45 * _MINUTE:
            return None
        return datetime.fromtimestamp(round(estimate.timestamp() / 300) * 300, UTC)
