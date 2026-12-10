"""Pinned reference read requests, independent of upstream entity labels.

Derived from the public register configuration at steuerlexi commit 074af63
and execution of ESPHome 2026.5.0's original range builder. No ESPHome runtime
code is included. This is a read strategy within the existing T300 identity.
"""

from .const import (
    CONF_T300_READ_STRATEGY,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_STANDARD,
)

REFERENCE_RANGES = (
    (3, 0, 4),
    (3, 9, 2),
    (3, 25, 1),
    (4, 11, 6),
    (4, 23, 6),
    (4, 38, 1),
    (4, 59, 2),
)
REFERENCE_SOURCE_COMMIT = "074af63b6e975bf26c7a71a1c0127bb3b06e6e6d"
REFERENCE_ESPHOME_VERSION = "2026.5.0"
REFERENCE_TIMEOUT_SECONDS = 0.25
REFERENCE_SPACING_SECONDS = 0.1


def read_strategy(options) -> str:
    """Reject unknown strategies before constructing a transport or writer."""
    value = options.get(CONF_T300_READ_STRATEGY, T300_READ_STANDARD)
    if type(value) is not str or value not in (
        T300_READ_STANDARD,
        T300_READ_ESPHOME_REFERENCE,
    ):
        raise ValueError("invalid_t300_read_strategy")
    return value
