"""Receive-only timing gate for the observed 98-frame P2 sequence.

A slot is a property of a *fresh, isolated* TCP receive, never of a decoded
history. The caller must enforce a deadline on silence, consume ready in the
same event-loop turn, and wait for pending to clear before accepting a reply.
Discard this instance on disconnect, timeout or ValueError.
"""

import hashlib
import math
from collections import deque
from collections.abc import Iterable

from .checksum import checksum

# One rotation starting with the 02D9 response. Fingerprint the eight-byte
# headers and the counts in regular read requests, never measurement values.
_CYCLE_SIZE = 98
REQUIRED_GAPS = 3
MIN_LEAD_MS = 14
MAX_LEAD_MS = 24
MIN_ROTATION_MS = 4750
MAX_ROTATION_MS = 5050
MIN_STREAM_MS = 16000
MAX_REGULAR_CLOSE_MS = 95
MAX_GAP_MS = 350
MIN_CLOSING_MS = 66
SEND_BUDGET = 0.0015  # local seconds, including queueing and the final check
# Upper bounds for one setting transaction, also used to review its receipt.
CONFIRMATION_SECONDS = 22
READBACK_SECONDS = 50
# Every completed clean lead requires four single receives, the trigger
# and the closing request. Interior telemetry may share a TCP delivery.
_LEAD_FRAMES = 4
MIN_ISOLATED_RECEIVES = _LEAD_FRAMES + 2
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


def handoff_timing(
    empty: float, delivery: float, dispatch: float, checked: float
) -> tuple[str, dict[str, float] | None]:
    """Describe one local interval. Never use rounded times to grant a slot."""
    if not empty <= delivery <= dispatch <= checked or not (
        math.isfinite(empty) and math.isfinite(checked)
    ):
        return "invalid_order", None
    end = empty + SEND_BUDGET
    if delivery >= end:
        stage = "late_at_delivery"
    elif dispatch >= end:
        stage = "late_at_dispatch"
    elif checked >= end:
        stage = "late_at_check"
    else:
        stage = "within_budget"
    start, tcp, read, done = (
        round(t * 1e9) for t in (empty, delivery, dispatch, checked)
    )
    return stage, {
        "before_delivery": (tcp - start) / 1000,
        "queue": (read - tcp) / 1000,
        "check": (done - read) / 1000,
        "total": (done - start) / 1000,
    }


def valid_cooling_timing(times: Iterable[float], *, units_per_second: int) -> bool:
    """Bracket a direct cooling reply with two neighbouring 020A/022C pairs.

    Use original units and subtract before comparing, including on UTC clocks.
    The reference mode-to-report offsets were below 0.19 s. The cycle
    bounds match the passive BDE recovery comparison.
    """
    before, first, reply, after, last = times
    pair = 0.5 * units_per_second
    minimum = 3.5 * units_per_second
    maximum = 6.5 * units_per_second
    return (
        0 <= first - before <= pair
        and 0 <= last - after <= pair
        and first < reply < after
        and minimum <= after - before <= maximum
        and minimum <= last - first <= maximum
    )


def rotation_in_time(elapsed_ns: int) -> bool:
    """Compare two consecutive 02D9 starts on the same connection."""
    return MIN_ROTATION_MS * _MS <= elapsed_ns <= MAX_ROTATION_MS * _MS


def possible_rotation_end(elapsed_ns: int) -> bool:
    """Can the final packet still precede a valid start by a positive gap?"""
    return (MIN_ROTATION_MS - MAX_GAP_MS) * _MS <= elapsed_ns < MAX_ROTATION_MS * _MS


def regular_close(frame: bytes, elapsed_ns: int) -> bool:
    """Check the ordinary request that ends an unused P2 slot."""
    return (
        frame.startswith(_NEXT) and 72 * _MS <= elapsed_ns <= MAX_REGULAR_CLOSE_MS * _MS
    )


def reply_in_time(elapsed_ns: int) -> bool:
    """Apply the same arrival bounds to observed and solicited replies."""
    return 0 < elapsed_ns < _REPLY_LIMIT


def reply_close(frame: bytes, elapsed_ns: int, since_reply_ns: int) -> bool:
    return frame[:-2] == _NEXT and reply_close_in_time(elapsed_ns, since_reply_ns)


def reply_close_in_time(
    elapsed_ns: int, since_reply_ns: int, *, limit: int = _MAX_CLOSING
) -> bool:
    """Timing only. The receiver separately checks the closing request."""
    return since_reply_ns >= 12 * _MS and MIN_CLOSING_MS * _MS <= elapsed_ns <= limit


def is_lead_request(data: bytes) -> bool:
    """Only after validation, recognize the isolated request preceding 02D9."""
    return data[:-2] == _REQUEST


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

    _replies = _REPLIES
    _allow_delayed_telemetry = False
    _closing_request = _NEXT
    _close_limit = _MAX_CLOSING

    def __init__(self) -> None:
        super().__init__()
        self._start: int | None = None
        self._last: int | None = None
        self._recent: deque[int] = deque(maxlen=_LEAD_FRAMES)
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
    def ready_for_panel_review(self) -> bool:
        """The offline PTC handover requires three consecutive clean lead-ins."""
        return self.ready and self._pristine >= 3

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
            return self._trigger + self._close_limit + 1
        deadline = self._last + _MAX_GAP + 1
        if (
            self._allow_delayed_telemetry
            and self._trigger is not None
            and self._count >= _CYCLE_SIZE
            and not self._partial
        ):
            # Only between the closing request and the next lead-in. This
            # grace period can receive telemetry, never qualify a send.
            pos = (self._count - self._cycle.index(CYCLE_START)) % _CYCLE_SIZE
            if 2 <= pos < _CYCLE_SIZE - _LEAD_FRAMES:
                deadline = max(
                    deadline,
                    min(
                        self._last + 1_000 * _MS,
                        self._trigger + MIN_ROTATION_MS * _MS - _MAX_GAP,
                    ),
                )
        return deadline

    def _delayed_telemetry(self, data: bytes, at: int) -> bool:
        """Only a complete interior batch can account for a long TCP gap."""
        if (
            not self._allow_delayed_telemetry
            or self.pending
            or self._last is None
            or at >= self.silence_deadline_ns
        ):
            return False
        frames = self.complete_frames(data)
        if not self._interior_batch(data, frames):
            return False
        pos = (self._count - self._cycle.index(CYCLE_START)) % _CYCLE_SIZE
        # Each regular request/reply pair accounts for at most one pair
        # interval. Do not assign synthetic arrival times to its members.
        pairs = (len(frames) + 1) // 2
        return (
            pos + len(frames) <= _CYCLE_SIZE - _LEAD_FRAMES
            and at - self._last <= pairs * (MAX_REGULAR_CLOSE_MS + MAX_LEAD_MS) * _MS
        )

    @property
    def at_frame_boundary(self) -> bool:
        """Every byte received so far belongs to a fully checked frame."""
        return not self._partial and not self._failed

    def expect(self, header: bytes) -> None:
        """Reserve this slot for one specific reply and its closing boundary."""
        if (
            not self.ready
            or not isinstance(header, bytes)
            or header not in self._replies
        ):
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
        return self._feed(data, now, None)

    def _feed(
        self, data: bytes, now: float, checked: list[bytes] | None
    ) -> list[bytes]:
        self._ready = False
        self._irregular_close = False
        try:
            if self._failed or not data or len(data) > 65536 or not math.isfinite(now):
                raise ValueError("Invalid BDE stream")
            at = round(now * 1_000_000_000)
            if self._last is not None and (
                at <= self._last
                or (
                    at - self._last > _MAX_GAP and not self._delayed_telemetry(data, at)
                )
            ):
                raise ValueError("BDE stream timing discontinuity")
            self._last = at
            if self._start is None:
                self._start = at
            frames = checked if checked is not None else self._split(data)
            return self._parse(data, at, frames)
        except ValueError:
            self._failed = True
            raise

    def _interior_batch(self, data: bytes, frames: list[bytes]) -> bool:
        """Only complete telemetry away from both slot boundaries can coalesce."""
        if (
            self._count < _CYCLE_SIZE
            or len(frames) < 2
            or self._partial
            or b"".join(frames) != data
        ):
            return False
        # The 350 ms silence deadline and the verified cycle boundaries bound
        # the batch. A TCP packet count cannot identify a serial time slot.
        # _regular still checks each frame, in order, before another trigger.
        pos = (self._count - self._cycle.index(CYCLE_START)) % _CYCLE_SIZE
        # A bundle reaching into the lead-in disqualifies this opportunity
        # via _recent.clear(). It cannot invalidate a previously observed
        # isolated 02D9 → 02DF interval. Never include either boundary.
        return 2 <= pos and pos + len(frames) <= _CYCLE_SIZE

    def _regular_close_batch(self, data: bytes, frames: list[bytes]) -> bool:
        return False

    def _parse(self, data: bytes, at: int, frames: list[bytes]) -> list[bytes]:
        isolated = len(frames) == 1 and frames[0] == data
        if not isolated:
            if self.pending and not self._regular_close_batch(data, frames):
                raise ValueError("Ambiguous BDE reply window")
            # A batch cannot provide timing evidence or qualify a send.
            self._recent.clear()
            if not self.pending and not self._interior_batch(data, frames):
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
                len(recent) == _LEAD_FRAMES
                and self._cycle[(self._count - 2) % _CYCLE_SIZE] == _REQUEST
                and MIN_LEAD_MS * _MS <= at - recent[-1] <= MAX_LEAD_MS * _MS
                and 90 * _MS <= at - recent[-2] <= 110 * _MS
                and 190 * _MS <= at - recent[-4] <= 220 * _MS
                and 71 * _MS <= recent[-1] - recent[-2] <= 91 * _MS
            )
            if self._trigger is None or not rotation_in_time(at - self._trigger):
                self._clean = self._pristine = 0
            self._trigger = at
            self._pristine = self._pristine + 1 if pristine else 0
            # History measures the actual gap from each trigger to 02DF.
            # Lead-in jitter only disqualifies its own trigger. Both clocks
            # must still qualify the current four frames and all three gaps.
            self._ready = (
                self._clean >= REQUIRED_GAPS
                and pristine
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
        if _identity(frame) != self._closing_request or not reply_close_in_time(
            elapsed, at - self._replied, limit=self._close_limit
        ):
            raise ValueError("Unclean end of BDE reply window")
        assert self._expected is not None
        if self._expected[0] == 0x13:
            self._readback = self._expected[3:7]
        elif self._readback is not None:
            self._readback = None
        self._expected = self._replied = None
        return False


# On the P2 a short board read or an acknowledged cyclic report can
# precede another regular exchange. The full sequence fingerprint and
# exact request/reply headers are checked separately, on both clocks.
_MODE_READS = {
    # point: (request argument, reply bytes)
    **dict.fromkeys((0x0160, 0x0168), (1, 1)),
    **dict.fromkeys((0x0120, 0x0206, 0x0519, 0x0123, 0x020F), (1, 2)),
    **dict.fromkeys(
        (
            0x006C,
            0x0105,
            0x0110,
            0x0115,
            0x011C,
            0x01F5,
            0x051C,
            0x0208,
            0x00ED,
            0x00EE,
            *range(0x02D0, 0x02D6),
            0x02D7,
            0x02D9,
        ),
        (1, 4),
    ),
    **dict.fromkeys((0x0116, 0x051D, 0x051E, 0x032E), (2, 4)),
    0x0330: (0, 4),
    0x00C9: (2, 8),
    0x00D7: (2, 8),
}
_MODE_REPLIES = {
    b"\x10\x80\0" + point.to_bytes(4, "little") + bytes((4, arg, 0)): b"\x22\x40\0"
    + point.to_bytes(4, "little")
    + bytes((2 * size,))
    for point, (arg, size) in _MODE_READS.items()
}
_MODE_REPLIES.update(
    {
        b"\x11\x80\0" + point.to_bytes(4, "little") + bytes((2 * size,)): b"\x23\x40\0"
        + point.to_bytes(4, "little")
        + b"\0"
        for size, points in (
            (2, (0x020A, 0x022C, 0x00E1)),
            (4, (0x0226, 0x0227, 0x0229, 0x022A, 0x01F8, 0x03B6)),
        )
        for point in points
    }
)


def mode_lead(data: bytes) -> bool:
    return len(data) in (12, 14) and _identity(data) in _MODE_REPLIES


class ModeWindow(BdeWindow):
    """Use only fresh isolated pairs from a recognized P2 rotation."""

    _allow_delayed_telemetry = True

    # The direct reply must still arrive on its own within 60 ms. Once it
    # did, the next regular board exchange may arrive together over TCP.
    # Check its exact identity and sequence. A batch supplies no lead-in.
    _close_limit = _MAX_GAP

    def _regular_close_batch(self, data: bytes, frames: list[bytes]) -> bool:
        # A TCP callback may combine the closing pair and the next request.
        # The solicited reply itself must have been isolated and on time.
        # _split verified each CRC. Only an unbroken run of complete regular
        # frames in the exact reference order may finish this reservation.
        return (
            self._replied is not None
            and len(frames) >= 2
            and b"".join(frames) == data
            and _identity(frames[0]) == self._closing_request
            and all(
                _identity(frame) == self._cycle[(self._count + i) % _CYCLE_SIZE]
                for i, frame in enumerate(frames)
            )
        )

    def _timing(self, frame: bytes, at: int) -> None:
        recent = self._recent
        if (
            self._count >= _CYCLE_SIZE
            and frame[:3] in (b"\x22\x40\0", b"\x23\x40\0")
            and len(recent) == _LEAD_FRAMES
            and MIN_LEAD_MS * _MS <= at - recent[-1] <= MAX_LEAD_MS * _MS
            and 90 * _MS <= at - recent[-2] <= 110 * _MS
            and 190 * _MS <= at - recent[-4] <= 220 * _MS
            and 71 * _MS <= recent[-1] - recent[-2] <= 91 * _MS
        ):
            request = self._cycle[(self._count - 2) % _CYCLE_SIZE]
            following = self._cycle[self._count % _CYCLE_SIZE]
            if _MODE_REPLIES.get(request) == frame[:8] and following[:3] in (
                b"\x10\x80\0",
                b"\x11\x80\0",
            ):
                self._trigger = at
                self._closing_request = following
                self._ready = True
        recent.append(at)


class DeliveryWindow:
    """Require the timing checks at both TCP delivery and reader dispatch.

    Queueing can make an invalid interval look valid in either direction.
    Keep the two histories independent and discard both on any failure.
    Neither parser can generate a command.
    """

    _window = BdeWindow

    def __init__(self) -> None:
        self._delivery = self._window()
        self._dispatch = self._window()
        self._trigger_at: float | None = None
        self._margin_ns = 0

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
        return self._dispatch.silence_deadline_ns - self._margin_ns

    @property
    def at_frame_boundary(self) -> bool:
        return self._delivery.at_frame_boundary and self._dispatch.at_frame_boundary

    def expect(self, header: bytes) -> None:
        self._delivery.expect(header)
        self._dispatch.expect(header)

    def discard_unsent_slot(self) -> None:
        """Release only a reservation. Preserve the mandatory address after ACK."""
        for window in (self._delivery, self._dispatch):
            if (
                not window.pending
                or window._replied is not None
                or (
                    not isinstance(window, ModeWindow)
                    and (window._expected[0] != 0x12 or window._readback is not None)
                )
            ):
                raise ValueError("Not a deferrable slot")
            window._expected = None
        self._margin_ns = 0
        self._trigger_at = None

    def restart_after_pause(
        self, now: float, delivered_at: float, data: bytes = b""
    ) -> bool:
        """Rebuild both timing histories without losing byte or sequence checks."""
        if self.pending or not any(
            w._last is not None
            and round(t * 1e9) - w._last > _MAX_GAP
            and not w._delayed_telemetry(data, round(t * 1e9))
            for w, t in ((self._delivery, delivered_at), (self._dispatch, now))
        ):
            return False
        for w in (self._delivery, self._dispatch):
            w._start = w._trigger = None
            w._clean = w._pristine = 0
            w._recent.clear()
            w._last = None
        self._trigger_at = None
        return True

    def limit_reply(self, earliest: float) -> None:
        """Charge both clocks only for the delay before transport delivery."""
        if self._trigger_at is None or not earliest <= self._trigger_at:
            raise ValueError("Invalid trigger timing")
        self._margin_ns = round(self._trigger_at * 1e9) - round(earliest * 1e9)

    def feed(self, data: bytes, now: float, delivered_at: float) -> list[bytes]:
        if not delivered_at <= now:
            raise ValueError("Invalid delivery time")
        # A queued reply still has its own arrival and processing instants.
        # Only tighten the maximum intervals, never move the minimums.
        if self._margin_ns and (
            round(delivered_at * 1e9) + self._margin_ns
            >= self._delivery.silence_deadline_ns
            or round(now * 1e9) >= self.silence_deadline_ns
        ):
            raise ValueError("BDE reply window expired")
        checked = self._delivery.feed(data, delivered_at)
        # Only the framing and integrity of this one immutable receive are
        # common. Each clock checks cycle order, timing and pending replies.
        # Keep independent buffers for fragments and mixed receives.
        if (
            type(data) is not bytes
            or len(checked) != 1
            or checked[0] != data
            or not self.at_frame_boundary
        ):
            checked = None
        frames = self._dispatch._feed(data, now, checked)
        if self._delivery.ready != self._dispatch.ready and not isinstance(
            self._delivery, ModeWindow
        ):
            raise ValueError("Ambiguous BDE timing at reader dispatch")
        if self.ready:
            self._trigger_at = delivered_at
        if not self.pending:
            self._margin_ns = 0
        return frames
