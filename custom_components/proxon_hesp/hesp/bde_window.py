"""Receive-only timing gate for the observed 98-frame P2 sequence.

A slot is a property of a *fresh, isolated* TCP receive, never of a decoded
history. The caller must enforce a deadline on silence, consume ready in the
same event-loop turn, and wait for pending to clear before accepting a reply.
Discard this instance on disconnect, timeout or ValueError.
"""

import hashlib
import math
from collections import deque

from .checksum import checksum

# One rotation starting with the 02D9 response. Fingerprint the eight-byte
# headers and the counts in regular read requests, never measurement values.
_CYCLE_SIZE = 98
REQUIRED_GAPS = 3
MIN_LEAD_MS = 14
MIN_ROTATION_MS = 4750
MAX_ROTATION_MS = 5050
MIN_STREAM_MS = 16000
MAX_REGULAR_CLOSE_MS = 95
MAX_GAP_MS = 350
MIN_CLOSING_MS = 66
SEND_BUDGET = 0.0015  # seconds from the HA transport delivery, including queueing
# Every split or bundled receive resets all gaps. From the first isolated
# trigger to the fourth takes three full rotations plus the final trigger.
MIN_ISOLATED_RECEIVES = REQUIRED_GAPS * _CYCLE_SIZE + 1
_SIGNATURE = "d4ed9b31a557ff407f515d2762e1efdd3b01b0e2a497bce27167f8f85119398e"
_ROUTES = frozenset(
    bytes.fromhex(route)
    for route in (
        "108000",
        "108007",
        "118000",
        "118007",
        "224000",
        "234000",
        "e24100",
        "e34100",
    )
)
CYCLE_START = bytes.fromhex("224000d902000008")
_REQUEST = bytes.fromhex("108000d9020000040100")
_NEXT = bytes.fromhex("108000df020000041c00")
_REPLIES = frozenset(
    bytes.fromhex(header)
    for header in (
        "1240009101000004",
        "1240009201000004",
        "1240009401000008",
        "1240009501000002",
        "1240009601000004",
        "1240009a01000002",
        "1240009d01000004",
        "13c0009101000000",
        "13c0009401000000",
        "13c0009601000000",
        "13c0009a01000000",
    )
)
_MS = 1_000_000  # nanoseconds
_MAX_GAP = MAX_GAP_MS * _MS
_REPLY_LIMIT = 60 * _MS
_MAX_CLOSING = 100 * _MS


def regular_close(frame: bytes, elapsed_ns: int) -> bool:
    """Check the ordinary request that ends an unused P2 slot."""
    return (
        frame.startswith(_NEXT) and 72 * _MS <= elapsed_ns <= MAX_REGULAR_CLOSE_MS * _MS
    )


def reply_in_time(elapsed_ns: int) -> bool:
    """Apply the same arrival bounds to observed and solicited replies."""
    return 0 < elapsed_ns < _REPLY_LIMIT


def reply_close(frame: bytes, elapsed_ns: int, since_reply_ns: int) -> bool:
    return (
        frame[:-2] == _NEXT
        and since_reply_ns >= 12 * _MS
        and MIN_CLOSING_MS * _MS <= elapsed_ns <= _MAX_CLOSING
    )


def _identity(frame: bytes) -> bytes:
    return frame[:-2] if frame[0] == 0x10 else frame[:8]


class P2Sequence:
    """Frame integrity and reference cycle identity without any timing rights."""

    def __init__(self) -> None:
        self._cycle: list[bytes] = []
        self._count = 0
        self._partial = b""

    @staticmethod
    def complete_frames(data: bytes) -> list[bytes]:
        """Check a standalone block for diagnostics without any cycle history."""
        if not 10 <= len(data) <= 65536:
            return []
        block = P2Sequence()
        try:
            frames = block._split(data)
        except ValueError:
            return []
        return [] if block._partial else frames

    def _split(self, data: bytes) -> list[bytes]:
        buf = self._partial + data
        offset = 0
        frames = []
        while len(buf) - offset >= 8:
            size = buf[offset + 7]
            if size % 2:
                raise ValueError("Invalid HESP payload length")
            end = offset + 10 + size // 2
            if end > len(buf):
                break
            frame = buf[offset:end]
            if checksum(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
                raise ValueError("Invalid HESP checksum")
            frames.append(frame)
            offset = end
        self._partial = buf[offset:]
        return frames

    def _regular(self, frame: bytes) -> None:
        identity = _identity(frame)
        if self._count < _CYCLE_SIZE:
            if frame[:3] not in _ROUTES or identity in self._cycle:
                raise ValueError("Unexpected HESP participant or duplicate frame")
            self._cycle.append(identity)
            if len(self._cycle) == _CYCLE_SIZE:
                pos = self._cycle.index(CYCLE_START)
                ordered = self._cycle[pos:] + self._cycle[:pos]
                if hashlib.sha256(b"".join(ordered)).hexdigest() != _SIGNATURE:
                    raise ValueError("Unrecognised P2 cycle")
        elif identity != self._cycle[self._count % _CYCLE_SIZE]:
            raise ValueError("P2 sequence changed")
        self._count += 1


class BdeWindow(P2Sequence):
    """Check one continuous stream. No sockets, commands or retries."""

    def __init__(self) -> None:
        super().__init__()
        self._start: int | None = None
        self._last: int | None = None
        self._recent: deque[int] = deque(maxlen=4)
        self._trigger: int | None = None
        self._clean = self._pristine = 0
        self._ready = False
        self._irregular_close = False
        self._expected: bytes | None = None
        self._readback: bytes | None = None
        self._replied: int | None = None
        self._failed = False

    @property
    def ready(self) -> bool:
        """Only the current unconsumed trigger can qualify."""
        return self._ready and not self._failed

    @property
    def pending(self) -> bool:
        """The reply or its following regular request is still outstanding."""
        return self._expected is not None

    @property
    def irregular_close(self) -> bool:
        """This receive closed a gap outside the regular timing range."""
        return self._irregular_close

    @property
    def silence_deadline_ns(self) -> int:
        """First invalid instant after a receive, in the parser's time units."""
        assert self._last is not None
        if self.pending:
            assert self._trigger is not None
            if self._replied is None:
                return self._trigger + _REPLY_LIMIT
            return self._trigger + _MAX_CLOSING + 1
        return self._last + _MAX_GAP + 1

    @property
    def at_frame_boundary(self) -> bool:
        """Every byte received so far belongs to a fully checked frame."""
        return not self._partial and not self._failed

    def expect(self, header: bytes) -> None:
        """Reserve this slot for one specific reply and its closing boundary."""
        if not self.ready or not isinstance(header, bytes) or header not in _REPLIES:
            self._failed = True
            raise ValueError("No qualified BDE window or invalid reply identity")
        if self._readback is not None and (
            header[0] != 0x12 or header[3:7] != self._readback
        ):
            self._failed = True
            raise ValueError("Only a matching BDE readback is allowed after ACK")
        self._ready = False
        self._expected = header

    def feed(self, data: bytes, now: float) -> list[bytes]:
        """Accept one raw TCP receive and its monotonic timestamp in seconds."""
        self._ready = False
        self._irregular_close = False
        try:
            if self._failed or not data or len(data) > 65536 or not math.isfinite(now):
                raise ValueError("Invalid BDE stream")
            at = round(now * 1_000_000_000)
            if self._last is not None and not 0 < at - self._last <= _MAX_GAP:
                raise ValueError("BDE stream timing discontinuity")
            self._last = at
            if self._start is None:
                self._start = at
            return self._parse(data, at)
        except ValueError:
            self._failed = True
            raise

    def _parse(self, data: bytes, at: int) -> list[bytes]:
        frames = self._split(data)
        isolated = len(frames) == 1 and frames[0] == data
        if not isolated:
            if self.pending:
                raise ValueError("Ambiguous BDE reply window")
            self._recent.clear()
            self._trigger = None
            self._clean = self._pristine = 0
        for frame in frames:
            if self.pending and self._reply(frame, at):
                continue
            self._regular(frame)
            if isolated:
                self._timing(frame, at)
        return frames

    def _timing(self, frame: bytes, at: int) -> None:
        if frame.startswith(CYCLE_START):
            assert self._start is not None
            recent = self._recent
            # Bound TCP jitter on the reference path at three scales. The
            # trigger must follow its own request and two regular pairs.
            # Only completed gaps count, never the gap being predicted.
            pristine = (
                len(recent) == 4
                and self._cycle[(self._count - 2) % _CYCLE_SIZE] == _REQUEST
                and MIN_LEAD_MS * _MS <= at - recent[-1] <= 24 * _MS
                and 90 * _MS <= at - recent[-2] <= 110 * _MS
                and 190 * _MS <= at - recent[-4] <= 220 * _MS
                and 71 * _MS <= recent[-1] - recent[-2] <= 91 * _MS
            )
            if (
                self._trigger is None
                or not MIN_ROTATION_MS * _MS
                <= at - self._trigger
                <= MAX_ROTATION_MS * _MS
            ):
                self._clean = self._pristine = 0
            self._trigger = at
            self._pristine = self._pristine + 1 if pristine else 0
            # After an ACK and clean boundary, only the matching read is
            # possible. It still needs three clean gaps and a clean current
            # lead-in, but jitter in either earlier lead-in need not delay it.
            self._ready = (
                self._clean >= REQUIRED_GAPS
                and self._pristine >= (1 if self._readback is not None else 3)
                and self._count > 300
                and at - self._start >= MIN_STREAM_MS * _MS
            )
        elif frame.startswith(_NEXT) and self._trigger is not None:
            if regular_close(frame, at - self._trigger):
                self._clean += 1
            else:
                self._clean = self._pristine = 0
                self._irregular_close = True
        self._recent.append(at)

    def _reply(self, frame: bytes, at: int) -> bool:
        """Exclude only the exact reply from the regular cycle."""
        assert self._trigger is not None
        elapsed = at - self._trigger
        if self._replied is None:
            if frame[:8] != self._expected or not reply_in_time(elapsed):
                raise ValueError("Unexpected or late BDE reply")
            self._replied = at
            return True
        if not reply_close(frame, elapsed, at - self._replied):
            raise ValueError("Unclean end of BDE reply window")
        assert self._expected is not None
        if self._expected[0] == 0x13:
            self._readback = self._expected[3:7]
        elif self._readback is not None:
            self._readback = None
        self._expected = self._replied = None
        return False


class DeliveryWindow:
    """Require the timing checks at both TCP delivery and reader dispatch.

    Queueing can make an invalid interval look valid in either direction.
    Keep the two histories independent and discard both on any failure.
    Neither parser can generate a command.
    """

    def __init__(self) -> None:
        self._delivery = BdeWindow()
        self._dispatch = BdeWindow()

    @property
    def ready(self) -> bool:
        return self._delivery.ready and self._dispatch.ready

    @property
    def pending(self) -> bool:
        return self._delivery.pending or self._dispatch.pending

    @property
    def irregular_close(self) -> bool:
        return self._delivery.irregular_close or self._dispatch.irregular_close

    @property
    def silence_deadline_ns(self) -> int:
        # A delivered packet may still be queued for dispatch. Both checks
        # still apply to every actual receive, including the queued one.
        return self._dispatch.silence_deadline_ns

    @property
    def at_frame_boundary(self) -> bool:
        return self._delivery.at_frame_boundary and self._dispatch.at_frame_boundary

    def expect(self, header: bytes) -> None:
        self._delivery.expect(header)
        self._dispatch.expect(header)

    def feed(self, data: bytes, now: float, delivered_at: float) -> list[bytes]:
        if not delivered_at <= now:
            raise ValueError("Invalid delivery time")
        self._delivery.feed(data, delivered_at)
        frames = self._dispatch.feed(data, now)
        if self._delivery.ready != self._dispatch.ready:
            raise ValueError("Ambiguous BDE timing at reader dispatch")
        return frames
