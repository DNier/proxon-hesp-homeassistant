"""Poll-driven read recovery; no timers, I/O, write replay or guard changes."""

import time
from datetime import UTC, datetime, timedelta

BACKOFF_SECONDS = (30, 60, 120, 240, 300)


class ReadRecovery:
    """One reconnect attempt per due poll, retaining a bounded status snapshot."""

    def __init__(self, *, clock=None):
        self._clock = clock or time.monotonic
        self.pending = False
        self.in_progress = False
        self.failure_count = 0
        self.attempt_count = 0
        self.recovery_count = 0
        self.backoff_seconds = 0
        self.next_attempt_monotonic = None
        self.next_attempt_utc = None
        self.last_attempt_utc = None
        self.last_recovered_utc = None
        self.last_error_code = None
        self.blocked_reason = None
        self._attempt_failed = False

    @property
    def due(self):
        return (
            self.pending
            and self.blocked_reason is None
            and self.next_attempt_monotonic is not None
            and self._clock() >= self.next_attempt_monotonic
        )

    @property
    def remaining_seconds(self):
        """HA rounds scheduled refreshes to seconds and can fire slightly early."""
        return max(1.0, self.next_attempt_monotonic - self._clock())

    def failed(self, code):
        # Repeated local refusals must neither increase nor postpone backoff.
        if self.pending and (not self.in_progress or self._attempt_failed):
            return
        self.failure_count += 1
        self.backoff_seconds = BACKOFF_SECONDS[
            min(self.failure_count, len(BACKOFF_SECONDS)) - 1
        ]
        self.pending = True
        self._attempt_failed = self.in_progress
        self.next_attempt_monotonic = self._clock() + self.backoff_seconds
        self.next_attempt_utc = (
            datetime.now(UTC) + timedelta(seconds=self.backoff_seconds)
        ).isoformat()
        self.last_error_code = code

    def begin(self):
        self.in_progress = True
        self._attempt_failed = False
        self.attempt_count += 1
        self.last_attempt_utc = datetime.now(UTC).isoformat()

    def connected(self):
        self.pending = False

    def block(self, reason):
        self.blocked_reason = reason

    def finish(self, successful):
        recovered = successful and not self.pending and self.in_progress
        if successful and not self.pending:
            if recovered:
                self.recovery_count += 1
                self.last_recovered_utc = datetime.now(UTC).isoformat()
            self.failure_count = 0
            self.backoff_seconds = 0
            self.next_attempt_monotonic = self.next_attempt_utc = None
        self.in_progress = False
        return recovered

    def snapshot(self):
        return {
            "scope": "poll_driven_reads_only; no_write_replay_or_reconciliation",
            "pending": self.pending,
            "in_progress": self.in_progress,
            "failure_count": self.failure_count,
            "attempt_count": self.attempt_count,
            "recovery_count": self.recovery_count,
            "backoff_seconds": self.backoff_seconds,
            "next_attempt_monotonic": self.next_attempt_monotonic,
            "next_attempt_utc": self.next_attempt_utc,
            "last_attempt_utc": self.last_attempt_utc,
            "last_recovered_utc": self.last_recovered_utc,
            "last_error_code": self.last_error_code,
            "blocked_reason": self.blocked_reason,
        }
