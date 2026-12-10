"""Keep T300 requests away from the start of each wall-clock minute.

Host-side read journals showed longer API durations clustered around full UTC
minutes. Their time brackets include work outside the SDK's response wait;
successful calls exceeding its timeout do not locate the delay in the host,
gateway or controller. The pause is a proposed mitigation for that correlation,
with physical T300 acceptance still pending.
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
