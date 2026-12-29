"""Bounded P2 observations. No requests, predictions or control feedback loop."""

from collections.abc import Callable
from typing import NamedTuple

from .bde_display import MAX_SOURCE_AGE
from .const import STALE_SECONDS
from .hesp.decoder import BDE_FAN_POINTS, BDE_MODE_KEY, ECO_MODES, Reading

_ECO = BDE_FAN_POINTS[0x0196]
_REQUEST = "fan_level"
_CONTROLLER = "controller_fan_level"
_MODE = "operating_mode"
_FLAGS = "intensive_ventilation"


class _Sample(NamedTuple):
    value: object
    received_at: float
    expires_at: float

    def valid(self, now: float) -> bool:
        return self.received_at <= now < self.expires_at


class FanObservation:
    """Track independent inputs in wire order, including rejected values."""

    def __init__(self, invalidate_choice: Callable[[], None] | None = None) -> None:
        self._invalidate_choice = invalidate_choice
        self._inputs: dict[str, _Sample] = {}
        self._eco_veto: _Sample | None = None
        self._last_receipt: float | None = None
        self._request_since_flags: int | None = None

    def reset(self) -> None:
        self._inputs.clear()
        self._eco_veto = None
        self._last_receipt = None
        self._request_since_flags = None

    @property
    def expires_at(self) -> float | None:
        return min((s.expires_at for s in self._inputs.values()), default=None)

    def expire(self, now: float) -> bool:
        if self._eco_veto is not None:
            if now < self._eco_veto.received_at:
                # A clock reversal cannot make the old choice authoritative
                # again when the clock catches up.
                self._eco_veto = _Sample(None, now, now + STALE_SECONDS)
            elif now >= self._eco_veto.expires_at:
                self._eco_veto = None
        stale = [k for k, sample in self._inputs.items() if not sample.valid(now)]
        if _MODE in stale:
            # A missing mode invalidates the display, not a recent objection.
            self._inputs.clear()
        else:
            for key in stale:
                del self._inputs[key]
        return bool(stale)

    def _value(self, key: str, now: float):
        sample = self._inputs.get(key)
        return sample.value if sample and sample.valid(now) else None

    def _reject_choice(self, now: float, *, veto: bool) -> None:
        self._inputs.pop(_ECO, None)
        if veto:
            self._eco_veto = _Sample(None, now, now + STALE_SECONDS)
        if self._invalidate_choice is not None:
            self._invalidate_choice()

    def observe(
        self,
        source: str,
        readings: list[Reading],
        received_at: float | None,
        *,
        processed_at: float | None = None,
        delivery_at: float | None = None,
    ) -> bool:
        if source not in (_MODE, _REQUEST, _CONTROLLER, _ECO, BDE_MODE_KEY, _FLAGS):
            return False
        now = processed_at if processed_at is not None else received_at
        if now is None:
            self._inputs.clear()
            return True
        changed = self.expire(now)
        # A reversal can be hidden by time spent in the HA queue. Keep wire
        # order even for rejected payloads, never timestamp a veto as a receipt.
        # A split or damaged 0196 still bounds later deliveries. Never use
        # that bound to date the answer or extend the stored level's life.
        stamp = delivery_at if received_at is None and source == _ECO else received_at
        if stamp is not None and stamp <= now:
            if self._last_receipt is not None and stamp < self._last_receipt:
                received_at = None
            else:
                self._last_receipt = stamp
        # A queued or fragmented report cannot gain a new lifetime when HA
        # resumes. Invalidate only the affected input and its dependents.
        lifetime = STALE_SECONDS if source == _ECO else MAX_SOURCE_AGE
        if received_at is None or not received_at <= now < received_at + lifetime:
            if source == _FLAGS:
                return changed
            if source in (_MODE, BDE_MODE_KEY):
                self._inputs.clear()
                return True
            if source == _ECO:
                # Ambiguous timing can only veto an action, never confirm one.
                self._reject_choice(
                    now, veto=received_at is None or not received_at <= now
                )
                return True
            self._inputs.pop(source, None)
            if source == _REQUEST:
                self._inputs.pop(_ECO, None)
            return True
        expires_at = received_at + lifetime
        value = next((r.value for r in readings if r.key == source), None)
        if source == _FLAGS:
            # Only a dated, decoded 01F8 can delimit regular requests.
            if type(value) is bool:
                self._request_since_flags = None
            return changed
        mode = self._value(_MODE, now)
        if (
            source in (_MODE, BDE_MODE_KEY)
            and value is not None
            and (value not in ECO_MODES or (mode is not None and mode != value))
        ):
            self._eco_veto = None
        if source == BDE_MODE_KEY:
            # A contrary reply interrupts this mode. Only regular 020A can
            # establish a new context, including within the same TCP batch.
            if mode is not None and value != mode:
                self._inputs.clear()
                return True
            return changed
        if source == _ECO:
            # A first or changed demand cannot disprove a direct 0196.
            # A reply before the first mode can only veto, never qualify.
            if mode is not None and mode not in ECO_MODES:
                return changed
            self._eco_veto = _Sample(value, received_at, expires_at)
            if mode is None:
                return changed
            self._inputs[_ECO] = self._eco_veto
            return True
        if source == _MODE and value != mode:
            self._inputs.clear()
            self._request_since_flags = None
        elif source != _MODE and mode is None:
            return changed
        if source == _REQUEST:
            previous = self._value(_REQUEST, now)
            selection = self._value(_ECO, now)
            # Expiring the comparison does not start a new 01F8 cycle.
            # Keep the last demand only as a veto, never as positive evidence.
            if selection is not None:
                if value is not None and value == self._request_since_flags:
                    self._reject_choice(now, veto=True)
                    changed = True
                elif value != selection and (value is None or value != previous):
                    # Allow a changed demand to catch up with a just-read choice.
                    self._inputs.pop(_ECO)
                    changed = True
            self._request_since_flags = value
        if source == _CONTROLLER:
            # Bind to this exact report, even when it could not be decoded.
            word = next((r.value for r in readings if r.key == "raw_0208"), None)
            value = (word, value) if word is not None else None
        if value is None:
            return self._inputs.pop(source, None) is not None or changed
        self._inputs[source] = _Sample(value, received_at, expires_at)
        return changed

    def mode(self, now: float) -> str | None:
        return self._value(_MODE, now)

    def selection(self, now: float) -> int | None:
        if self.mode(now) in ECO_MODES:
            return self._value(_ECO, now)
        return None

    def conflicts(self, level: int, now: float) -> bool:
        """A missing reply still requires the transaction's direct pre-read."""
        sample = self._eco_veto
        return (
            sample is not None
            and now < sample.expires_at
            and (now < sample.received_at or sample.value != level)
        )

    def comparison(self, now: float, display) -> dict | None:
        mode = self.mode(now)
        requested = self._value(_REQUEST, now)
        report = self._value(_CONTROLLER, now)
        if mode is None or requested is None or report is None:
            return None
        word, controller = report
        if display.uses_fan_level_context(word):
            controller = display.fan_level(now)
        if controller is None:
            return None
        comparison = {
            "status": "matching" if requested == controller else "different",
            "requested_level": requested,
            "controller_level": controller,
        }
        # A fresh 0196 may lead or lag either report. Compare the three
        # observations without changing the existing two-signal state.
        if (stored := self.selection(now)) is not None:
            comparison["stored_level"] = stored
            if stored == requested:
                match = "both" if stored == controller else "request_only"
            else:
                match = "controller_only" if stored == controller else "neither"
            comparison["selection_match"] = match
        return comparison
