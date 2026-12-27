"""Plan P2 mode and central permissions without inferring any wire commands.

Only a separately qualified transition can supply an order. The production
caller has no such proof yet. Synthetic cases exercise the handover between
single-setting transactions without extending the transmitter's allowlist.
"""

from collections.abc import Mapping, Set
from dataclasses import dataclass, replace
from typing import NamedTuple

from .decoder import MODES

_FIELDS = ("mode", "ptc", "cooling")


@dataclass(frozen=True)
class PanelSettings:
    """Stored panel options. Unknown is distinct from an explicit False."""

    mode: str
    ptc: bool | None = None
    cooling: bool | None = None

    def __post_init__(self):
        if type(self.mode) is not str or self.mode not in MODES.values():
            raise ValueError("Unsupported operating mode")
        for value in (self.ptc, self.cooling):
            if value is not None and type(value) is not bool:
                raise ValueError("Expected a stored panel permission")


@dataclass(frozen=True)
class ModeCase:
    """One verified direction, starting combination and explicit user choice."""

    before: PanelSettings
    after: PanelSettings
    specified: frozenset[str]


class ModeStep(NamedTuple):
    """Reservation for one specific setting attempt, local to this operation."""

    field: str
    value: str | bool


class ModeRejected(ValueError):
    def __init__(self, reason: str, fields: tuple[str, ...]) -> None:
        super().__init__(reason)
        self.reason = reason
        self.fields = fields


def _feedback_error(
    current: PanelSettings | None, *allowed: PanelSettings
) -> str | None:
    """Missing feedback still vetoes the step, but does not prove intervention."""
    if current is None:
        return "missing"
    if current in allowed:
        return None
    for state in allowed:
        if (
            current.mode == state.mode
            and current.ptc in (None, state.ptc)
            and current.cooling in (None, state.cooling)
        ):
            return "missing"
    return "panel_change"


def plan_change(
    before: PanelSettings,
    requested: Mapping[str, str | bool],
    rights: Set[str],
    *,
    verified: Mapping[ModeCase, tuple[str, ...]],
) -> ModeChange:
    """Preflight every field, including later steps, before the first request."""
    if (
        not isinstance(requested, Mapping)
        or not requested
        or any(
            type(k) is not str
            or k not in _FIELDS
            or type(v) is not (str if k == "mode" else bool)
            for k, v in requested.items()
        )
    ):
        raise ModeRejected("invalid", ())
    try:
        after = replace(before, **requested)
    except ValueError as exc:
        raise ModeRejected("invalid", ()) from exc
    case = ModeCase(before, after, frozenset(requested))
    if not isinstance(rights, Set):
        raise ModeRejected("permission", tuple(requested))
    denied = tuple(k for k in _FIELDS if k in requested and k not in rights)
    if denied:
        raise ModeRejected("permission", denied)
    changed = tuple(k for k in _FIELDS if getattr(before, k) != getattr(after, k))
    if not changed:
        return ModeChange(case, ())
    unknown = tuple(k for k in ("ptc", "cooling") if getattr(before, k) is None)
    if unknown:
        raise ModeRejected("unknown_permissions", unknown)
    order = verified.get(case)
    if order is None:
        omitted = tuple(k for k in ("ptc", "cooling") if k not in requested)
        if "mode" in changed and omitted:
            raise ModeRejected("preservation", omitted)
        raise ModeRejected("unverified", changed)
    # A qualified case cannot insert a reset, repeat a step or touch an
    # omitted permission, even if a future qualification table is incorrect.
    if (
        type(order) is not tuple
        or len(order) != len(changed)
        or any(type(key) is not str for key in order)
        or set(order) != set(changed)
    ):
        raise ModeRejected("invalid_order", changed)
    return ModeChange(case, order)


class ModeChange:
    """One operation, advanced only after each independent confirmation."""

    def __init__(self, case: ModeCase, order: tuple[str, ...]) -> None:
        self.case = case
        self._order = order
        self._expected = case.before
        self._done = 0
        self._reserved: ModeStep | None = None
        self._attempted = False
        self.reason: str | None = None
        self.observed = case.before

    @property
    def complete(self) -> bool:
        return self._done == len(self._order)

    def observe(self, current: PanelSettings | None, rights: Set[str]) -> None:
        """Check each fresh panel snapshot, including while awaiting an echo.

        A delayed echo may still show the previous value. Once the requested
        change is visible, a return to the previous value is an intervention.
        No observation alone can confirm an operation.
        """
        if self.reason is not None or self.complete:
            return
        if reason := _feedback_error(current, self.observed, self._expected):
            self.abort(reason, current)
        elif not isinstance(rights, Set) or not self.case.specified <= rights:
            self.abort("permission", current)
        else:
            self.observed = current

    def begin_step(
        self, current: PanelSettings | None, rights: Set[str]
    ) -> ModeStep | None:
        """Reserve the next change. Even a matching change at the panel vetoes it."""
        self.observe(current, rights)
        if self.reason is not None or self.complete or self._reserved is not None:
            return None
        field = self._order[self._done]
        self._reserved = ModeStep(field, getattr(self.case.after, field))
        return self._reserved

    def mark_attempted(
        self, step: ModeStep, current: PanelSettings | None, rights: Set[str]
    ) -> bool:
        """Recheck at dispatch. Only True permits one immediate SET without yielding."""
        # A delayed callback from another operation can carry identical values.
        if self._reserved is None or step is not self._reserved or self._attempted:
            return False
        self.observe(current, rights)
        if self.reason is not None:
            return False
        # Until this boundary the old state was the only permissible observation.
        self._expected = replace(self._expected, **{step.field: step.value})
        self._attempted = True
        return True

    def confirm_step(
        self,
        step: ModeStep,
        *,
        field: str,
        acknowledged: bool,
        readback: str | bool | None,
        observed: PanelSettings | None,
    ) -> None:
        """Close a step on its final result, never on a provisional echo."""
        if (
            self.reason is not None
            or self._reserved is None
            or step is not self._reserved
        ):
            return
        if not self._attempted:
            self.abort("premature_confirmation", observed)
            return
        if field != self._order[self._done]:
            self.abort("wrong_readback", observed)
            return
        expected = getattr(self._expected, field)
        if acknowledged is not True or observed is None or readback is None:
            self.abort("missing", observed)
        elif type(readback) is not type(expected) or readback != expected:
            self.abort("panel_change", observed)
        elif reason := _feedback_error(observed, self._expected):
            self.abort(reason, observed)
        else:
            self.observed = observed
            self._reserved = None
            self._attempted = False
            self._done += 1

    def abort(self, reason: str, observed: PanelSettings | None) -> None:
        """Preserve the device result. Never compensate or resume."""
        if not self.complete and self.reason is None:
            self.observed = observed
            self.reason = reason

    def result(self) -> dict:
        split = self._done + int(self._attempted)
        return {
            "confirmed": list(self._order[: self._done]),
            "uncertain": list(self._order[self._done : split]),
            "unsent": list(self._order[split:]),
            "reason": self.reason,
        }
