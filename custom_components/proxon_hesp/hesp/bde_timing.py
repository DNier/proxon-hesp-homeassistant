"""Receive-only P2 timing observations. No link to a command's own window."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil, isfinite
from uuid import uuid4

from .bde_action_timing import TIMING_SETTINGS, ActionTiming
from .bde_window import (
    CYCLE_START,
    MIN_ISOLATED_RECEIVES,
    MIN_LEAD_MS,
    SEND_BUDGET,
    DeliveryWindow,
    P2Sequence,
)
from .transport import ReadBatch

PASSIVE_TICK_SECONDS = 0.1


def _elapsed(now: float, earlier: float) -> float:
    """Use the same rounded monotonic endpoints as BdeWindow at 350 ms."""
    if not isfinite(now) or not isfinite(earlier):
        return float("nan")
    return (round(now * 1_000_000_000) - round(earlier * 1_000_000_000)) / 1e9


def _ms(seconds: float | None) -> float | None:
    if seconds is None or not isfinite(seconds) or seconds < 0:
        return None
    return round(seconds * 1000, 3)


@dataclass(slots=True)
class _WindowCounts:
    windows: int = 0
    with_gap: int = 0
    with_timer_pause: int = 0
    with_slow_processing: int = 0

    def add(self, gap: bool, pause: bool, slow: bool) -> None:
        self.windows += 1
        self.with_gap += gap
        self.with_timer_pause += pause
        self.with_slow_processing += slow


class _MinuteWindows:
    """Compare [00, 02) to eleven equally long windows in each complete minute."""

    def __init__(self) -> None:
        self.complete = self.long_gap = self.timer_pause = 0
        self._recent: deque[tuple[_WindowCounts, _WindowCounts]] = deque(maxlen=10)
        self.restart(None)

    def restart(self, wall: float | None) -> None:
        self._series = None
        self._recent.clear()
        self._last_callback: float | None = None
        self._last_pulse: float | None = None
        self._overdue: float | None = None
        self._previous_overdue: float | None = None
        self._previous_gap: float | None = None
        self._previous_frames: int | None = None
        self._awaiting_next: dict | None = None
        self._gaps: deque[tuple[float, dict]] = deque(maxlen=8)
        self._delivery_only_gaps: deque[tuple[float, dict, float]] = deque(maxlen=8)
        self._bundles: deque[tuple[float, dict]] = deque(maxlen=8)
        self._previous = wall
        self._start = 0 if wall is None else 60 * ceil(wall / 60)
        self._begin_minute()

    def _begin_minute(self) -> None:
        self._offset = 0
        self._gap = self._pause = self._slow = False
        self._current = (_WindowCounts(), _WindowCounts())

    def observe(
        self, wall: float | None, gap: float, paused: bool, *, slow: bool = False
    ) -> bool:
        """Return whether the preceding read belongs to the same series."""
        if wall is not None and not isfinite(wall):
            wall = None
        previous = self._previous
        if wall is None and previous is None:
            return False
        if (
            wall is None
            or previous is None
            or wall < previous
            or not 0 <= gap < 60
            or abs((wall - previous) - gap) > 0.050
        ):
            # Never join the rolling comparison across clock changes or outages.
            self.restart(wall)
            return False
        self._previous = wall
        while wall >= self._start + self._offset:
            if self._offset == 60:
                # All twelve windows plus the trailing three seconds observed.
                self._recent.append(self._current)
                self._start += 60
                self._begin_minute()
                continue
            start = self._start + self._offset
            if wall == start:
                break
            if gap >= 1:
                self._gap = True
                self._pause |= paused
                self._slow |= slow
            if wall < start + 2:
                break
            if self._offset == 0:
                # Preserve the three counters for the lifetime of the connection.
                self.complete += 1
                self.long_gap += self._gap
                self.timer_pause += self._pause
            group = self._current[0 if self._offset == 0 else 1]
            group.add(self._gap, self._pause, self._slow)
            self._offset += 5
            self._gap = self._pause = self._slow = False
        return True

    def timer_tick(self, now: float) -> None:
        """Only actual timer callbacks establish the full 100 ms interval."""
        self._check_pulse(now)
        self._last_pulse = now

    def _check_pulse(self, now: float) -> None:
        if self._last_pulse is not None:
            elapsed = _elapsed(now, self._last_pulse)
            if elapsed >= PASSIVE_TICK_SECONDS:
                self._overdue = max(self._overdue or 0, elapsed - PASSIVE_TICK_SECONDS)

    def observe_read(
        self,
        now: float,
        delivery: float | None,
        batch: ReadBatch | None,
        gap: float | None,
        timer: float | None,
        processing: float | None,
        frames: int | None,
        *,
        hidden_gap_queue: float | None,
    ) -> int | None:
        """Correlate a pause with its own measurements and count its callbacks."""
        first = last = delivery
        callbacks = 1 if delivery is not None else None
        if batch is not None:
            first, last, callbacks = batch.first, batch.last, batch.callbacks
            if type(callbacks) is not int or callbacks < 2:
                first = last = callbacks = None
        if first is None or last is None or not 0 <= first <= last <= now:
            first = last = callbacks = None
        if self._previous is None:
            return callbacks
        prior = self._last_callback
        self._last_callback = last
        # A read may run before an overdue callback. Sample its delay so far,
        # but never restart the timer at a read boundary.
        self._check_pulse(now)
        overdue, self._overdue = self._overdue, None
        if self._awaiting_next is not None:
            self._awaiting_next.update(next_gap_ms=_ms(gap), next_frames=frames)
            self._awaiting_next = None
        old_gap, self._previous_gap = self._previous_gap, gap
        old_frames, self._previous_frames = self._previous_frames, frames
        old_overdue, self._previous_overdue = self._previous_overdue, overdue
        long_gap = gap is not None and gap > 0.350
        bundle = frames is not None and frames > 1
        if not long_gap and not bundle and hidden_gap_queue is None:
            return callbacks
        event = {
            "gap_ms": _ms(gap),
            "frames": frames,
            "callbacks": callbacks,
            "callback_gap_ms": (
                _ms(_elapsed(first, prior))
                if first is not None and prior is not None
                else None
            ),
            "span_ms": _ms(_elapsed(last, first)) if first is not None else None,
            "queue_ms": _ms(_elapsed(now, first)) if first is not None else None,
            "timer_ms": _ms(timer),
            "timer_overdue_ms": _ms(overdue),
            "previous_timer_overdue_ms": _ms(old_overdue),
            "previous_gap_ms": _ms(old_gap),
            "previous_frames": old_frames,
            "next_gap_ms": None,
            "next_frames": None,
            "previous_processing_ms": _ms(processing),
        }
        if long_gap:
            self._gaps.append((now, event))
        elif bundle:
            self._bundles.append((now, event))
        # A single callback can contain several whole frames. Keep one
        # neighbour update for both lists, but return independent snapshots.
        if hidden_gap_queue is not None:
            self._delivery_only_gaps.append((now, event, hidden_gap_queue))
        self._awaiting_next = event
        return callbacks

    def recent(self, now: float) -> dict | None:
        if self._previous is None:
            return None
        if self._series is None:
            # Ephemeral correlation only. No HA, device or network identifiers.
            self._series = uuid4().hex

        def totals(index):
            return {
                name: sum(getattr(pair[index], name) for pair in self._recent)
                for name in (
                    "windows",
                    "with_gap",
                    "with_timer_pause",
                    "with_slow_processing",
                )
            }

        def events(samples):
            return [
                {"age_s": round(now - at, 3), **row}
                for at, row in samples
                if 0 <= now - at < 600
            ]

        return {
            "series": self._series,
            "complete_minutes": len(self._recent),
            "minute_start": totals(0),
            "other_windows": totals(1),
            "gaps": events(self._gaps),
            "delivery_only_gaps": events(
                (at, {**row, "previous_queue_ms": _ms(delay)})
                for at, row, delay in self._delivery_only_gaps
            ),
            "bundles": events(self._bundles),
        }


class BdeTiming:
    """Bounded counters for one receiver. Never store captures or grant a slot."""

    def __init__(self) -> None:
        self.receives = self.non_single = self.gaps = self.rejections = 0
        self.longest = self.candidates = self.triggers = 0
        self.candidates_with_fast_processing = 0
        self.longest_candidate_run = self.longest_fast_candidate_run = 0
        self.bundles = self.bundled_frames = self.largest_bundle = 0
        self.bundles_one_callback = self.bundles_multiple_callbacks = 0
        self.short_bundles_monitored = 0
        self.max_short_bundle_tick: float | None = None
        self.bundled_triggers = self.bundles_after_gap = 0
        self.bundled_triggers_after_gap = 0
        self.measured_before_bundle = self.slow_before_bundle = 0
        self.max_processing_before_bundle: float | None = None
        self.processing_samples = self.slow_processing = 0
        self.max_processing = self.max_gap = 0.0
        self.max_processing_before_gap: float | None = None
        self.monitored_gaps = self.gaps_with_timer_pause = 0
        self.max_timer_interval_in_gap: float | None = None
        self.delivery_samples = self.ambiguous_deliveries = 0
        self.delivery_only_gaps = 0
        self.late_candidates = 0
        self.late_during_check = 0
        self.max_dispatch_delay = 0.0
        self._minutes = _MinuteWindows()
        self.interrupt()

    def interrupt(self) -> None:
        """Break continuity across periods used for other purposes."""
        self._window = DeliveryWindow()
        self._comparisons = {key: ActionTiming(key) for key in TIMING_SETTINGS}
        self._delivery: float | None = None
        self._finished_in_time: bool | None = None
        self._run = 0
        self._candidate_run = self._fast_candidate_run = 0
        self._received: float | None = None
        self._processing: float | None = None
        self._delivery_delay = 0.0
        self._last_tick: float | None = None
        self._longest_tick_interval = 0.0
        self._minutes.restart(None)

    def timer_tick(self, now: float) -> None:
        """Measure real timer progress and its part inside this read interval."""
        self._minutes.timer_tick(now)
        self._measure_interval(now)

    def _measure_interval(self, now: float) -> None:
        if self._last_tick is not None:
            self._longest_tick_interval = max(
                self._longest_tick_interval, _elapsed(now, self._last_tick)
            )
            self._last_tick = now

    def processed(self, seconds: float, *, finished_at: float | None = None) -> None:
        """Elapsed local time from a completed read to requesting the next."""
        if self._received is None:
            return
        self._processing = seconds
        if finished_at is not None:
            self._finished_in_time = (
                self._delivery is not None
                and self._received <= finished_at < self._delivery + MIN_LEAD_MS / 1000
            )
        self.processing_samples += 1
        self.max_processing = max(self.max_processing, seconds)
        if seconds > 0.350:
            self.slow_processing += 1

    def feed(
        self,
        data: bytes,
        now: float,
        *,
        clock: Callable[[], float] | None = None,
        timer_active: bool = False,
        wall_time: float | None = None,
        delivered_at: float | None = None,
        ambiguous: bool = False,
        batch: ReadBatch | None = None,
    ) -> bool:
        """Report whether this frame can contribute to a passive comparison."""
        self.receives += 1
        ambiguous |= batch is not None
        # Captures can supply the historical read time only. On the live path,
        # a read spanning multiple callbacks never has a single receipt time.
        delay = 0.0
        if delivered_at is not None and not ambiguous:
            delay = _elapsed(now, delivered_at)
            if not 0 <= delay:
                ambiguous = True
            else:
                self.delivery_samples += 1
                self.max_dispatch_delay = max(self.max_dispatch_delay, delay)
        if ambiguous:
            self.ambiguous_deliveries += 1
        # A necessary condition only. Even corrupt frames of the right size
        # count towards this upper bound. Timing, checksum and identity are
        # independently checked by the unmodified command gate below.
        if len(data) >= 10 and 2 * len(data) == 20 + data[7]:
            self._run += 1
            self.longest = max(self.longest, self._run)
        else:
            self.non_single += 1
            self._run = 0

        gap = 0.0 if self._received is None else _elapsed(now, self._received)
        # A previous dispatch delay can hide a gap on the transport clock.
        # Keep reader gaps and their timer correlations on the reader clock.
        delivery_only_gap = (
            0 <= gap <= 0.350
            and not ambiguous
            and delivered_at is not None
            and self._delivery is not None
            and _elapsed(delivered_at, self._delivery) > 0.350
        )
        if delivery_only_gap:
            self.delivery_only_gaps += 1
        self.max_gap = max(self.max_gap, gap)
        # A timer tick can precede this read or still be waiting behind it.
        # Include the final partial interval even for short bundles. There is
        # no additional timer and no inference about individual packet times.
        timer = None
        if self._last_tick is not None:
            if self._last_tick == self._received:
                timer = gap
            else:
                self._measure_interval(now)
                timer = self._longest_tick_interval
        if gap > 0.350:
            self.gaps += 1
            if timer is not None:
                self.monitored_gaps += 1
                self.gaps_with_timer_pause += timer > 0.350
                self.max_timer_interval_in_gap = max(
                    self.max_timer_interval_in_gap or 0, timer
                )
            if self._processing is not None:
                self.max_processing_before_gap = max(
                    self.max_processing_before_gap or 0, self._processing
                )
        # Wall time only labels the diagnostic windows. All transmission
        # guards and elapsed durations continue to use monotonic time.
        continuous = self._minutes.observe(
            wall_time if timer_active else None,
            gap,
            timer is not None and timer > 0.350,
            slow=self._processing is not None and self._processing > 0.350,
        )
        self._last_tick = now if timer_active else None
        self._longest_tick_interval = 0.0
        previous = self._processing
        previous_dispatch = self._received
        finished, self._finished_in_time = self._finished_in_time, None
        self._delivery = None if ambiguous else delivered_at
        previous_delay, self._delivery_delay = self._delivery_delay, delay
        self._received, self._processing = now, None
        rejected = False
        try:
            if ambiguous:
                raise ValueError("No unique transport delivery")
            frames = self._window.feed(
                data, now, now if delivered_at is None else delivered_at
            )
        except ValueError:
            rejected = True
            self.rejections += 1
            self._window = DeliveryWindow()
            self._candidate_run = self._fast_candidate_run = 0
            # A long gap can discard the read before the window parses it.
            # Report its shape only. Never replay it into the new window.
            frames = P2Sequence.complete_frames(data)
        isolated = len(frames) == 1 and frames[0] == data
        complete = isolated or (len(frames) > 1 and b"".join(frames) == data)
        callbacks = self._minutes.observe_read(
            now,
            None if ambiguous else delivered_at,
            batch,
            gap if continuous else None,
            timer if continuous else None,
            previous if continuous else None,
            len(frames) if complete else None,
            hidden_gap_queue=previous_delay
            if continuous and delivery_only_gap
            else None,
        )
        if complete and not isolated:
            self._bundle(frames, gap, previous)
            self.bundles_one_callback += callbacks == 1
            self.bundles_multiple_callbacks += callbacks is not None and callbacks > 1
            if continuous and timer is not None and gap <= 0.350:
                self.short_bundles_monitored += 1
                self.max_short_bundle_tick = max(self.max_short_bundle_tick or 0, timer)
        # A prompt reader dispatch can still exhaust the budget in the shared
        # sequence check. Sample only real candidates, never timestamp a replay
        # with today's clock. An actual operation must still check its own I/O.
        timely_check = True
        if self._window.ready and clock is not None and delivered_at is not None:
            timely_check = now <= clock() < delivered_at + SEND_BUDGET
        # Count adjacent qualifying rotations, not just a cumulative number
        # of trigger instants scattered across the lifetime of the receiver.
        fast = (
            previous is not None
            and 0 <= previous < MIN_LEAD_MS / 1000
            and round((previous + previous_delay) * 1e9) < MIN_LEAD_MS * 1_000_000
            and delay < SEND_BUDGET
            and timely_check
            # Duration-only offline comparisons are still possible. A live
            # observation also needs the actual completion before the cutoff.
            and (finished is True or (finished is None and not timer_active))
        )
        reset = None
        if delivered_at is None or ambiguous:
            reset = "no_delivery"
        elif previous_dispatch is not None and delivered_at < previous_dispatch:
            # A packet already queued at the last dispatch is ineligible.
            reset = "sequence_reset"
        elif rejected or not isolated:
            reset = "sequence_reset" if rejected else "non_single"
        for comparison in self._comparisons.values():
            if timer_active and not continuous:
                # The first receive may itself be a closing frame. Discard
                # the previous trigger before observing the new series.
                comparison.restart_series()
            if reset is not None:
                comparison.reset(reset)
            else:
                comparison.observe(
                    data,
                    now,
                    delivered_at,
                    ready=self._window.ready,
                    fast=fast and finished is True,
                )
        if not isolated:
            self._candidate_run = self._fast_candidate_run = 0
            return False
        if not data.startswith(CYCLE_START):
            return reset is None
        self.triggers += 1
        if not self._window.ready:
            self._candidate_run = self._fast_candidate_run = 0
            return reset is None
        self.candidates += 1
        self._candidate_run += 1
        self.longest_candidate_run = max(
            self.longest_candidate_run, self._candidate_run
        )
        if delay >= SEND_BUDGET:
            self.late_candidates += 1
        elif not timely_check:
            self.late_during_check += 1
        if fast:
            self.candidates_with_fast_processing += 1
            self._fast_candidate_run += 1
            self.longest_fast_candidate_run = max(
                self.longest_fast_candidate_run, self._fast_candidate_run
            )
        else:
            self._fast_candidate_run = 0
        return reset is None

    def _bundle(self, frames: list[bytes], gap: float, previous: float | None) -> None:
        triggers = sum(frame.startswith(CYCLE_START) for frame in frames)
        self.bundles += 1
        self.bundled_frames += len(frames)
        self.largest_bundle = max(self.largest_bundle, len(frames))
        self.bundled_triggers += triggers
        if gap > 0.350:
            self.bundles_after_gap += 1
            self.bundled_triggers_after_gap += triggers
        if previous is not None:
            self.measured_before_bundle += 1
            self.max_processing_before_bundle = max(
                self.max_processing_before_bundle or 0, previous
            )
            # Minimum observed lead-in required by BdeWindow. A duration
            # above this is a clue only, not proof of the cause of bundling.
            if previous >= MIN_LEAD_MS / 1000:
                self.slow_before_bundle += 1

    def recent(self, now: float) -> dict | None:
        """Only report a series while the receiver still has fresh evidence."""
        if self._received is None or not 0 <= _elapsed(now, self._received) < 60:
            return None
        report = self._minutes.recent(now)
        if report is not None:
            for key, comparison in self._comparisons.items():
                report[key] = comparison.report(now)
            report["peak_closed_slots"] = {
                key: comparison.peaks(now)
                for key, comparison in self._comparisons.items()
            }
        return report

    def diagnostics(self) -> dict:
        return {
            "receives": self.receives,
            "delivery_samples": self.delivery_samples,
            "ambiguous_deliveries": self.ambiguous_deliveries,
            "max_dispatch_delay_ms": (
                round(self.max_dispatch_delay * 1000, 3)
                if self.delivery_samples
                else None
            ),
            "candidates_late_on_dispatch": self.late_candidates,
            "candidates_late_during_check": self.late_during_check,
            "non_single_length": self.non_single,
            "longest_possible_isolated_run": self.longest,
            "required_isolated_run": MIN_ISOLATED_RECEIVES,
            "gaps_over_350ms": self.gaps,
            "delivery_only_gaps_over_350ms": self.delivery_only_gaps,
            "gaps_with_timer_monitor": self.monitored_gaps,
            "gaps_with_timer_pause_over_350ms": self.gaps_with_timer_pause,
            "minute_start_windows": self._minutes.complete,
            "minute_start_windows_with_1s_gap": self._minutes.long_gap,
            "minute_start_windows_with_both_pauses": self._minutes.timer_pause,
            "max_timer_interval_in_gap_ms": (
                round(self.max_timer_interval_in_gap * 1000, 3)
                if self.max_timer_interval_in_gap is not None
                else None
            ),
            "max_gap_ms": round(self.max_gap * 1000, 3),
            "window_resets": self.rejections,
            "isolated_triggers": self.triggers,
            "complete_bundles": self.bundles,
            "bundles_one_callback": self.bundles_one_callback,
            "bundles_multiple_callbacks": self.bundles_multiple_callbacks,
            "bundles_unknown_callbacks": (
                self.bundles
                - self.bundles_one_callback
                - self.bundles_multiple_callbacks
            ),
            "short_bundles_with_timer_monitor": self.short_bundles_monitored,
            "max_timer_interval_in_short_bundle_ms": _ms(self.max_short_bundle_tick),
            "frames_in_complete_bundles": self.bundled_frames,
            "largest_bundle_frames": self.largest_bundle,
            "bundled_triggers": self.bundled_triggers,
            "bundles_after_gap": self.bundles_after_gap,
            "bundled_triggers_after_gap": self.bundled_triggers_after_gap,
            "processing_samples_before_bundle": self.measured_before_bundle,
            "processing_at_least_14ms_before_bundle": self.slow_before_bundle,
            "max_processing_before_bundle_ms": (
                round(self.max_processing_before_bundle * 1000, 3)
                if self.max_processing_before_bundle is not None
                else None
            ),
            "timing_candidates": self.candidates,
            "longest_candidate_run": self.longest_candidate_run,
            "longest_fast_candidate_run": self.longest_fast_candidate_run,
            "candidates_with_fast_processing": self.candidates_with_fast_processing,
            "processing_samples": self.processing_samples,
            "processing_over_350ms": self.slow_processing,
            "max_processing_ms": (
                round(self.max_processing * 1000, 3)
                if self.processing_samples
                else None
            ),
            "max_processing_before_gap_ms": (
                round(self.max_processing_before_gap * 1000, 3)
                if self.max_processing_before_gap is not None
                else None
            ),
        }
