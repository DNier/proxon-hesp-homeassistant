"""Passive P2 heat-element observations and separate external write evidence.

Only the offline review has the client's request log. Passive reception can
corroborate a pair of words, never the sender, cause or success of a command.
"""

import hashlib
from dataclasses import replace
from math import isfinite
from typing import NamedTuple

from .bde_mode import (
    PANEL_MAX_AGE_SECONDS,
    PanelInstant,
    PanelReading,
    PanelSequence,
    PanelSettings,
    PanelSnapshot,
    PtcBaseline,
    PtcReadback,
    PtcTrial,
)
from .bde_window import (
    CYCLE_START,
    MAX_GAP_MS,
    SEND_BUDGET,
    BdeWindow,
    P2Sequence,
    possible_rotation_end,
    regular_close,
    reply_close,
    reply_in_time,
    rotation_in_time,
    valid_cooling_timing,
)

_MS = 1_000_000
_BUDGET_NS = round(SEND_BUDGET * 1e9)
_PRIMARY = 0x023F
_CONTROL = 0x028F
_ACK = bytes.fromhex("13c0003f02000000")
_PRIMARY_REPLY = bytes.fromhex("1240003f02000004")
_CONTROL_REPLY = bytes.fromhex("1240008f02000004")
_MODE = 0x0191
_COOLING = 0x022A
_PREVIOUS = {_COOLING: _MODE, _PRIMARY: _COOLING, _CONTROL: _PRIMARY}
_READS = {
    _MODE: (bytes.fromhex("12400091010000040300"),),
    _COOLING: (bytes.fromhex("1240002a020000040100"),),
    _PRIMARY: (_PRIMARY_REPLY + b"\0\0", _PRIMARY_REPLY + b"\x01\0"),
    _CONTROL: (_CONTROL_REPLY + b"\0\0", _CONTROL_REPLY + b"\x01\0"),
}
_MODE_REPORT = bytes.fromhex("1180000a020000040300")
_COOLING_REPORT = bytes.fromhex("1180002c020000040100")
_REPORTS = frozenset((_MODE_REPORT, _COOLING_REPORT))
# Keep the qualification as narrow as the observed Comfort trial.
_REQUIRED = (
    frozenset(
        bytes.fromhex(body)
        for body in (
            "118000e1000000040300",  # requested level 3
            "22400008020000081a100080",  # controller status in this trial
            "224000d7000000100080a2450080a245",  # both fan inputs 52 %
            "11800027020000080000a841",  # 21 °C
            "2240001c0500000800000000",  # compressor stopped
            "118000f80100000800000000",  # unchanged panel flags
            "2240006c0000000825000000",  # valves
            "11800791010000040000",  # module context only, no room PTC inference
            "118000b60300000800000000",
        )
    )
    | _REPORTS
)


class _Rotation(P2Sequence):
    """One direct reply inserted into the reference 98-frame rotation."""

    def __init__(self, start: int, reply_ns: int, point: int) -> None:
        super().__init__()
        self.start = start
        self.reply_ns = reply_ns
        self.point = point
        self.reports: dict[bytes, int] = {}
        self.remaining = set(_REQUIRED)
        self.last: int | None = None

    def accept(self, at: int, frame: bytes) -> bool:
        if (
            type(at) is not int
            or at < 0
            or (self.last is not None and not 0 < at - self.last <= MAX_GAP_MS * _MS)
            or type(frame) is not bytes
            or self.complete_frames(frame) != [frame]
        ):
            return False
        self.last = at
        if self._count == 0 and not frame.startswith(CYCLE_START):
            return False
        if self._count == 1 and not (
            regular_close(frame, at - self.start)
            and reply_close(frame, at - self.start, at - self.reply_ns)
        ):
            return False
        try:
            self._regular(frame)
        except ValueError:
            return False
        self.remaining.discard(frame[:-2])
        if frame[:-2] in _REPORTS:
            self.reports.setdefault(frame[:-2], at)
        return True

    @property
    def complete(self) -> bool:
        # The last observed rotation has no following trigger yet. Its end
        # must leave room for a positive gap to a valid next trigger.
        return (
            self._count == 98
            and not self.remaining
            and self.last is not None
            and possible_rotation_end(self.last - self.start)
        )


def _consecutive(first: _Rotation, start: int) -> bool:
    return (
        first.complete
        and first.last is not None
        and 0 < start - first.last <= MAX_GAP_MS * _MS
        and rotation_in_time(start - first.start)
    )


def _begin(trigger: tuple[int, bytes], at: int, reply: bytes) -> _Rotation | None:
    start, frame = trigger
    if (
        type(start) is not int
        or type(at) is not int
        or not reply_in_time(at - start)
        or type(reply) is not bytes
        or P2Sequence.complete_frames(reply) != [reply]
    ):
        return None
    rotation = _Rotation(start, at, int.from_bytes(reply[3:7], "little"))
    if not rotation.accept(start, frame):
        return None
    rotation.last = at
    return rotation


def _cooling_bracket(mode: _Rotation, cooling: _Rotation) -> bool:
    """Two complete rotations each contain one 020A and 022C report."""
    return valid_cooling_timing(
        (
            mode.reports[_MODE_REPORT],
            mode.reports[_COOLING_REPORT],
            cooling.reply_ns,
            cooling.reports[_MODE_REPORT],
            cooling.reports[_COOLING_REPORT],
        ),
        units_per_second=1_000_000_000,
    )


class _Pair(NamedTuple):
    primary_ns: int
    control: _Rotation
    value: bool
    panel_times: tuple[int, int] | None


class PtcObservation:
    """Observe 023F/028F, optionally preceded by adjacent 0191/022A reads."""

    _CONTEXT = frozenset(body[:8] for body in _REQUIRED)

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._trigger: tuple[int, bytes] | None = None
        self._rotation: _Rotation | None = None
        self._reads: list[_Rotation] = []
        self._word: bytes | None = None
        self._sample: _Pair | None = None

    def _continues(self, sequence: _Rotation, at: int, data: bytes) -> bool:
        """Only ordinary, unchanged cycles can preserve a completed pair."""
        if not sequence.accept(at, data):
            return False
        if data.startswith(CYCLE_START):
            interval = at - sequence.start
            sequence.start = at
            return rotation_in_time(interval)
        if self._trigger is not None:
            return regular_close(data, at - sequence.start)
        return data[:8] not in self._CONTEXT or data[:-2] in _REQUIRED

    def receive(self, data: bytes, received: float | None) -> None:
        """Check each reply and its entire rotation independently of sending."""
        if received is None or not isfinite(received):
            self.reset()
            return
        at = round(received * 1e9)
        if self._sample is not None:
            # Continue checking the regular sequence after closure. A split or
            # bundled receive could hide an ACK or a contradictory readback.
            # Keep the trigger so a new 0191 or 023F can start another trace.
            if (
                at - self._sample.primary_ns >= PANEL_MAX_AGE_SECONDS * 1_000_000_000
                or not self._continues(self._sample.control, at, data)
            ):
                self._sample = None
        if data.startswith(CYCLE_START):
            if self._rotation or self._trigger:
                self.reset()
            self._trigger = (at, data)
            return
        if self._rotation is not None:
            current = self._rotation
            if not current.accept(at, data):
                self.reset()
            elif current._count == 98:
                self._finish_read(current)
            return
        trigger, self._trigger = self._trigger, None
        if trigger is None or not data.startswith(b"\x12\x40\x00"):
            if self._reads or data.startswith((b"\x12\x40", b"\x13\xc0")):
                self.reset()
            return
        self._sample = None
        point = int.from_bytes(data[3:7], "little")
        if data[:-2] not in _READS.get(point, ()):
            self.reset()
            return
        previous = self._reads[-1] if self._reads else None
        follows = (
            previous is not None
            and _PREVIOUS.get(point) == previous.point
            and _consecutive(previous, trigger[0])
        )
        if not follows:
            self.reset()
            if point not in (_MODE, _PRIMARY):
                return
        if point == _PRIMARY:
            self._word = data[8:-2]
        elif point == _CONTROL and self._word != data[8:-2]:
            self.reset()
            return
        self._rotation = _begin(trigger, at, data)
        if self._rotation is None:
            self.reset()

    def _finish_read(self, current: _Rotation) -> None:
        """A missing prefix must not discard a valid, independent PTC pair."""
        self._rotation = None
        if not current.complete:
            self.reset()
            return
        if current.point != _CONTROL:
            self._reads.append(current)
            return
        times = None
        if len(self._reads) == 3:
            mode, cooling, _ = self._reads
            if _cooling_bracket(mode, cooling):
                times = mode.reply_ns, cooling.reply_ns
        sample = _Pair(
            self._reads[-1].reply_ns, current, self._word == b"\x01\0", times
        )
        self.reset()
        self._sample = sample

    @property
    def has_pair(self) -> bool:
        return self._sample is not None

    def snapshot(self, now: float, max_age: float) -> dict | None:
        """Age the pair from the first reply, never from processing or closure."""
        if self._sample is None or not isfinite(now):
            return None
        first, sequence, value, _ = self._sample
        at = round(now * 1e9)
        age, other = at - first, at - sequence.reply_ns
        if (
            sequence.last is None
            or at < sequence.last
            or not 0
            <= other
            < age
            < min(max_age, PANEL_MAX_AGE_SECONDS) * 1_000_000_000
        ):
            return None
        return {
            "value_at_readback": value,
            "023f_age_seconds": age // 1_000_000_000,
            "028f_age_seconds": other // 1_000_000_000,
        }

    def permission_comparison(self, now: float, max_age: float) -> dict | None:
        """Report four successive observations after the next 02D9 closes 028F."""
        sample = self._sample
        if sample is None or sample.panel_times is None or sample.control._count <= 98:
            return None
        pair = self.snapshot(now, max_age)
        if pair is None:
            return None
        mode, cooling = sample.panel_times
        at = round(now * 1e9)
        if at - mode >= min(max_age, PANEL_MAX_AGE_SECONDS) * 1_000_000_000:
            return None
        # _READS and _REQUIRED admit only Comfort with cooling enabled.
        return {
            "mode": "comfort",
            "cooling": True,
            "ptc": sample.value,
            "0191_age_seconds": (at - mode) // 1_000_000_000,
            "022a_age_seconds": (at - cooling) // 1_000_000_000,
            "023f_age_seconds": pair["023f_age_seconds"],
            "028f_age_seconds": pair["028f_age_seconds"],
        }


class PtcExchange(NamedTuple):
    """One logged attempt with its entire 02D9 rotation. None denotes a read."""

    connection: str
    address: int
    setting: bool | None
    attempted_ns: int
    frames: tuple[tuple[int, bytes], ...]
    total_ns: int


def review_ptc_change(
    exchanges: tuple[PtcExchange, ...], *, requested: bool
) -> PanelSettings | None:
    """Report only the observed setting. The trial had no direct cooling reply."""
    readback = review_ptc_readback(exchanges, requested=requested)
    if readback is None:
        return None
    return PanelSettings(readback.mode, ptc=readback.primary)


def _review_exchange(
    item: PtcExchange,
    connection: str,
    address: int,
    setting: bool | None,
    previous: _Rotation | None = None,
) -> _Rotation | None:
    """Check one logged external attempt and its isolated response."""
    if (
        type(item) is not PtcExchange
        or type(item.connection) is not str
        or not item.connection
        or item.connection != connection
        or type(item.address) is not int
        or item.address != address
        or item.setting is not setting
        or type(item.attempted_ns) is not int
        or type(item.total_ns) is not int
        or type(item.frames) is not tuple
        or len(item.frames) != 99
        or any(type(row) is not tuple or len(row) != 2 for row in item.frames)
    ):
        return None
    at, reply = item.frames[1]
    rotation = _begin(item.frames[0], at, reply)
    if (
        rotation is None
        or not 0 <= item.attempted_ns - rotation.start <= item.total_ns < _BUDGET_NS
        or rotation.start + item.total_ns >= at
        or (previous is not None and not _consecutive(previous, rotation.start))
    ):
        return None
    if setting is None:
        if reply[:-2] not in _READS.get(address, ()):
            return None
    elif address != _PRIMARY or reply[:-2] != _ACK:
        return None
    if not all(rotation.accept(t, f) for t, f in item.frames[2:]):
        return None
    return rotation if rotation.complete else None


def _review_pair(
    exchanges: tuple[PtcExchange, ...],
    connection: str,
    previous: _Rotation | None = None,
) -> tuple[PanelReading, _Rotation] | None:
    """Date the comparison at the older answer and retain the closing rotation."""
    if len(exchanges) != 2:
        return None
    primary, control = exchanges
    first = _review_exchange(primary, connection, _PRIMARY, None, previous)
    if first is None:
        return None
    second = _review_exchange(control, connection, _CONTROL, None, first)
    word = primary.frames[1][1][8:10]
    if second is None or control.frames[1][1][8:10] != word:
        return None
    at = PanelInstant(connection, first.reply_ns)
    return PanelReading("stored_ptc", word == b"\x01\0", at), second


def review_ptc_baseline(
    exchanges: tuple[PtcExchange, ...], *, connection: str, trigger: tuple[int, bytes]
) -> PtcBaseline | None:
    """Review only evidence already available at the next trigger. No I/O rights."""
    if type(connection) is not str or not connection:
        return None
    pair = _review_pair(exchanges, connection)
    if pair is None:
        return None
    return _bind_pair(*pair, trigger)


def _bind_pair(
    reading: PanelReading, last: _Rotation, trigger: tuple[int, bytes]
) -> PtcBaseline | None:
    if type(trigger) is not tuple or len(trigger) != 2:
        return None
    start, frame = trigger
    if (
        type(start) is not int
        or type(frame) is not bytes
        or not frame.startswith(CYCLE_START)
        or P2Sequence.complete_frames(frame) != [frame]
    ):
        return None
    if not _consecutive(last, start):
        return None
    return PtcBaseline(
        reading.source,
        reading.value,
        reading.at,
        PanelInstant(reading.at.connection, start),
        "comfort",
        True,  # 020A and 022C checked in both rotations by _REQUIRED.
    )


def _regular_window(exchanges: tuple[PtcExchange, ...]) -> BdeWindow | None:
    """Replay only the regular frames of four independently reviewed rotations.

    The direct reply at index one was checked with its closing request by
    _review_exchange. It is not part of the 98 regular frames. No new reply
    headers are registered with the transmitter. This is a retrospective
    check on one receive clock, never a dispatch decision.
    """
    window = BdeWindow()
    origin = exchanges[0].frames[0][0]
    try:
        for exchange in exchanges:
            for index, (at, frame) in enumerate(exchange.frames):
                if index != 1:
                    # Preserve ns boundaries even for a long-running receiver.
                    window.feed(frame, (at - origin) / 1e9)
    except ValueError:
        return None
    return window


def _capture_id(exchanges: tuple[PtcExchange, ...]) -> bytes:
    """Match the exact four logs across reviews without retaining raw packets."""
    digest = hashlib.sha256()
    for item in exchanges:
        digest.update(f"{item.attempted_ns}/{item.total_ns}/".encode())
        for at, frame in item.frames:
            digest.update(f"{at}/{len(frame)}/".encode())
            digest.update(frame)
    return digest.digest()


class PreparedPanel:
    """Single-use offline comparison. Discard on any intervening reception."""

    def __init__(
        self, panel: PanelSnapshot, last: _Rotation, window: BdeWindow | None
    ) -> None:
        self.panel = panel
        self._last: _Rotation | None = last
        self._window = window

    def finish(
        self, *, connection: str, trigger: tuple[int, bytes]
    ) -> PanelSnapshot | None:
        """Consume the next actual frame, even when it disqualifies this slot."""
        last, self._last = self._last, None
        panel = self.panel
        if (
            last is None
            or type(connection) is not str
            or connection != panel.ptc.at.connection
        ):
            return None
        baseline = _bind_pair(panel.ptc, last, trigger)
        if baseline is None:
            return None
        slot = None
        if self._window is not None:
            origin = panel.sequence.starts[0].ns
            try:
                self._window.feed(trigger[1], (trigger[0] - origin) / 1e9)
            except ValueError:
                pass  # The observed values remain useful without a slot.
            else:
                if self._window.ready_for_panel_review:
                    slot = baseline.trigger
        return replace(panel, ptc=baseline, window_at=slot)


def prepare_ptc_panel(
    exchanges: tuple[PtcExchange, ...], *, connection: str
) -> PreparedPanel | None:
    """Review four complete rotations using no part of the next rotation."""
    if len(exchanges) != 4 or type(connection) is not str or not connection:
        return None
    mode, cooling = exchanges[:2]
    first = _review_exchange(mode, connection, _MODE, None)
    if first is None:
        return None
    second = _review_exchange(cooling, connection, _COOLING, None, first)
    if second is None or not _cooling_bracket(first, second):
        return None
    pair = _review_pair(exchanges[2:], connection, second)
    if pair is None:
        return None
    reading, last = pair
    panel = PanelSnapshot(
        PanelReading(
            "display_mode", "comfort", PanelInstant(connection, first.reply_ns)
        ),
        reading,
        PanelReading("stored_cooling", True, PanelInstant(connection, second.reply_ns)),
        sequence=PanelSequence(
            tuple(PanelInstant(connection, item.frames[0][0]) for item in exchanges),
            PanelInstant(connection, last.reply_ns),
            PanelInstant(connection, last.last),
            _capture_id(exchanges),
        ),
    )
    return PreparedPanel(panel, last, _regular_window(exchanges))


def review_ptc_panel(
    exchanges: tuple[PtcExchange, ...], *, connection: str, trigger: tuple[int, bytes]
) -> PanelSnapshot | None:
    """Bind the four stored settings reads to an actual following trigger."""
    pending = prepare_ptc_panel(exchanges, connection=connection)
    if pending is None:
        return None
    return pending.finish(connection=connection, trigger=trigger)


def review_ptc_readback(
    exchanges: tuple[PtcExchange, ...], *, requested: bool
) -> PtcReadback | None:
    """Require both old values, one ACK and both fresh new values in order."""
    if type(requested) is not bool or len(exchanges) != 5:
        return None
    write, primary, control = exchanges[2:]
    if type(write) is not PtcExchange or not write.frames:
        return None
    before = review_ptc_baseline(
        exchanges[:2], connection=write.connection, trigger=write.frames[0]
    )
    if before is None or before.value is requested:
        return None
    attempt = _review_exchange(write, write.connection, _PRIMARY, requested)
    if attempt is None:
        return None
    after = _review_pair(exchanges[3:], write.connection, attempt)
    if after is None or after[0].value is not requested:
        return None
    # Keep both observations and the SET trigger distinct. No raw frames
    # move into the planner. The periodic 022C context is a veto only.
    return PtcReadback(
        trigger=PanelInstant(write.connection, write.frames[0][0]),
        mode="comfort",
        primary=primary.frames[1][1][8:10] == b"\x01\0",
        control=control.frames[1][1][8:10] == b"\x01\0",
        primary_start_ns=primary.frames[0][0],
        primary_ns=primary.frames[1][0],
        control_start_ns=control.frames[0][0],
        control_ns=control.frames[1][0],
        closed_ns=control.frames[-1][0],
        cooling_report=True,  # verified on all five rotations by _REQUIRED
    )


def prepare_ptc_handover(
    exchanges: tuple[PtcExchange, ...], *, requested: bool
) -> tuple[PtcTrial, PreparedPanel] | None:
    """Confirm a simulated step at the final regular request, before 02D9.

    This review supplies no slot. The next 02D9 must arrive separately and
    pass PreparedPanel.finish with the exact same four final observations.
    """
    if len(exchanges) != 11:
        return None
    change = review_ptc_readback(exchanges[2:7], requested=requested)
    if change is None:
        return None
    connection = change.trigger.connection
    before = review_ptc_panel(
        exchanges[:4], connection=connection, trigger=exchanges[4].frames[0]
    )
    result = prepare_ptc_panel(exchanges[7:], connection=connection)
    if before is None or before.window_at != change.trigger or result is None:
        return None
    after = result.panel
    restart = exchanges[7].frames[0][0]
    if (
        not rotation_in_time(restart - change.control_start_ns)
        or not 0 < restart - change.closed_ns <= MAX_GAP_MS * _MS
        or after.ptc.value is not requested
    ):
        return None
    when = after.sequence.closed
    expected = PanelSettings("comfort", requested, True)
    if change.value_for(change.trigger, when, expected) is not requested:
        return None
    reason, _ = after.check(expected, when, previous=before, after_ns=change.control_ns)
    return (PtcTrial(before, change, after), result) if reason is None else None


def review_ptc_trial(
    exchanges: tuple[PtcExchange, ...], *, requested: bool, end: tuple[int, bytes]
) -> PtcTrial | None:
    """Full serial protocol. Its last 02D9 belongs to this confirmation."""
    prepared = prepare_ptc_handover(exchanges, requested=requested)
    if prepared is None:
        return None
    trial, panel = prepared
    connection = trial.change.trigger.connection
    after = panel.finish(connection=connection, trigger=end)
    if after is None:
        return None
    when = after.ptc.trigger
    expected = PanelSettings("comfort", requested, True)
    if trial.change.value_for(trial.change.trigger, when, expected) is not requested:
        return None
    reason, _ = after.check(
        expected, when, previous=trial.before, after_ns=trial.change.control_ns
    )
    return trial._replace(after=after) if reason is None else None
