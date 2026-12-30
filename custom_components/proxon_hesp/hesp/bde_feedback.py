"""Exact P2 cyclic samples shared by the passive comparison and guarded actions."""

import struct

from .decoder import intensive_flag

NORMAL_VALVES = bytes.fromhex("25000000")
CONTROL_MODES = {"comfort": 3, "eco_winter": 2}
_STAGES = {
    1: (b"\x0a", 2500),
    2: (b"\x12", 4000),
    3: (b"\x1a", 5200),
    4: (b"\x22", 10000),
}
_HEADERS = {
    bytes.fromhex(header): name
    for name, header in (
        ("valves", "2240006c00000008"),
        ("mode", "1180000a02000004"),
        ("level", "118000e100000004"),
        ("boost", "118000f801000008"),
        ("target", "1180002702000008"),
        ("stage", "2240000802000008"),
        ("drive", "224000d700000010"),
        ("rpm", "2240001c05000008"),
    )
}
CYCLIC_FIELDS = frozenset(_HEADERS.values())
_ROOM = bytes.fromhex("1180002602000008")


def room_in_range(value: float) -> bool:
    """Use the same plausible measurement range as the room sensor (0226)."""
    return type(value) is float and -20 <= value <= 60


def room_sample(frame: bytes, *, reference_trial: bool = False) -> bool | None:
    """An invalid 0226 vetoes a target even if a cached sample is still fresh."""
    if frame.startswith(_ROOM):
        value = struct.unpack("<f", frame[8:-2])[0]
        # Historical evidence is scoped to the room conditions of the trial.
        return 20.5 <= value <= 22.0 if reference_trial else room_in_range(value)
    return None


def cyclic_sample(frame: bytes) -> tuple[str, bytes] | None:
    """Extract one field from a validated, complete frame."""
    name = _HEADERS.get(frame[:8])
    if name is None:
        return None
    data = frame[8:-2]
    if name == "boost":
        # Preserve the field as a veto. Ignoring this frame could let an
        # earlier or later match earn credit across an unknown request.
        active = intensive_flag(data)
        data = b"" if active is None else bytes([64 if active else 0])
    return name, data


_HEATING_STAGES = {
    bytes.fromhex("1a130080"): bytes.fromhex("1a100080"),
    bytes.fromhex("1a930080"): bytes.fromhex("1a100080"),
    bytes.fromhex("22930080"): bytes.fromhex("22100080"),
}


def comfort_stage(status: bytes, valves: bytes | None) -> bytes:
    """Compare only documented Comfort heating pairs with the fan baseline."""
    if valves == bytes.fromhex("27000000"):
        return _HEATING_STAGES.get(status, status)
    return status


def operating_context(
    key: str, value, *, eco_mode: str = "eco_winter"
) -> dict[str, bytes]:
    mode = CONTROL_MODES[value] if key == "mode" else 3
    if key == "eco_level":
        mode = {"eco_summer": 1, "eco_winter": 2}[eco_mode]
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
