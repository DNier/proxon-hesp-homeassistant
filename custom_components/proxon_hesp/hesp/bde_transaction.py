"""One bounded user action on the observed P2. No transport, polling or retry."""

import math
import struct
from dataclasses import dataclass

from .bde_window import BdeWindow
from .checksum import checksum

TIMEOUT = 90
_ROOM = bytes.fromhex("1180002602000008")
_CONFIRMATION = 22
_READBACK = 50
# Exhaustive transitions. A desired value also pins the only allowed initial
# value. No address, variable duration or arbitrary payload is accepted.
_MODES = {"comfort": 3, "eco_winter": 2}
_STAGES = {2: (b"\x12", 4000), 3: (b"\x1a", 5200), 4: (b"\x22", 10000)}
_SETTINGS = {
    "mode": (0x0191, str, ("comfort", "eco_winter"), "<H"),
    "eco_level": (0x0196, int, (2, 3), "<H"),
    "boost": (0x019A, bool, (False, True), "<?"),
    "target": (0x0194, float, (20.5, 21.0), "<f"),
}
_HEADERS = {
    bytes.fromhex(header): name
    for name, header in (
        ("mode", "1180000a02000004"),
        ("level", "118000e100000004"),
        ("boost", "118000f801000008"),
        ("target", "1180002702000008"),
        ("stage", "2240000802000008"),
        ("drive", "224000d700000010"),
        ("rpm", "2240001c05000008"),
    )
}


def _context(key: str, value) -> dict[str, bytes]:
    mode = _MODES[value] if key == "mode" else (2 if key == "eco_level" else 3)
    boost = key == "boost" and value
    level = value if key == "eco_level" else (4 if boost else 3)
    status, speed = _STAGES[level]
    return {
        "mode": struct.pack("<H", mode),
        "level": struct.pack("<H", level),
        "boost": bytes([64 if boost else 0]),
        "target": struct.pack("<f", value if key == "target" else 21.0),
        "stage": status + b"\x10\0\x80",
        "drive": struct.pack("<ff", speed, speed),
        "rpm": bytes(4),
    }


@dataclass(frozen=True)
class _Step:
    address: int
    payload: bytes
    write: bool = False

    def _address(self) -> bytes:
        return self.address.to_bytes(4, "little")

    def request(self) -> bytes:
        route = b"\x31\x40\0" if self.write else b"\x10\x40\0"
        body = self.payload if self.write else b"\x01\0"
        data = route + self._address() + bytes([2 * len(body)]) + body
        return data + checksum(data).to_bytes(2, "little")

    def reply(self) -> bytes:
        if self.write:
            return b"\x13\xc0\0" + self._address() + b"\0"
        return (
            b"\x12\x40\0"
            + self._address()
            + bytes([2 * len(self.payload)])
            + self.payload
        )


class BdeTransaction:
    """Preconditions, immediate ACK, independent cyclic echo and direct readback."""

    def __init__(self, key: str, value, started: float) -> None:
        if type(key) is not str or key not in _SETTINGS or not math.isfinite(started):
            raise ValueError("Invalid BDE request")
        dp, kind, choices, fmt = _SETTINGS[key]
        if type(value) is not kind or value not in choices:
            raise ValueError("Unsupported BDE setting")
        old = choices[1 - choices.index(value)]
        self.key = key
        self.deadline = started + TIMEOUT
        self._initial = _context(key, old)
        self._final = _context(key, value)
        previous = struct.pack(fmt, _MODES[old] if key == "mode" else old)
        desired = struct.pack(fmt, _MODES[value] if key == "mode" else value)
        self._steps = []
        if key == "mode":
            self._steps.append(_Step(0x0196, b"\x03\0"))
        if key == "boost":
            self._steps.append(_Step(0x0195, b"\x1e"))
        self._steps.extend(
            [_Step(dp, previous), _Step(dp, desired, True), _Step(dp, desired)]
        )
        self._gate = BdeWindow()
        self._first = self._last = self._sent_at = None
        self._previous = started
        self._observed = {}
        self._counts = dict.fromkeys(self._initial, 0)
        self._response = None
        self._echoed = False
        self.write_attempted = False
        self.confirmed = False
        self._failed = False

    def _observe(self, frame: bytes, now: float) -> None:
        # A corrupt reading can be discarded by the telemetry decoder while
        # the previous cached temperature is still fresh. Check every sample.
        if self.key == "target" and frame.startswith(_ROOM):
            (room,) = struct.unpack("<f", frame[8:-2])
            if not 20.5 <= room <= 22.0:
                raise ValueError("Invalid room temperature during BDE action")
        name = _HEADERS.get(frame[:8])
        if name is None:
            return
        data = frame[8:-2]
        if name == "boost":
            data = bytes([data[0] & 64])
        if self.write_attempted and data == self._final[name]:
            self._observed[name] = now
            return
        if data != self._initial[name] or (
            self.write_attempted and name in self._observed
        ):
            raise ValueError("Unexpected change at panel or controller")
        if not self.write_attempted:
            self._observed[name] = now
            self._counts[name] += 1

    def feed(self, data: bytes, now: float) -> bytes | None:
        """Consume one receive. Return at most one frame for this exact instant."""
        try:
            if (
                self._failed
                or self.confirmed
                or not self._previous <= now < self.deadline
            ):
                raise ValueError("BDE action expired or closed")
            self._previous = now
            # The panel can reply to a later single read only if a complete
            # cyclic echo was already seen within the original time limit.
            if self._sent_at is not None and (
                now - self._sent_at > _READBACK
                or (now - self._sent_at > _CONFIRMATION and not self._echoed)
            ):
                raise ValueError("No timely independent confirmation")
            if (
                self._first is not None
                and not self.write_attempted
                and now - self._first > 30
            ):
                raise ValueError("BDE prerequisite expired")
            if (
                self._steps
                and self._steps[0].write
                and self._last is not None
                and now - self._last > 11
            ):
                raise ValueError("BDE pre-read expired")
            return self._receive(data, now)
        except ValueError:
            self._failed = True
            raise

    def _receive(self, data: bytes, now: float) -> bytes | None:
        frames = self._gate.feed(data, now)
        if self._response is not None:
            if self._gate.pending:
                if len(frames) != 1 or frames[0][:-2] != self._response:
                    raise ValueError("BDE value or acknowledgement mismatch")
                return None
            # BdeWindow has also verified the following regular request.
            self._response = None
            self._steps.pop(0)
            if not self._steps:
                self.confirmed = self._converged(now)
            return None
        for frame in frames:
            self._observe(frame, now)
        if self.write_attempted and not self._echoed:
            self._echoed = self._converged(now)
        if not self._steps:
            # 019A can answer before 0208 has caught up. Stay passive, even
            # when another trigger arrives, until the controller corroborates it.
            self.confirmed = self._converged(now)
            return None
        if not self._gate.ready or min(self._counts.values()) < 3:
            return None
        missing = self._initial.keys() - self._observed.keys()
        if missing and not (
            self.key == "boost" and self.write_attempted and missing == {"stage"}
        ):
            return None
        if self._last is not None and (
            now - self._last < 4.5 or min(self._observed.values()) <= self._last
        ):
            return None
        if now - min(self._observed.values()) > 5.5:
            raise ValueError("Stale cyclic reports")
        step = self._steps[0]
        if step.write:
            if self.deadline - now < _CONFIRMATION:
                raise ValueError("No time left for confirmation")
            self._observed.clear()
            self._sent_at = now
            self.write_attempted = True
        if self._first is None:
            self._first = now
        self._last = now
        self._response = step.reply()
        self._gate.expect(self._response[:8])
        return step.request()

    def _converged(self, now: float) -> bool:
        return (
            self._final.keys() == self._observed.keys()
            and now - min(self._observed.values()) <= 5.5
            and all(
                self._observed[name] >= self._observed["stage"]
                for name in ("boost", "level", "drive")
            )
        )
