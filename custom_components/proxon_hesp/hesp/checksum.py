"""HESP byte recurrence reconstructed from Markus Mauch's CC BY 4.0 table.

The state starts at 0xFFFF. Each byte is XORed into its low bits, followed
by the same invertible 16-bit linear transformation. This extends the
published end-aligned contributions without learning captured checksums.
See NOTICE.md and docs/CHECKSUM_ALGORITHM.md for derivation and validation.
"""

# Column i is the transformed state 1 << i; not a frame-specific lookup.
BYTE_TRANSFORM = (
    0xD1F4,
    0xA379,
    0x4663,
    0x8CC6,
    0x191D,
    0x323A,
    0x6474,
    0xC8E8,
    0x9141,
    0x2213,
    0x4426,
    0x884C,
    0x1009,
    0x2012,
    0x4024,
    0x8048,
)


def _contributions(columns: tuple[int, ...]) -> tuple[int, ...]:
    """Evaluate the published transform for one half of the 16-bit state."""
    values = [0]
    for column in columns:
        values += [value ^ column for value in values]
    return tuple(values)


# Keep the two clock checks and the telemetry decoder independent. All three
# validate every message, but need not walk its set bits on the HA event loop.
_LOW = _contributions(BYTE_TRANSFORM[:8])
_HIGH = _contributions(BYTE_TRANSFORM[8:])


def checksum(message: bytes) -> int | None:
    """Checksum excluding its two LE wire bytes; bounded to observed sizes.

    Header identity, payload length and value semantics are checked separately
    by the decoder. A matching checksum does not establish those properties.
    """
    if not 8 <= len(message) <= 136:
        return None
    state = 0xFFFF
    for byte in message:
        state = _LOW[(state & 0xFF) ^ byte] ^ _HIGH[state >> 8]
    return state
