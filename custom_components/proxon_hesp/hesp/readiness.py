"""Short opt-in observation of local socket readiness. Never reads the socket."""

import threading
import time
from dataclasses import asdict, dataclass
from select import select

from .bde_action_timing import ActionTiming
from .bde_window import MAX_GAP_MS, MIN_LEAD_MS, handoff_timing

OBSERVE_SECONDS = 15
BOOST_OBSERVE_SECONDS = 45


@dataclass(slots=True)
class _Counts:
    blocks: int = 0
    one_callback: int = 0
    ready_first: int = 0
    at_least_14ms: int = 0
    max_wait_ms: float | None = None

    def add(self, unique: bool, delay: float | None) -> None:
        self.blocks += 1
        self.one_callback += unique
        if delay is not None:
            self.ready_first += 1
            self.at_least_14ms += delay >= MIN_LEAD_MS / 1000
            self.max_wait_ms = max(self.max_wait_ms or 0, round(delay * 1000, 3))


@dataclass(slots=True)
class _DeliveryGaps:
    """Relate socket readiness to the very same gap between callbacks."""

    over_350ms: int = 0
    ready_by_350ms: int = 0
    ready_later: int = 0
    unobserved: int = 0
    longest_ms: dict[str, float | None] | None = None

    def observe(self, previous: float, stamp: float, ready: float | None) -> None:
        start, end = round(previous * 1e9), round(stamp * 1e9)
        limit = start + MAX_GAP_MS * 1_000_000
        if end <= limit:
            return
        self.over_350ms += 1
        edge = None if ready is None else round(ready * 1e9)
        if edge is None or not start < edge < end:
            edge = None
            self.unobserved += 1
        elif edge <= limit:
            self.ready_by_350ms += 1
        else:
            self.ready_later += 1
        total = (end - start) / 1e6
        if self.longest_ms is None or total > self.longest_ms["total"]:
            self.longest_ms = {
                "total": total,
                "ready_after": None if edge is None else (edge - start) / 1e6,
                "until_delivery": None if edge is None else (end - edge) / 1e6,
            }


@dataclass(slots=True)
class _LeadCounts:
    """Local timing for adjacent 02D9 pairs, independent of send eligibility."""

    requests: int = 0
    pairs: int = 0
    no_empty_sample: int = 0
    invalid_order: int = 0
    late_at_delivery: int = 0
    late_at_dispatch: int = 0
    late_at_check: int = 0
    within_budget: int = 0
    fast_candidates: int = 0
    fast_within_budget: int = 0
    slowest_us: dict[str, float] | None = None

    def observe(
        self,
        empty: float | None,
        delivery: float,
        dispatch: float,
        checked: float,
        *,
        fast: bool,
    ) -> bool:
        """Return whether this pair stayed inside the budget from empty."""
        self.pairs += 1
        self.fast_candidates += fast
        if empty is None:
            self.no_empty_sample += 1
            return False
        # Compare with failed command handoffs using identical boundaries.
        stage, elapsed = handoff_timing(empty, delivery, dispatch, checked)
        setattr(self, stage, getattr(self, stage) + 1)
        if elapsed is None:
            return False
        if stage == "within_budget":
            self.fast_within_budget += fast

        # Keep the decomposition of one actual pair, not unrelated maxima.
        if self.slowest_us is None or elapsed["total"] > self.slowest_us["total"]:
            self.slowest_us = elapsed
        return stage == "within_budget"


class ReadinessProbe:
    """Compare one select wake-up with the next transport callback.

    The executor sees only the socket and a callback generation. It can miss
    a fast delivery, or wake after the event loop has consumed its bytes.
    Neither case provides a timestamp for the next block. Only the HA thread
    matches blocks and keeps counters, independent of all command timing.
    """

    def __init__(self, duration: int = OBSERVE_SECONDS) -> None:
        self.duration = duration
        # Both comparisons start empty. A warm receiver cannot lend the
        # observation a previous baseline, pending trigger or matching run.
        self._boost = (
            {key: ActionTiming("boost") for key in ("from_delivery", "from_empty")}
            if duration == BOOST_OBSERVE_SECONDS
            else {}
        )
        self._changed = threading.Condition()
        self._generation = 0
        self._ready: float | None = None
        self._created = time.monotonic()
        self._started: float | None = None
        self._stopped = False
        self._stamp: float | None = None
        self._previous_delivery: float | None = None
        self._gaps = _DeliveryGaps()
        self._delay: float | None = None
        self._all = _Counts()
        self._bundles = _Counts()
        self.lead = _LeadCounts()

    def stop(self) -> None:
        with self._changed:
            self._stopped = True
            self._changed.notify()

    def watch(self, sock) -> bool:
        """Wait outside the HA event loop. Park after each readable edge."""
        with self._changed:
            now = time.monotonic()
            if self._stopped or not 0 <= now - self._created <= 1:
                return False
            self._started = now
            until = now + self.duration
        while True:
            with self._changed:
                if self._stopped:
                    return False
                left = until - time.monotonic()
                if left <= 0:
                    return True
                generation = self._generation
            # No lock held across select, no receive, peek or duplicate fd.
            if not select([sock], [], [], min(left, 0.1))[0]:
                continue
            at = time.monotonic()
            with self._changed:
                if generation != self._generation:
                    continue
                self._ready = at
                self._changed.wait_for(
                    lambda g=generation: self._stopped or self._generation != g,
                    timeout=max(0.0, until - at),
                )

    def delivered(self, stamp: float) -> None:
        """Release the worker even when several callbacks precede one read."""
        with self._changed:
            ready = self._ready
            self._ready = None
            self._generation += 1
            self._changed.notify()
        # A single read can drain several callbacks. Count their intervals
        # here, before record() consumes the stamp for the combined block.
        prior = self._previous_delivery
        self._previous_delivery = stamp if self.observing(stamp) else None
        if prior is not None and self._previous_delivery is not None:
            self._gaps.observe(prior, stamp, ready)
        self._stamp = stamp
        self._delay = None
        if ready is not None:
            ns = round(stamp * 1e9) - round(ready * 1e9)
            if ns > 0:
                self._delay = ns / 1e9

    def observing(self, stamp: float) -> bool:
        return (
            not self._stopped
            and self._started is not None
            and self._started <= stamp < self._started + self.duration
        )

    def past_end(self, stamp: float | None) -> bool:
        """A dated delivery after the cutoff cannot change the measured tail."""
        return (
            self._started is not None
            and stamp is not None
            and stamp >= self._started + self.duration
        )

    def record(self, received_at: float | None, *, bundle: bool) -> bool:
        """Only one unambiguous in-range callback can date an 02D9 pair."""
        stamp, self._stamp = self._stamp, None
        if stamp is None or not self.observing(stamp):
            return False
        unique = received_at == stamp
        delay = self._delay if unique else None
        self._all.add(unique, delay)
        if bundle:
            self._bundles.add(unique, delay)
        return unique

    def compare_boost(
        self,
        frame: bytes,
        dispatch: float,
        delivery: float | None,
        *,
        ready: bool,
        fast: bool,
        timely_from_empty: bool,
    ) -> None:
        """Use only the receiver's validated, isolated in-range frames."""
        for key, comparison in self._boost.items():
            if delivery is None:
                comparison.reset("sequence_reset")
            else:
                comparison.observe(
                    frame,
                    dispatch,
                    delivery,
                    ready=ready,
                    fast=fast and (key == "from_delivery" or timely_from_empty),
                )

    def report(self) -> dict | None:
        if self._stopped:
            return None
        result = {
            "all": asdict(self._all),
            "bundles": asdict(self._bundles),
            "delivery_gaps": asdict(self._gaps),
            "lead": asdict(self.lead),
        }
        if self._boost and self._started is not None:
            end = self._started + self.duration
            tail = {
                key: comparison.report(end) for key, comparison in self._boost.items()
            }
            # A pending close still carries the count for the preceding slots.
            # Only a completed run in both comparisons describes the endpoint.
            direction = tail["from_empty"]["action"]
            matched = all(
                row["status"] == "matched"
                and row["action"] == direction
                and row["consecutive_closed_slots"] >= 4
                for row in tail.values()
            )
            result["boost_sequence"] = {
                "seconds": self.duration,
                "at_end": {**tail, "four_closed_for": direction if matched else None},
                **{
                    key: comparison.peaks(end)
                    for key, comparison in self._boost.items()
                },
            }
        return result
