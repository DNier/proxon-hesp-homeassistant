"""D06 readback and validation of H200/H201 time journal events.

The original +2 minute qualification remains decodable for pending and
completed operations. A manual HA sync has its own source identifier.
Read brackets describe host observations.
"""

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from .t300_clock import ClockDisplayError, decode_clock
from .t300_clock_pair import HostTimeline

CAPABILITY = "clock_minute_qualification"
SOURCE_ID = "direct-H201-minute-qualification-v1;calendar-procedure-unverified"
SYNC_SOURCE_ID = "manual-HA-time-H201-minute-sync-v1"
HOUR_SYNC_SOURCE_ID = "manual-HA-time-H200-hour-sync-v1"
TIME_SYNC_SOURCE_ID = "manual-HA-time-H200-H201-sync-v1"
MAX_SECONDS = 30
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
    source_id: str = SOURCE_ID

    @property
    def address(self):
        """First changed register. A second change shares the same intent."""
        return 200 if self.before_words[0] != self.target_words[0] else 201

    @property
    def requested_raw(self):
        return self.target_words[self.address - 200]

    def guard_intent(self):
        intent = {
            "capability": CAPABILITY,
            "address": self.address,
            "requested_raw": self.requested_raw,
            "before_raw": self.before_words[self.address - 200],
            "source_id": self.source_id,
            "expected_words": list(self.before_words),
        }
        if self.address == 200:
            intent["target_words"] = list(self.target_words)
        return intent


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


def clock_sync_intent(expected_words, target_minute) -> MinuteIntent:
    """Keep the caller's validated calendar intact except for H201."""
    before = calendar_words(expected_words)
    if (
        type(target_minute) is not int
        or not 0 <= target_minute <= 59
        or target_minute == before[1]
    ):
        raise ValueError("invalid_clock_sync_minute")
    target = (before[0], target_minute, *before[2:])
    return MinuteIntent(before, calendar_words(target), SYNC_SOURCE_ID)


def clock_time_intent(before, hour, minute) -> MinuteIntent:
    """Freeze a time correction with the date, weekday and format unchanged."""
    before = calendar_words(before)
    target = calendar_words((hour, minute, *before[2:]))
    if hour == before[0]:
        return clock_sync_intent(before, minute)
    source = HOUR_SYNC_SOURCE_ID if minute == before[1] else TIME_SYNC_SOURCE_ID
    return MinuteIntent(before, target, source)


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
    def complete(self) -> bool:
        """Require two matching calendars and a continuous acquisition timeline."""
        try:
            calendar_words(self.words)
        except ValueError:
            return False
        if len(self.requests) == 2:
            matching = all(
                isinstance(r, ClockBlockBracket)
                and r.address == 200
                and r.words == self.words
                and all(type(word) is int for word in r.words)
                for r in self.requests
            )
        else:
            matching = len(self.requests) == 14 and all(
                isinstance(r, ClockReadBracket)
                and r.address == 200 + i % 7
                and type(r.word) is int
                and r.word == self.words[i % 7]
                for i, r in enumerate(self.requests)
            )
        return matching and self._continuous()

    def _continuous(self) -> bool:
        # A temporary host-clock adjustment can disappear before the final
        # reply. Include both edges of every request in the same comparison.
        timeline = None
        previous = None
        for request in self.requests:
            for stamp, wall in (
                (request.start_monotonic_ns, request.start_utc),
                (request.end_monotonic_ns, request.end_utc),
            ):
                if type(stamp) is not int or (
                    previous is not None and stamp < previous
                ):
                    return False
                previous = stamp
                try:
                    utc = datetime.fromisoformat(wall)
                except TypeError, ValueError:
                    return False
                if utc.utcoffset() is None:
                    return False
                if timeline is None:
                    timeline = HostTimeline(stamp / 1e9, utc)
                elif not timeline.observe(stamp / 1e9, utc):
                    return False
        return True


def _checked_observation(words, requests) -> CalendarObservation:
    observation = CalendarObservation(words, tuple(requests))
    if not observation.complete:
        raise ValueError("invalid_clock_response")
    return observation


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
    return _checked_observation(requests[0].words, requests)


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
    return _checked_observation(calendar_words(first), reads)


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
