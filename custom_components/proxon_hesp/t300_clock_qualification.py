"""Bounded H201 qualification primitives, not a calendar write procedure.

Only a caller-selected +2 minute experiment is representable. Calendar words,
12-hour mode and ambiguous/nonexistent Berlin minutes are never guessed. The
read brackets are host API observations, not original electrical frame times.
"""

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from .t300_clock import ClockDisplayError, decode_clock

CAPABILITY = "clock_minute_qualification"
SOURCE_ID = "direct-H201-minute-qualification-v1;calendar-procedure-unverified"
MAX_SECONDS = 30
MAX_READBACKS = 3
FRESHNESS_NS = 2_000_000_000
BERLIN = ZoneInfo("Europe/Berlin")


def calendar_words(value, *, timezone: ZoneInfo = BERLIN) -> tuple[int, ...]:
    """Strictly validate the seven supplied words without doing any I/O."""
    if type(value) not in (list, tuple):
        raise ValueError("invalid_clock_words")
    words = tuple(value)
    decode_clock(list(words), timezone=timezone, observed_at=datetime.now(UTC))
    return words


@dataclass(frozen=True, slots=True)
class MinuteIntent:
    before_words: tuple[int, ...]
    target_words: tuple[int, ...]

    @property
    def requested_raw(self):
        return self.target_words[1]

    def guard_intent(self):
        return {
            "capability": CAPABILITY,
            "address": 201,
            "requested_raw": self.requested_raw,
            "before_raw": self.before_words[1],
            "source_id": SOURCE_ID,
            "expected_words": list(self.before_words),
        }


def minute_intent(expected_words, target_minute) -> MinuteIntent:
    """Freeze an explicit before-image and only its minute+2 target."""
    before = calendar_words(expected_words)
    if (
        type(target_minute) is not int
        or not 10 <= before[1] <= 50
        or target_minute != before[1] + 2
    ):
        raise ValueError("invalid_clock_minute_qualification")
    target = list(before)
    target[1] = target_minute
    return MinuteIntent(before, calendar_words(target))


@dataclass(frozen=True, slots=True)
class ClockReadBracket:
    address: int
    word: int
    start_utc: str
    end_utc: str
    start_monotonic_ns: int
    end_monotonic_ns: int


@dataclass(frozen=True, slots=True)
class ClockBlockBracket:
    address: int
    words: tuple[int, ...]
    start_utc: str
    end_utc: str
    start_monotonic_ns: int
    end_monotonic_ns: int


@dataclass(slots=True)
class ClockCheck:
    """Keep the last pair of D06 reads separate from accepted observations."""

    phase: str
    expected: tuple[int, ...]
    operation_id: str | None
    copies: list[tuple[str, str, tuple[int, ...]]] = field(default_factory=list)

    def snapshot(self) -> dict:
        """Compare complete copies only, without interpreting a match as an ACK."""
        replies = []
        for start, end, words in self.copies:
            error = None
            try:
                calendar_words(words)
            except ClockDisplayError as exc:
                error = exc.reason
            replies.append(
                {
                    "observed_from_utc": start,
                    "observed_until_utc": end,
                    "words": list(words),
                    "decode_error": error,
                    "differences": {
                        f"H{i}": {"expected": old, "observed": value}
                        for i, (old, value) in enumerate(
                            zip(self.expected, words, strict=True), 200
                        )
                        if old != value
                    },
                }
            )
        return {
            "phase": self.phase,
            "operation_id": self.operation_id,
            "expected_words": list(self.expected),
            "validation_timezone": BERLIN.key,
            "replies": replies,
            "copies_equal": replies[0]["words"] == replies[1]["words"]
            if len(replies) == 2
            else None,
        }


@dataclass(frozen=True, slots=True)
class CalendarObservation:
    words: tuple[int, ...]
    requests: tuple[ClockReadBracket | ClockBlockBracket, ...]

    @property
    def complete(self):
        if len(self.requests) == 2:
            return all(
                isinstance(r, ClockBlockBracket)
                and r.address == 200
                and r.words == self.words
                for r in self.requests
            )
        return len(self.requests) == 14 and all(
            isinstance(r, ClockReadBracket) for r in self.requests
        )

    def require_fresh(self):
        # H201 is followed by five reads in each copy. A fresh H206 response
        # cannot establish freshness of the actual word about to be written.
        target = next(
            (
                r
                for r in reversed(self.requests)
                if r.address == 201 or isinstance(r, ClockBlockBracket)
            ),
            None,
        )
        if target is None:
            raise ValueError("clock_before_read_expired")
        age = time.monotonic_ns() - target.start_monotonic_ns
        if not 0 <= age <= FRESHNESS_NS:
            raise ValueError("clock_before_read_expired")


async def before_deadline(awaitable, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        # asyncio.timeout(0) cancels on the next loop turn; a coroutine could
        # otherwise dispatch before its first suspension. Our call sites pass
        # unstarted coroutines, which must also be closed on this refusal.
        if inspect.iscoroutine(awaitable):
            awaitable.close()
        raise TimeoutError("clock_operation_deadline_expired")
    async with asyncio.timeout(max(0, remaining)):
        return await awaitable


async def read_block_calendar(
    port, deadline, check_current, *, before_dispatch, trace: ClockCheck | None = None
) -> CalendarObservation:
    """Compare two complete D06 replies without any single-word fallback."""
    requests = []

    def check_deadline():
        check_current()
        if time.monotonic() >= deadline:
            raise TimeoutError("clock_operation_deadline_expired")

    def check_dispatch():
        check_deadline()
        before_dispatch()

    for _ in range(2):
        utc = datetime.now(UTC)
        start = time.monotonic_ns()
        raw = await before_deadline(port.read_clock_words(check_dispatch), deadline)
        end = time.monotonic_ns()
        check_deadline()
        if end < start or type(raw) is not list:
            raise ValueError("invalid_clock_response")
        finished = datetime.now(UTC).isoformat()
        try:
            words = calendar_words(raw)
        except ClockDisplayError:
            # Only complete, structurally valid replies reach the decoder.
            if trace is not None:
                trace.copies.append((utc.isoformat(), finished, tuple(raw)))
            raise
        requests.append(
            ClockBlockBracket(200, words, utc.isoformat(), finished, start, end)
        )
        if trace is not None:
            trace.copies.append((utc.isoformat(), finished, words))
    if requests[0].words != requests[1].words:
        raise ValueError("clock_changed_during_read")
    return CalendarObservation(requests[0].words, tuple(requests))


async def read_calendar(
    port, deadline, *, check_current=None, trace: ClockCheck | None = None
) -> CalendarObservation:
    """Read all seven fields twice; reject disagreement and slow groups."""
    reads = []
    start = time.monotonic_ns()
    for _ in range(2):
        for address in range(200, 207):
            if check_current:
                check_current()
            utc = datetime.now(UTC)
            mono = time.monotonic_ns()
            words = await before_deadline(
                port.read_holding_registers(address, 1), deadline
            )
            end = time.monotonic_ns()
            if check_current:
                check_current()
            if (
                type(words) is not list
                or len(words) != 1
                or type(words[0]) is not int
                or not 0 <= words[0] < 0xFFFE
                or end < mono
            ):
                raise ValueError("invalid_clock_response")
            reads.append(
                ClockReadBracket(
                    address,
                    words[0],
                    utc.isoformat(),
                    datetime.now(UTC).isoformat(),
                    mono,
                    end,
                )
            )
        if trace is not None:
            batch = reads[-7:]
            trace.copies.append(
                (batch[0].start_utc, batch[-1].end_utc, tuple(r.word for r in batch))
            )
    # A transport may return its final word without yielding to asyncio's
    # timer. The last H206 reply must also precede the common deadline.
    if time.monotonic() >= deadline:
        raise TimeoutError("clock_operation_deadline_expired")
    first = tuple(r.word for r in reads[:7])
    if first != tuple(r.word for r in reads[7:]):
        raise ValueError("clock_changed_during_read")
    if not 0 <= time.monotonic_ns() - start < 60_000_000_000:
        raise ValueError("clock_changed_during_read")
    return CalendarObservation(calendar_words(first), tuple(reads))


@dataclass(frozen=True, slots=True)
class ClockMinuteResult:
    status: str
    requested_raw: int
    before_words: tuple[int, ...]
    after_words: tuple[int, ...] | None
    write_attempted: bool | None
    acknowledged: bool
    error_code: str | None = None
    operation_id: str | None = None
    before_observation: CalendarObservation | None = None
    after_observations: tuple[CalendarObservation, ...] = ()
    capability: str = CAPABILITY
    address: int = 201
