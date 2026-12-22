"""Screen for persistent differences between T3 and a local outdoor sensor."""

from datetime import datetime
from statistics import fmean, median

_WINDOW_HOURS = 72
_MIN_HOURS = 36
_MIN_PER_PERIOD = 6
_MIN_MINUTES = 30
_NIGHT_LIMIT_K = 4
_SUN_LIMIT_K = 6


class OutdoorCheck:
    """Give each minute at most one vote and each covered hour equal weight."""

    def __init__(self) -> None:
        self._completed: list[tuple[int, float]] = []
        self._hour: int | None = None
        self._last_sample: int | None = None
        self._samples: list[float] = []
        self.reason = "collecting"
        self.statistics: dict = {"valid_hours": 0}

    def observe(self, local: datetime, difference: float | None) -> None:
        """Advance even during gaps. Never extend the last sample into a gap."""
        # Key the start of the local hour by absolute minute. Repeated clock
        # hours at the end of DST then remain separate, even in offset zones.
        minute = int(local.timestamp() // 60)
        hour = minute - local.minute
        if hour != self._hour:
            if self._hour is not None and hour < self._hour:
                self._completed.clear()
            elif self._hour is not None and len(self._samples) >= _MIN_MINUTES:
                self._completed.append((self._hour, fmean(self._samples)))
            self._hour = hour
            self._last_sample = None
            self._samples.clear()
            self._completed = [
                (start, delta)
                for start, delta in self._completed
                if hour - _WINDOW_HOURS * 60 <= start < hour
            ]
            self._evaluate(local)
        if difference is not None and (
            self._last_sample is None or minute > self._last_sample
        ):
            self._last_sample = minute
            self._samples.append(difference)

    def _evaluate(self, local: datetime) -> None:
        nights = []
        days = []
        for start, delta in self._completed:
            hour = datetime.fromtimestamp(start * 60, local.tzinfo).hour
            if hour < 6:
                nights.append(delta)
            elif 11 <= hour < 17:
                days.append(delta)
        self.statistics = {"valid_hours": len(self._completed)}
        if self._completed:
            self.statistics["difference_k"] = round(
                median(delta for _, delta in self._completed), 2
            )
        if nights:
            night = median(nights)
            self.statistics["nighttime_difference_k"] = round(night, 2)
        if days:
            day = median(days)
            self.statistics["daytime_difference_k"] = round(day, 2)
        if (
            len(self._completed) < _MIN_HOURS
            or min(len(nights), len(days)) < _MIN_PER_PERIOD
        ):
            self.reason = "collecting"
        elif abs(night) >= _NIGHT_LIMIT_K:
            self.reason = "deviation"
        elif day - night >= _SUN_LIMIT_K:
            self.reason = "possible_sun"
        else:
            self.reason = "normal"

    def snapshot(self) -> list:
        """Persist only covered, completed hours, never instantaneous readings."""
        return [[start, delta] for start, delta in self._completed]

    def restore(self, rows: object, local: datetime) -> None:
        """Ignore damaged, duplicate or future summaries from local storage."""
        if not isinstance(rows, list) or len(rows) > _WINDOW_HOURS:
            return
        hour = int(local.timestamp() // 60) - local.minute
        completed: list[tuple[int, float]] = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 2:
                return
            start, delta = row
            if (
                type(start) is not int
                or type(delta) not in (int, float)
                or not -300 <= delta <= 300
                or start >= hour
                or (completed and start < completed[-1][0] + 60)
            ):
                return
            if start >= hour - _WINDOW_HOURS * 60:
                completed.append((start, delta))
        self._completed = completed
        self.observe(local, None)
