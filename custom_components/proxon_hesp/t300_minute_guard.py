"""Keep T300 requests away from the start of each wall-clock minute.

Host-side read journals showed that 78 % of requests starting in second :00
(UTC) took longer than 250 ms, against 0.2 % in every other second. Responses
that exceeded the configured timeout were still accepted, so the delay was in
the Home Assistant host, not in the controller. Waiting is cheaper than a
timeout that closes the strict connection.
"""

from datetime import datetime

# A request never starts at or after second 57 or before second 3.
GUARD_START_SECOND = 57.0
GUARD_END_SECOND = 3.0


def minute_edge_delay(now: datetime) -> float:
    """Return the seconds to wait before a request may start at ``now``."""
    second = now.second + now.microsecond / 1_000_000
    if second >= GUARD_START_SECOND:
        return 60.0 - second + GUARD_END_SECOND
    if second < GUARD_END_SECOND:
        return GUARD_END_SECOND - second
    return 0.0
