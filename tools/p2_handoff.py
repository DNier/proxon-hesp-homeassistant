"""Offline trial of one split-loop boost transaction. No transport or output.

The receiver runs the real timing and feedback checks. HA acknowledges every
delivery after decoding and notifying listeners. A potential request is reduced
to a step name here. No request bytes are returned, stored or sent.
"""

import asyncio
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from custom_components.proxon_hesp.hesp.bde_transaction import TIMEOUT, BdeTransaction
from custom_components.proxon_hesp.hesp.bde_window import (
    MAX_LEAD_MS,
    MIN_LEAD_MS,
    SEND_BUDGET,
    is_lead_request,
)


@dataclass(frozen=True, slots=True, eq=False)
class Delivery:
    """Identity is unique even across identical replays and new connections."""

    arrived: float
    evaluated: float
    step: str | None
    empty_at: float | None = None


@dataclass(frozen=True, slots=True)
class TrialOutcome:
    """Immutable journal decision for a disposable offline test only."""

    steps: tuple[str, ...]
    reason: str
    status: str
    missing: str | None


class BoostTrial:
    """One instance per operation on a single simulated connection.

    Only the receiver calls receive and finish. processed runs on the HA
    side, and either participant can invalidate the trial. No waiting for
    the other loop or callbacks into HA under the lock.
    """

    def __init__(
        self,
        desired: bool,
        started: float,
        *,
        clock=time.monotonic,
        armed_at: float | None = None,
    ):
        self._clock = clock
        self._action = BdeTransaction("boost", desired, started)
        self._lock = threading.Lock()
        self._pending: deque[Delivery] = deque()
        self._candidate: Delivery | None = None
        self._lead: Delivery | None = None
        self._empty_at: float | None = None
        self._received = False
        self._previous_fast = False
        # A slow reservation consumes the original budget. It must not
        # supply any of the traffic required to qualify the first step.
        self._completed = self._last_step = started if armed_at is None else armed_at
        self._steps: list[str] = []
        self._terminal: TrialOutcome | None = None

    def _stop(self, reason: str) -> TrialOutcome:
        if self._terminal is not None:
            return self._terminal
        # feed() prepares SET before HA and the receiver approve it. Only
        # finish() commits a simulated attempt, under this same lock.
        missing = None
        if reason == "matched":
            status = "confirmed"
        elif "set" in self._steps:
            status = "unconfirmed"
            missing = self._action.missing_confirmation or "unknown"
        else:
            status = "aborted"
        self._terminal = TrialOutcome(tuple(self._steps), reason, status, missing)
        self._pending.clear()
        self._candidate = None
        self._lead = self._empty_at = None
        return self._terminal

    def cancel(self) -> TrialOutcome:
        """Stop an open trial or return the already sealed result."""
        with self._lock:
            return self._stop("cancelled")

    def sample(self, request: Delivery, *, quiet: Callable[[], bool]) -> bool:
        """Check reader and socket on the I/O loop. Never wait under the lock."""
        with self._lock:
            if self._lead is not request or self._terminal:
                return False
            now = self._clock()
            if not (
                request.arrived + MIN_LEAD_MS / 1000
                <= now
                <= request.arrived + MAX_LEAD_MS / 1000
            ):
                return False
        # A concurrent close, replacement or new receipt invalidates the probe.
        # Charge the entire cost of proving an empty input to the send budget.
        if quiet() is not True:
            return False
        with self._lock:
            if self._lead is not request or self._terminal:
                return False
            self._empty_at = now
            return True

    def expires_in(self) -> float | None:
        """Recheck this operation's current deadline on a receiver timer wake."""
        with self._lock:
            if self._terminal:
                return None
            now = round(self._clock() * 1e9)
            deadline = round(self._action.deadline * 1e9)
            if now >= deadline:
                self._stop("expired")
                return None
            if self._received and not self._action.confirmed:
                deadline = min(deadline, self._action.silence_deadline_ns)
                if now >= deadline:
                    self._stop("silence")
                    return None
            return (deadline - now) / 1e9

    def receive(self, data: bytes, arrived: float | None) -> Delivery | None:
        """Keep both original time axes independent of HA scheduling."""
        with self._lock:
            if self._terminal:
                return None
            if self._action.confirmed:
                # The receiver can see a counter-report while HA is still
                # processing the last echo. Do not lose that intervention.
                if self._pending:
                    self._stop("ambiguous_receive")
                return None
            now = self._clock()
            if self._candidate or arrived is None or arrived <= self._last_step:
                self._stop("ambiguous_receive")
                return None
            if len(self._pending) >= 98:  # Bound the trial to one rotation of lag.
                self._stop("backlog")
                return None
            empty_at = self._empty_at
            self._lead = self._empty_at = None
            try:
                frame = self._action.feed(data, now, delivered_at=arrived)
            except ValueError:
                self._stop("transaction")
                return None
            self._received = True
            step = None
            if frame is not None:
                if (
                    self._pending
                    or not self._previous_fast
                    or self._completed > arrived
                ):
                    self._stop("previous_delivery")
                    return None
                if empty_at is None or not empty_at <= arrived:
                    self._stop("no_empty_sample")
                    return None
                step = ("preset", "baseline", "set", "readback")[len(self._steps)]
                if (frame[0] == 0x31) != (step == "set"):
                    self._stop("unexpected_step")
                    return None
            delivery = Delivery(arrived, now, step, empty_at if step else None)
            self._pending.append(delivery)
            if step:
                self._candidate = delivery
            elif is_lead_request(data):
                self._lead = delivery
            return delivery

    def processed(self, delivery: Delivery, *, current: bool) -> None:
        """HA checked this operation's binding, rights and state after delivery."""
        with self._lock:
            if self._terminal:
                return
            if (
                current is not True
                or not self._pending
                or self._pending[0] is not delivery
            ):
                self._stop("stale_confirmation")
                return
            now = self._clock()
            if (
                not max(delivery.evaluated, self._completed)
                <= now
                < self._action.deadline
            ):
                self._stop("processing_time")
                return
            self._pending.popleft()
            self._previous_fast = now < delivery.arrived + MIN_LEAD_MS / 1000
            self._completed = now
            if delivery.step and not now < delivery.empty_at + SEND_BUDGET:
                self._stop("ha_late")
            elif self._action.confirmed and not self._pending:
                # The last HA delivery has been accepted. A subsequent
                # cancellation cannot undo the historical confirmation.
                self._stop("matched")

    def finish(self, delivery: Delivery, *, quiet: bool) -> None:
        """Model the final I/O-owner decision once. There is no send path."""
        with self._lock:
            if self._terminal:
                return
            if (
                quiet is not True
                or self._pending
                or self._candidate is None
                or self._candidate is not delivery
            ):
                self._stop("stale_window")
                return
            now = self._action.dispatch_time(
                delivery.empty_at, self._completed, self._clock
            )
            if now is None:
                self._stop("receiver_late")
                return
            self._steps.append(delivery.step)
            self._last_step = now
            self._candidate = None

    def result(self) -> tuple[tuple[str, ...], str]:
        """Count simulated steps, never a device outcome."""
        with self._lock:
            if self._terminal:
                return self._terminal.steps, self._terminal.reason
            return tuple(self._steps), "incomplete"


@dataclass(frozen=True, slots=True, eq=False)
class TrialOwner:
    """Capture this reference in callbacks, never look up the latest trial."""

    operation_id: str
    trial: BoostTrial


class TrialWaiter(asyncio.Future[bool]):
    """HA-side wait in the simulator, bound once to a single reservation.

    Task.cancel() cancels the waiter synchronously. A done callback would
    run a loop turn later, possibly after the receiver's final decision.
    """

    _owner: TrialOwner | None = None

    def bind(self, owner: TrialOwner) -> None:
        if self.done() or self._owner is not None:
            owner.trial.cancel()
            raise ValueError("Invalid trial binding")
        self._owner = owner

    def cancel(self, msg=None) -> bool:
        if self._owner is not None:
            self._owner.trial.cancel()
        return super().cancel(msg)

    def set_result(self, result: bool) -> None:
        if self._owner is not None:
            self._owner.trial.cancel()
        super().set_result(result)


@dataclass(frozen=True, slots=True, eq=False)
class Receipt:
    """One block for the passive decoder, optionally also for a trial."""

    source: object
    sequence: int
    owner: TrialOwner | None
    delivery: Delivery | None


class TrialConnection:
    """One non-reusable receiver in the offline experiment.

    HA owns the journal, permissions and lifecycle. The receiver stamps input
    before scheduling HA. Closing the source retires its outstanding callbacks
    even if a replacement uses the same endpoint. Lock order is link → trial.
    """

    def __init__(self, *, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._source = object()
        self._received = self._admitted = 0
        self._closed = False
        self._owner: TrialOwner | None = None

    def arm(
        self, operation_id: str, desired: bool, started: float, *, quiet: bool
    ) -> TrialOwner:
        """Only for a newly reserved HA action on this exact connection."""
        with self._lock:
            now = self._clock()
            if (
                self._closed
                or self._owner is not None
                or not operation_id
                or quiet is not True
                or self._received != self._admitted
                or not started <= now < started + TIMEOUT
            ):
                raise ValueError("Receiver not ready")
            trial = BoostTrial(desired, started, clock=self._clock, armed_at=now)
            self._owner = TrialOwner(operation_id, trial)
            return self._owner

    def stamp(self, data: bytes, arrived: float | None) -> Receipt | None:
        with self._lock:
            if self._closed:
                return None
            owner = self._owner
            delivery = owner.trial.receive(data, arrived) if owner else None
            self._received += 1
            return Receipt(self._source, self._received, owner, delivery)

    def admit(self, receipt: Receipt) -> bool:
        """Check immediately before decoding, including passive-only blocks."""
        with self._lock:
            if self._closed or receipt.source is not self._source:
                return False
            if receipt.sequence != self._admitted + 1:
                self._retire()
                return False
            self._admitted = receipt.sequence
            return True

    def release(self, owner: TrialOwner) -> TrialOutcome | None:
        """End only the original operation, without discarding passive input."""
        with self._lock:
            if self._owner is not owner:
                return None
            result = owner.trial.cancel()
            self._owner = None
            return result

    def _retire(self) -> None:
        self._closed = True
        if self._owner is not None:
            self._owner.trial.cancel()

    def close(self) -> None:
        with self._lock:
            self._retire()
