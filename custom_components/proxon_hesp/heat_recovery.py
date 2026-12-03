"""Estimate P2 heat recovery from coherent passive measurements."""

from .const import DEFROST_VALVE_BIT, DEFROST_VALVE_WORDS, STALE_SECONDS
from .hesp.decoder import Reading

_KEY_BY_SOURCE = {
    "temperatures": (
        "temperature_extract",
        "temperature_before_evaporator",
        "temperature_after_preheater",
    ),
    "fan_speeds": ("fan_supply_rpm", "fan_extract_rpm"),
    "bypass_status": ("bypass_status",),
    "controller_fan_level": ("raw_0208",),
    "raw_006c": ("raw_006c",),
}
_CONTEXT_WORDS = ("bypass_status", "controller_fan_level", "raw_006c")
_GUARDS = frozenset((*_CONTEXT_WORDS, "fan_speeds"))
_MAX_AGE = dict.fromkeys(_KEY_BY_SOURCE, STALE_SECONDS) | {
    "controller_fan_level": 15.0,
    "raw_006c": 15.0,
}
_SETTLE_SECONDS = 60.0
_MIN_SPEED_RATIO = 0.7
_MIN_LIFT_TENTHS = 30


class HeatRecoveryEstimate:
    """Track complete received frames and a continuous operating context."""

    def __init__(self, *, enabled: bool) -> None:
        self.enabled = enabled
        self._samples: dict[str, tuple[tuple, float]] = {}
        self._steady_since: float | None = None

    def reset(self) -> None:
        """Drop all evidence across connection or configuration changes."""
        self._samples.clear()
        self._steady_since = None

    @property
    def expires_at(self) -> float | None:
        return min(
            (stamp + _MAX_AGE[source] for source, (_, stamp) in self._samples.items()),
            default=None,
        )

    def expire(self, now: float) -> bool:
        """Withdraw expired samples and break interrupted guard continuity."""
        expired = [
            source
            for source, (_, stamp) in self._samples.items()
            if now - stamp > _MAX_AGE[source]
        ]
        for source in expired:
            del self._samples[source]
        if _GUARDS.intersection(expired):
            self._steady_since = None
        return bool(expired)

    def observe(self, source: str, readings: list[Reading], now: float) -> bool:
        """Replace one complete observation, even when validation rejected a field."""
        if not self.enabled or source not in _KEY_BY_SOURCE:
            return False
        expired = self.expire(now)
        previous = self._samples.get(source)
        decoded = {reading.key: reading.value for reading in readings}
        keys = _KEY_BY_SOURCE[source]
        if not all(key in decoded for key in keys):
            self._samples.pop(source, None)
            if source in _GUARDS:
                self._steady_since = None
            return expired or previous is not None

        values = tuple(decoded[key] for key in keys)
        self._samples[source] = (values, now)
        if source in _GUARDS:
            if not self._context_is_clear():
                self._steady_since = None
            elif self._steady_since is None or (
                source in _CONTEXT_WORDS and previous[0] != values
            ):
                self._steady_since = now
        return expired

    def _context_is_clear(self) -> bool:
        if not self._samples.keys() >= _GUARDS:
            return False
        (bypass,), _ = self._samples["bypass_status"]
        (status,), _ = self._samples["controller_fan_level"]
        (valves,), _ = self._samples["raw_006c"]
        fans, _ = self._samples["fan_speeds"]
        if bypass is not False or valves not in DEFROST_VALVE_WORDS:
            return False
        valves_bits = int.from_bytes(bytes.fromhex(valves), "little")
        status_bits = int.from_bytes(bytes.fromhex(status), "little")
        # Unsettled-context vetoes. They do not identify a physical process.
        return (
            not valves_bits & ((1 << DEFROST_VALVE_BIT) | (1 << 8))
            and not status_bits & (1 << 28)
            and 0 < min(fans) >= max(fans) * _MIN_SPEED_RATIO
        )

    def value(self, now: float) -> int | None:
        """Return the exhaust-side temperature ratio for a settled P2 sample."""
        temperatures = self._samples.get("temperatures")
        deadline = self.expires_at
        if (
            not self.enabled
            or temperatures is None
            or deadline is None
            or now > deadline
            or self._steady_since is None
            or now - self._steady_since < _SETTLE_SECONDS
        ):
            return None
        extract_in, extract_out, fresh_in = (
            round(value * 10) for value in temperatures[0]
        )
        lift = extract_in - fresh_in
        if lift < _MIN_LIFT_TENTHS or not fresh_in <= extract_out <= extract_in:
            return None
        return round(100 * (extract_in - extract_out) / lift)
