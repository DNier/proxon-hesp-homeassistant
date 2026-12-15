"""Pinned reference read requests, independent of upstream entity labels.

Derived from the public register configuration at steuerlexi commit 074af63
and execution of ESPHome 2026.5.0's original range builder. No ESPHome runtime
code is included. This is a read strategy within the existing T300 identity.
"""

from .const import (
    CONF_T300_READ_STRATEGY,
    T300_BLOCK_STRATEGIES,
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
# Separate manual diagnostics only. Direct I47..I56 meanings remain unverified.
CLOCK_SNAPSHOT = (3, 200, 7)
COUNTER_SNAPSHOT = (4, 47, 10)
# Journals showed longer host-side API durations near full UTC minutes, not
# wire timings or a localized cause. API duration includes work outside the
# SDK's response wait. This timeout and the slow-call threshold are separate.
REFERENCE_TIMEOUT_SECONDS = 2.0
REFERENCE_SLOW_RESPONSE_SECONDS = 0.25
REFERENCE_SPACING_SECONDS = 0.1
# Isolated journal timeouts were followed by successful API reads; this does
# not prove uninterrupted controller health. Consecutive failed cycles latch
# the stop. Physical acceptance of this policy remains pending.
REFERENCE_STOP_AFTER_FAILED_CYCLES = 3


def read_strategy(options) -> str:
    """Reject unknown strategies before constructing a transport or writer."""
    value = options.get(CONF_T300_READ_STRATEGY, T300_READ_STANDARD)
    if type(value) is not str or value not in (
        T300_READ_STANDARD,
        *T300_BLOCK_STRATEGIES,
    ):
        raise ValueError("invalid_t300_read_strategy")
    return value
