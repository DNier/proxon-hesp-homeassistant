"""Passive P2 boost timing. Only a confirmed start can bind a duration."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from math import isfinite

from .const import STALE_SECONDS
from .hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    Reading,
    known_preset,
)

# One regular P2 rotation takes about five seconds. Never join two ON
# observations across a missed rotation, even while general telemetry is fresh.
MAX_FLAG_INTERVAL = 6.5
TIMER_STATES = ("off", "active_unknown", "active_estimated")
# Direct replies can contradict the current mode or request. Controller
# feedback (0192) can lag, and the stored Eco selection (0196) is independent.
_MODE_SOURCES = ("operating_mode", BDE_MODE_KEY)
_REQUEST_SOURCES = ("fan_level", BDE_FAN_POINTS[0x019D])
BOOST_SOURCES = frozenset(
    (
        "intensive_ventilation",
        *_MODE_SOURCES,
        *_REQUEST_SOURCES,
        BDE_BOOST_KEY,
        BDE_DURATION_KEY,
    )
)


@dataclass(slots=True)
class _PresetComparison:
    """Keep the previous OFF/ON pair and only one sample per current phase."""

    since: float | None = None
    leading: float | None = None
    stamp: float | None = None
    latest: str = "missing"
    minutes: int | None = None
    isolated: bool = False
    before: str | None = None
    pair: tuple[str, str] | None = None

    def observe(
        self,
        code: int | None,
        now: float | None,
        minutes: int | None = None,
        *,
        isolated: bool = False,
    ) -> None:
        # A leading direct answer ends attribution until the cyclic edge.
        if self.leading is not None or self.since is None:
            return
        label = "ambiguous"
        if (
            now is not None
            and now > self.since
            and type(code) is int
            and 0 <= code <= 255
        ):
            label = (
                f"observed_{code}"
                if known_preset(code) or minutes == code
                else f"unconfirmed_{code}"
            )
        if self.stamp is not None and (now is None or now < self.stamp):
            now, label = self.stamp, "ambiguous"
        elif self.stamp == now and self.latest != label:
            label = "ambiguous"
        self.latest, self.stamp = label, now
        self.minutes = minutes if label != "ambiguous" else None
        self.isolated = isolated

    def edge(self, active: bool, now: float) -> tuple[int | None, bool]:
        """Apply the same attribution to the comparison and the run summary."""
        label = self.latest
        if self.stamp is not None:
            end = self.leading if self.leading is not None else now
            if self.stamp >= end:
                label = "ambiguous"
            elif active and now - self.stamp >= STALE_SECONDS:
                label = "missing"
        if active and self.since is not None:
            self.before = label
        elif not active and self.before is not None:
            self.pair = self.before, label
            self.before = None
        candidate = (
            self.minutes if active and label not in ("ambiguous", "missing") else None
        )
        self.since, self.leading, self.minutes = now, None, None
        self.latest, self.stamp = "missing", None
        isolated, self.isolated = self.isolated, False
        return candidate, isolated


@dataclass(slots=True)
class RunPresets:
    """Compare a completed flag interval, never attribute a cause to the stop."""

    first: int | None = None
    varied: bool = False
    uncertain: bool = False

    def observe(self, minutes: int | None) -> None:
        # Keep intervening changes even if the last reply matches again.
        if minutes is None:
            self.uncertain = True
        elif self.first is None:
            self.first = minutes
        elif self.first != minutes:
            self.varied = True

    def compare(
        self,
        before: int | None,
        confirmed: int | None,
        intervals: Iterable[tuple[float, float]],
    ) -> dict:
        """Use unrounded bounds in seconds on every available time axis."""
        if confirmed is not None and before not in (None, confirmed):
            basis, minutes = "conflict", None
        elif confirmed is not None:
            basis, minutes = "confirmed_start", confirmed
        elif before is not None:
            basis, minutes = "observed_preset", before
        else:
            basis, minutes = "unknown", None

        result = "unknown"
        if minutes is not None:
            target = 60 * minutes
            matches = set()
            for low, high in intervals:
                if high < target:
                    matches.add("shorter")
                elif low > target:
                    matches.add("longer")
                else:
                    matches.add("compatible")
            if matches:
                result = matches.pop() if len(matches) == 1 else "clock_disagreement"

        if self.uncertain:
            during = "uncertain"
        elif self.first is None:
            during = "none"
        elif minutes is None:
            during = "no_reference"
        elif self.varied or self.first != minutes:
            during = "different"
        else:
            during = "matching"
        return {"basis": basis, "minutes": minutes, "result": result, "during": during}


@dataclass(slots=True)
class _FlagRun:
    """Keep bounds on one sequence of received flags, without buffering frames."""

    preceding_off: float
    first_on: float
    preset_before: int | None
    preset_isolated: bool
    on_reports: int = 0
    longest_gap: float = 0
    confirmed_minutes: int | None = None
    can_bind_start: bool = True
    first_conflict: float | None = None
    preset_replies_during_run: int = 0
    unmapped_presets_during_run: int = 0
    presets: RunPresets = field(default_factory=RunPresets)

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
        self._last_receipt: float | None = None
        self._last: float | None = None
        self._active: bool | None = None
        self._pending_direct: bool | None = None
        self._start: float | None = None
        self._minutes: int | None = None
        self._presets = _PresetComparison()
        self._run: _FlagRun | None = None
        self._completed: tuple[_FlagRun, float, float] | None = None
        self.expires_at: float | None = None

    def _before_latest_receipt(self, now: float) -> bool:
        # A direct reply can expose a clock reversal during a journal write.
        # Only the regular flag may extend the continuity deadline.
        return self._last_receipt is not None and now < self._last_receipt

    def _fresh(self, now: float) -> bool:
        return (
            self._last is not None
            and 0 <= now - self._last <= MAX_FLAG_INTERVAL
            and not self._before_latest_receipt(now)
        )

    def last_run(self, now: float) -> dict | None:
        """Only report a whole observed OFF → ON … ON → OFF sequence."""
        if not self._fresh(now) or self._completed is None:
            return None
        run, last_on, first_off = self._completed
        return run.finish(last_on, first_off)

    def duration_comparison(self, now: float) -> dict | None:
        """Use the same run as last_run, including any late journal outcome."""
        if not self._fresh(now) or self._completed is None:
            return None
        run, last_on, first_off = self._completed
        return run.presets.compare(
            run.preset_before if run.preset_isolated else None,
            run.confirmed_minutes,
            [(last_on - run.first_on, first_off - run.preceding_off)],
        )

    def preset_comparison(self, now: float) -> dict[str, str] | None:
        """Export observations independently of any HA command or estimate."""
        if not self._fresh(now) or self._presets.pair is None:
            return None
        before, during = self._presets.pair
        result = {"before": before, "last_during": during}
        if self._presets.before is not None:
            result["next_before"] = self._presets.before
        return result

    def _forget_estimate(
        self, *, keep_duration: bool = False, conflict_at: float | None = None
    ) -> None:
        # A conflicting demand can precede the OFF flag. Keep the passive
        # observations independent of any countdown or command result.
        self._start = None
        if keep_duration:
            # A later unknown preset cancels the countdown even while HA is
            # saving the result. It cannot revoke the original start setting.
            if self._minutes is not None:
                self.expires_at = self._last + MAX_FLAG_INTERVAL
        else:
            if self._run is not None:
                # A stop request can arrive while HA is saving an earlier
                # confirmation. Only the historical start can still qualify.
                if conflict_at is None:
                    self._run.can_bind_start = False
                elif self._run.first_conflict is None:
                    self._run.first_conflict = conflict_at
            self._minutes = self.expires_at = None

    def reject(self, source: str, *, received_at: float | None = None) -> None:
        """Invalidate a damaged candidate without counting it as a valid reply."""
        if source == BDE_DURATION_KEY:
            self._presets.observe(None, received_at)
            if self._run is not None and self._pending_direct is None:
                self._run.presets.observe(None)
            self._forget_estimate(keep_duration=True)
        else:
            self.observe(source, [], None)

    def _observe_preset(
        self,
        value,
        now: float | None,
        code: int | None,
        latest_delivery: float | None,
        *,
        isolated: bool,
    ) -> None:
        mapped = type(value) is int and value > 0
        # A split reply or merged read has no exact timestamp. Its last
        # delivery can veto an older preset, never date a valid observation.
        dated = now is not None and (latest_delivery is None or now == latest_delivery)
        # A leading 019A ends the previous phase for preset attribution.
        # Until 01F8 catches up, neither phase can claim a new 0195.
        if self._pending_direct is not None:
            return
        if dated:
            minutes = value if mapped else None
            # A complete 0195 alongside another frame remains visible as a
            # readback. Only an isolated reply dates the duration comparison.
            self._presets.observe(
                code if code is not None else minutes, now, minutes, isolated=isolated
            )
        else:
            self._presets.observe(None, latest_delivery)
        if self._run is not None:
            self._run.preset_replies_during_run += 1
            self._run.unmapped_presets_during_run += int(not mapped)
            self._run.presets.observe(self._presets.minutes if isolated else None)
        if not dated or not mapped:
            self._forget_estimate(keep_duration=True)

    def _observe_flag(self, active: bool, now: float) -> None:
        if self._last is None or not 0 < now - self._last <= MAX_FLAG_INTERVAL:
            self.reset()
        if active is not self._active:
            before, isolated = self._presets.edge(active, now)
            if active and self._active is False:
                self._completed = None
                self._run = _FlagRun(self._last, now, before, isolated)
                self._start = now
        if self._run is not None:
            run = self._run
            run.longest_gap = max(run.longest_gap, now - self._last)
            if active:
                run.on_reports += 1
            else:
                if (
                    self._presets.pair is not None
                    and self._presets.pair[1] == "ambiguous"
                ):
                    run.presets.observe(None)
                self._completed = (run, self._last, now)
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
        preset_code: int | None = None,
        latest_delivery: float | None = None,
        preset_isolated: bool = True,
    ) -> None:
        if source not in BOOST_SOURCES:
            return
        # Use the transport delivery for spacing. A delayed or ambiguous
        # batch still supplies telemetry, but cannot bridge a missing rotation.
        if now is not None and (
            not isfinite(now)
            or (
                processed_at is not None
                and not 0 <= processed_at - now <= MAX_FLAG_INTERVAL
            )
        ):
            now = None
        # A queued frame can look current at dispatch despite predating an
        # intervening reply. Only flags advance the 6.5 s continuity clock.
        if now is not None and self._before_latest_receipt(now):
            self.reset()
            return
        value = next((r.value for r in readings if r.key == source), None)
        if source in ("intensive_ventilation", BDE_BOOST_KEY):
            if now is None or type(value) is not bool:
                self.reset()
                return
            # 019A can lead 01F8. A reversal before the matching flag means
            # the cyclic series missed an edge and cannot describe one run.
            if self._pending_direct is not None and value != self._pending_direct:
                self.reset()
            if source == BDE_BOOST_KEY:
                if self._active is not None and value != self._active:
                    if self._pending_direct is None:
                        self._presets.leading = now
                    self._pending_direct = value
                    self._completed = None
                if not value:
                    self._forget_estimate(conflict_at=now)
            else:
                self._pending_direct = None
                self._observe_flag(value, now)
        elif source == BDE_DURATION_KEY:
            self._observe_preset(
                value, now, preset_code, latest_delivery, isolated=preset_isolated
            )
        elif (source in _MODE_SOURCES and value != "comfort") or (
            source in _REQUEST_SOURCES and value != 4
        ):
            self._forget_estimate(conflict_at=now)
        if now is not None:
            self._last_receipt = now

    def confirm(self, sent: float, confirmed: float, minutes: int, now: float) -> None:
        """Attach only the preset verified by the same successful HA transaction."""
        if self._before_latest_receipt(now):
            self.reset()
            return
        run = self._run
        if self._completed is not None:
            # OFF may arrive while the journal is saving a confirmed start.
            # Only credit a confirmation that unambiguously predates that OFF.
            run, _, first_off = self._completed
            if confirmed >= first_off:
                return
        if (
            run is not None
            and run.can_bind_start
            and (run.first_conflict is None or confirmed < run.first_conflict)
            and self._fresh(now)
            and all(isfinite(t) for t in (sent, confirmed, now))
            # A stop and manual restart during a delayed confirmation must
            # not transfer the old preset to the new run.
            and run.preceding_off <= sent < run.first_on <= confirmed <= now
            and type(minutes) is int
            and minutes > 0
        ):
            run.can_bind_start = False
            run.confirmed_minutes = minutes
            if self._run is not None and run.first_conflict is None:
                self._minutes = minutes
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
        if not isfinite(now) or self._before_latest_receipt(now):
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
