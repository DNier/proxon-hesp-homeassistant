"""Plan P2 mode and central permissions without inferring any wire commands.

Only a separately qualified transition can supply an order. The production
caller has no such proof yet. Synthetic cases exercise the handover between
single-setting transactions without extending the transmitter's allowlist.
"""

from collections.abc import Mapping, Set
from dataclasses import dataclass, replace
from enum import Enum
from typing import NamedTuple

from .bde_window import (
    CONFIRMATION_SECONDS,
    MAX_GAP_MS,
    MAX_LEAD_MS,
    MIN_LEAD_MS,
    MIN_ROTATION_MS,
    READBACK_SECONDS,
    possible_rotation_end,
    reply_close_in_time,
    reply_in_time,
    rotation_in_time,
)
from .decoder import MODES

_FIELDS = ("mode", "ptc", "cooling")
_SECOND = 1_000_000_000
PANEL_MAX_AGE_SECONDS = 30
_MAX_AGE_NS = PANEL_MAX_AGE_SECONDS * _SECOND
# Choices on the reference BDE with cooling installed. An absent question
# tells us nothing about the previous or next stored value.
_MENU = {
    "comfort": ("ptc", "cooling"),
    "eco_winter": ("ptc",),
    "eco_summer": ("cooling",),
    "stove": ("ptc",),
    "off": (),
}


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

    def menu_choices(self) -> dict[str, bool | None]:
        """Omit inapplicable questions. Keep unknown choices distinct from No."""
        return {key: getattr(self, key) for key in _MENU[self.mode]}


@dataclass(frozen=True)
class ModeCase:
    """One verified direction, starting combination and explicit user choice."""

    before: PanelSettings
    after: PanelSettings
    specified: frozenset[str]


class PtcFirst(Enum):
    """Separately reviewed order closing the PTC check before the next 02D9."""

    THEN_MODE = "mode"
    THEN_COOLING = "cooling"


class ModeStep(NamedTuple):
    """Reservation for one specific setting attempt, local to this operation."""

    field: str
    value: str | bool


@dataclass(frozen=True, slots=True)
class PanelInstant:
    """Monotonic receipt time within one connection, not a gateway address."""

    connection: str
    ns: int

    def __post_init__(self):
        if (
            type(self.connection) is not str
            or not self.connection
            or type(self.ns) is not int
            or self.ns < 0
        ):
            raise ValueError("Invalid panel timestamp")


@dataclass(frozen=True, slots=True)
class PanelReading:
    """One independently witnessed panel value, dated at acquisition.

    The source is the displayed mode or a verified stored choice. A cyclic
    operating flag, a hidden question, a request or its ACK has no such role.
    No live adapter currently supplies these witnesses.
    """

    source: str
    value: str | bool
    at: PanelInstant


@dataclass(frozen=True, slots=True)
class PtcBaseline(PanelReading):
    """A two-word observation tied to one trigger and its operating context."""

    trigger: PanelInstant
    mode: str
    cooling_report: bool


@dataclass(frozen=True, slots=True)
class PanelSequence:
    """Four reviewed rotations, without any part of the next trigger."""

    starts: tuple[PanelInstant, ...]
    control: PanelInstant
    closed: PanelInstant
    capture_id: bytes


@dataclass(frozen=True, slots=True)
class PanelSnapshot:
    """Individual witnesses for all three settings, including omitted ones."""

    mode: PanelReading
    ptc: PanelReading
    cooling: PanelReading
    # A received value remains useful for confirmation even if the following
    # trigger is unsuitable for a new attempt. Never carry the slot forward.
    window_at: PanelInstant | None = None
    sequence: PanelSequence | None = None

    def packet_times_match(self, connection: str) -> bool:
        """A four-read comparison occupies four distinct, consecutive slots."""
        seq = self.sequence
        if (
            type(self.mode) is not PanelReading
            or type(self.cooling) is not PanelReading
            or type(self.ptc) not in (PanelReading, PtcBaseline)
            or type(seq) is not PanelSequence
            or type(seq.capture_id) is not bytes
            or len(seq.capture_id) != 32
            or type(seq.starts) is not tuple
            or len(seq.starts) != 4
            or type(seq.closed) is not PanelInstant
            or seq.closed.connection != connection
        ):
            return False
        replies = self.mode.at, self.cooling.at, self.ptc.at, seq.control
        previous = None
        for start, reply in zip(seq.starts, replies, strict=True):
            if (
                type(start) is not PanelInstant
                or type(reply) is not PanelInstant
                or start.connection != connection
                or reply.connection != connection
                or not reply_in_time(reply.ns - start.ns)
                or (previous is not None and not rotation_in_time(start.ns - previous))
            ):
                return False
            previous = start.ns
        return possible_rotation_end(seq.closed.ns - seq.starts[-1].ns)

    def _readings(
        self,
        expected: PanelSettings,
        now: PanelInstant,
        previous: PanelSnapshot | None,
        after_ns: int | None,
    ) -> dict[str, PanelReading]:
        """Only independent, fresh witnesses can establish an intervention."""
        readings = {}
        for field, source in (
            ("mode", "display_mode"),
            ("ptc", "stored_ptc"),
            ("cooling", "stored_cooling"),
        ):
            item = getattr(self, field)
            if type(item) is PtcBaseline:
                # The cyclic context can veto an incompatible snapshot, but
                # never supplies either of the other two required witnesses.
                if (
                    field != "ptc"
                    or type(item.trigger) is not PanelInstant
                    or item.trigger != now
                    or item.mode != expected.mode
                    or item.cooling_report is not expected.cooling
                ):
                    continue
            elif type(item) is not PanelReading:
                continue
            if (
                type(item.source) is not str
                or item.source != source
                or type(item.value) is not (str if field == "mode" else bool)
                or (field == "mode" and item.value not in MODES.values())
                or type(item.at) is not PanelInstant
                or item.at.connection != now.connection
                or not 0 <= now.ns - item.at.ns < _MAX_AGE_NS
                or (after_ns is None and item.at.ns == now.ns)
                or (after_ns is not None and item.at.ns <= after_ns)
                or (
                    previous is not None and item.at.ns < getattr(previous, field).at.ns
                )
            ):
                continue
            readings[field] = item
        return readings

    def check(
        self,
        expected: PanelSettings,
        now: PanelInstant,
        *,
        previous: PanelSnapshot | None = None,
        after_ns: int | None = None,
        pending_baseline: PanelSettings | None = None,
        pending_until_ns: int | None = None,
    ) -> tuple[str | None, PanelSettings | None]:
        """Check evidence before dispatch or after this step took effect.

        A prior confirmed snapshot may be reused at the next trigger while
        fresh. Its individual timestamps cannot move backwards. For a final
        check every witness must be newer than the change under review.
        """
        readings = self._readings(expected, now, previous, after_ns)
        values = {key: item.value for key, item in readings.items()}
        # An independently observed intervention matters even when another
        # field is missing. Do not retain an invented value for that field.
        if any(
            value != getattr(expected, key)
            and (
                pending_baseline is None
                or value != getattr(pending_baseline, key)
                or (
                    pending_until_ns is not None
                    and readings[key].at.ns > pending_until_ns
                )
            )
            for key, value in values.items()
        ):
            actual = PanelSettings(**values) if "mode" in values else None
            return "panel_change", actual
        if len(values) < len(_FIELDS) or any(
            value != getattr(expected, key) for key, value in values.items()
        ):
            return "missing", None
        return None, expected


@dataclass(frozen=True, slots=True)
class SettingReadback:
    """Reviewed single-value transaction. No wire mapping or control rights.

    All timestamps are monotonic within trigger.connection. The caller must
    verify the ACK, complete cyclic context, direct reply and closing frame.
    Record every intervening cycle start. This offline check requires an
    unbroken reference cadence even if an individual receiver can recover.
    Cooling and unqualified mode choices are synthetic test cases only.
    """

    trigger: PanelInstant
    field: str
    value: str | bool
    ack_ns: int
    ack_closed_ns: int
    converged_ns: int
    intermediate_ns: tuple[int, ...]
    read_start_ns: int
    direct_ns: int
    closed_ns: int

    def value_for(
        self, trigger: PanelInstant, now: PanelInstant, field: str
    ) -> str | bool | None:
        if (
            type(self.trigger) is not PanelInstant
            or self.trigger != trigger
            or now.connection != trigger.connection
            or field not in ("mode", "cooling")
            or self.field != field
            or type(self.value) is not (str if field == "mode" else bool)
            or (field == "mode" and self.value not in MODES.values())
        ):
            return None
        if (
            type(self.ack_ns) is not int
            or type(self.ack_closed_ns) is not int
            or not reply_in_time(self.ack_ns - trigger.ns)
            or not reply_close_in_time(
                self.ack_closed_ns - trigger.ns, self.ack_closed_ns - self.ack_ns
            )
            or type(self.converged_ns) is not int
            or type(self.intermediate_ns) is not tuple
            or len(self.intermediate_ns) >= READBACK_SECONDS * 1000 // MIN_ROTATION_MS
            or type(self.read_start_ns) is not int
            or type(self.direct_ns) is not int
            or type(self.closed_ns) is not int
            or not self.ack_closed_ns < self.converged_ns < self.read_start_ns
            or self.converged_ns - trigger.ns > CONFIRMATION_SECONDS * _SECOND
            or not reply_in_time(self.direct_ns - self.read_start_ns)
            or not reply_close_in_time(
                self.closed_ns - self.read_start_ns, self.closed_ns - self.direct_ns
            )
            or self.closed_ns > now.ns
            or now.ns - trigger.ns > READBACK_SECONDS * _SECOND
            or now.ns - self.direct_ns >= _MAX_AGE_NS
        ):
            return None
        previous = trigger.ns
        for start in (*self.intermediate_ns, self.read_start_ns):
            if type(start) is not int or not rotation_in_time(start - previous):
                return None
            previous = start
        return self.value


@dataclass(frozen=True, slots=True)
class PtcReadback:
    """Result of reviewing a SET rotation and its two separate direct reads."""

    trigger: PanelInstant
    mode: str
    primary: bool
    control: bool
    primary_start_ns: int
    primary_ns: int
    control_start_ns: int
    control_ns: int
    closed_ns: int
    cooling_report: bool | None

    def value_for(
        self,
        trigger: PanelInstant | None,
        now: PanelInstant | None,
        expected: PanelSettings,
    ) -> bool | None:
        # A periodic cooling report can veto a mismatch. It must never fill in
        # a missing panel setting. The separate final snapshot remains required.
        if (
            type(trigger) is not PanelInstant
            or self.trigger != trigger
            or type(now) is not PanelInstant
            or now.connection != trigger.connection
            or self.mode != expected.mode
            or type(self.primary) is not bool
            or self.control is not self.primary
        ):
            return None
        if (
            self.cooling_report is not None
            and self.cooling_report is not expected.cooling
        ):
            return None
        previous = trigger.ns
        for start, at in (
            (self.primary_start_ns, self.primary_ns),
            (self.control_start_ns, self.control_ns),
        ):
            if (
                type(start) is not int
                or type(at) is not int
                or not rotation_in_time(start - previous)
                or not reply_in_time(at - start)
            ):
                return None
            previous = start
        if (
            type(self.closed_ns) is not int
            or not possible_rotation_end(self.closed_ns - self.control_start_ns)
            or self.closed_ns > now.ns
            or now.ns - self.primary_ns >= _MAX_AGE_NS
        ):
            return None
        return self.primary


class PtcTrial(NamedTuple):
    """One offline review. Never splice the preflight and final observations."""

    before: PanelSnapshot
    change: PtcReadback
    after: PanelSnapshot

    def at_close(
        self,
        before: PanelSnapshot | None,
        panel: PanelSnapshot | None,
        received: PanelInstant,
    ) -> PtcReadback | None:
        """Only the final request can close this variant, never a later 02D9."""
        read = self.change
        if (
            self.before != before
            or type(panel) is not PanelSnapshot
            or panel != self.after
            or type(panel.ptc) is not PanelReading
            or panel.window_at is not None
            or type(read) is not PtcReadback
            or read.cooling_report is not True
            or type(read.control_start_ns) is not int
            or type(read.closed_ns) is not int
            or not panel.packet_times_match(received.connection)
            or panel.sequence.closed != received
        ):
            return None
        start = panel.sequence.starts[0].ns
        if not rotation_in_time(start - read.control_start_ns):
            return None
        return read if 0 < start - read.closed_ns <= MAX_GAP_MS * 1_000_000 else None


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
    verified: Mapping[ModeCase, tuple[str, ...] | PtcFirst],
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
    unavailable = tuple(
        key
        for key in ("ptc", "cooling")
        if key in requested and key not in _MENU[after.mode]
    )
    if unavailable:
        # Even an unchanged explicit False would misrepresent this menu.
        raise ModeRejected("not_applicable", unavailable)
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
    early_close = type(order) is PtcFirst
    if early_close:
        if before.mode != "comfort" or before.cooling is not True:
            raise ModeRejected("ptc_context", changed)
        order = ("ptc", order.value)
    # A qualified case cannot insert a reset, repeat a step or touch an
    # omitted permission, even if a future qualification table is incorrect.
    if (
        type(order) is not tuple
        or len(order) != len(changed)
        or any(type(key) is not str for key in order)
        or set(order) != set(changed)
    ):
        raise ModeRejected("invalid_order", changed)
    # A permission newly exposed by the target cannot be set in advance.
    # Reject the entire plan before the first reservation, never reorder it.
    mode = before.mode
    for key in order:
        if key == "mode":
            mode = after.mode
        elif key not in _MENU[mode]:
            raise ModeRejected("invalid_order", changed)
    return ModeChange(case, order, early_close=early_close)


class ModeChange:
    """One operation, advanced only after each independent confirmation."""

    def __init__(
        self, case: ModeCase, order: tuple[str, ...], *, early_close: bool = False
    ) -> None:
        self.case = case
        self._order = order
        self._early_close = early_close
        self._expected = case.before
        self._done = 0
        self._reserved: ModeStep | None = None
        self._attempted = False
        self._trigger: PanelInstant | None = None
        self._confirmed_at: PanelInstant | None = None
        self._last_panel: PanelSnapshot | None = None
        self._last_read: PtcReadback | SettingReadback | None = None
        self._expires_ns = 0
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

    def _continuous_handover(
        self, trigger: PanelInstant, intervening: tuple[PanelInstant, ...]
    ) -> bool:
        """Check each observed 02D9 between the previous read and this step."""
        if type(intervening) is not tuple:
            return False
        previous = self._confirmed_at
        if previous is None:
            return not intervening
        if (
            previous.connection != trigger.connection
            or not previous.ns < trigger.ns < self._expires_ns
            or len(intervening) >= PANEL_MAX_AGE_SECONDS * 1000 // MIN_ROTATION_MS
        ):
            return False
        read = self._last_read
        if isinstance(read, PtcReadback):
            start = read.control_start_ns
            # Only the PTC comparison includes the very last request of the
            # previous rotation. A skipped opportunity is a receive-only gap.
            following = intervening[0] if intervening else trigger
            if type(following) is not PanelInstant:
                return False
            gap = following.ns - read.closed_ns
            if intervening:
                if not 0 < gap <= MAX_GAP_MS * 1_000_000:
                    return False
            elif not MIN_LEAD_MS * 1_000_000 <= gap <= MAX_LEAD_MS * 1_000_000:
                return False
        elif isinstance(read, SettingReadback):
            start = read.read_start_ns
        else:
            return False
        for item in (*intervening, trigger):
            if (
                type(item) is not PanelInstant
                or item.connection != trigger.connection
                or not rotation_in_time(item.ns - start)
            ):
                return False
            start = item.ns
        return True

    def mark_attempted(
        self,
        step: ModeStep,
        current: PanelSettings | None,
        rights: Set[str],
        *,
        trigger: PanelInstant | None = None,
        panel: PanelSnapshot | None = None,
        intervening: tuple[PanelInstant, ...] = (),
    ) -> bool:
        """Check the offline plan. Live dispatch would still need both HA clocks."""
        # A delayed callback from another operation can carry identical values.
        if (
            self.reason is not None
            or self._reserved is None
            or step is not self._reserved
            or self._attempted
        ):
            return False
        # A new connection invalidates the plan even if the screen looks
        # identical. Reviewing a reply later cannot extend its lifetime.
        if (
            type(trigger) is not PanelInstant
            or type(panel) is not PanelSnapshot
            or not self._continuous_handover(trigger, intervening)
        ):
            self.observe(current, rights)
            self.abort("missing", current)
            return False
        # A fresh intervention wins even if ordinary feedback or a right
        # disappeared. The panel cannot replace either missing prerequisite.
        reason, actual = panel.check(self._expected, trigger, previous=self._last_panel)
        if reason == "panel_change":
            self.abort(reason, actual)
            return False
        self.observe(current, rights)
        if reason:
            self.abort(reason, current)
        if type(panel.window_at) is not PanelInstant or panel.window_at != trigger:
            self.abort("window", current)
        if self.reason is not None:
            return False
        packet = type(panel.ptc) is PtcBaseline
        if self._early_close and not packet:
            self.abort("missing", current)
        if packet and (self._done or self._early_close):
            if not self._panel_slot(panel, trigger, intervening):
                self.abort("missing", current)
        remaining = self._order[self._done :]
        if packet and "ptc" in remaining[1:]:
            # A different mode or cooling choice would leave the only
            # reviewed packet context before the PTC step could start.
            self.abort("ptc_context", current)
        if packet and "ptc" in remaining[:-1] and not self._early_close:
            # The serial PTC procedure uses 028F, four further
            # panel reads and a closing trigger after the first 023F readback.
            # The next independent slot is seven rotations from that read's
            # trigger, already outside the 30 s limit even at 4.75 s/rotation.
            # Reject the entire remainder before performing a partial change.
            self.abort("ptc_follow_up", current)
        if self.reason is not None:
            return False
        self._last_panel = panel
        self._trigger = trigger
        # Until this boundary the old state was the only permissible observation.
        self._expected = replace(self._expected, **{step.field: step.value})
        self._attempted = True
        return True

    def _panel_slot(
        self,
        panel: PanelSnapshot,
        trigger: PanelInstant,
        intervening: tuple[PanelInstant, ...],
    ) -> bool:
        seq = panel.sequence
        if (
            not panel.packet_times_match(trigger.connection)
            or not rotation_in_time(trigger.ns - seq.starts[-1].ns)
            or not MIN_LEAD_MS * 1_000_000
            <= trigger.ns - seq.closed.ns
            <= MAX_LEAD_MS * 1_000_000
        ):
            return False
        if not self._done:
            return True
        if intervening[-4:] != seq.starts:
            return False
        if not self._early_close:
            return True
        # Recheck the same observations against the actual new trigger.
        # A later set of four reads must not replace the first confirmation.
        previous = self._last_panel
        return (
            previous is not None
            and seq == previous.sequence
            and panel.mode == previous.mode
            and panel.cooling == previous.cooling
            and panel.ptc.at == previous.ptc.at
            and panel.ptc.value is previous.ptc.value
        )

    def _check_panel(
        self,
        panel: PanelSnapshot | None,
        now: PanelInstant,
        *,
        after_ns: int | None = None,
    ) -> bool:
        if type(panel) is not PanelSnapshot:
            self.abort("missing", self.observed)
            return False
        reason, actual = panel.check(
            self._expected, now, previous=self._last_panel, after_ns=after_ns
        )
        if reason:
            self.abort(reason, actual if reason == "panel_change" else self.observed)
            return False
        self._last_panel = panel
        return True

    def confirm_step(
        self,
        step: ModeStep,
        *,
        field: str,
        acknowledged: bool,
        readback: SettingReadback | PtcReadback | PtcTrial | None,
        observed: PanelSettings | None,
        rights: Set[str],
        received: PanelInstant | None = None,
        panel: PanelSnapshot | None = None,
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
        trigger = self._trigger
        # A reviewed direct target dates the end of the possible delayed
        # baseline. An ACK alone or the first PTC word cannot do that.
        value = None
        target_at_ns = None
        if (
            acknowledged is True
            and field == step.field
            and trigger is not None
            and type(received) is PanelInstant
            and received.connection == trigger.connection
            and received.ns > trigger.ns
        ):
            if self._early_close and field == "ptc":
                readback = (
                    readback.at_close(self._last_panel, panel, received)
                    if type(readback) is PtcTrial
                    else None
                )
            if field == "ptc" and type(readback) is PtcReadback:
                value = readback.value_for(trigger, received, self._expected)
                first = readback.primary_ns
                after_ns = readback.control_ns
                if value == step.value:
                    target_at_ns = readback.control_ns
            elif field != "ptc" and type(readback) is SettingReadback:
                value = readback.value_for(trigger, received, field)
                first = readback.direct_ns
                after_ns = readback.converged_ns
                if value == step.value:
                    target_at_ns = readback.direct_ns
        # A fresh intervention on another setting still takes precedence if
        # the ACK or the ordinary echo is missing. Until a new value appears,
        # a delayed observation of the previous choice can be inconclusive.
        if (
            trigger is not None
            and type(panel) is PanelSnapshot
            and type(received) is PanelInstant
            and received.connection == trigger.connection
        ):
            reason, actual = panel.check(
                self._expected,
                received,
                previous=self._last_panel,
                after_ns=trigger.ns,
                pending_baseline=self.observed,
                pending_until_ns=target_at_ns,
            )
            if reason == "panel_change":
                self.abort(reason, actual)
                return
        # A final snapshot may be the first indication of a conflicting
        # panel change or of revoked rights. Check it even if the ACK was
        # lost. As for interim echoes, an unchanged baseline can just be late.
        self.observe(observed, rights)
        if self.reason is not None:
            return
        if field != self._order[self._done]:
            self.abort("wrong_readback", observed)
            return
        if value is None:
            self.abort("missing", observed)
        elif value != step.value:
            # If everything still shows the starting choice, we have no
            # proof of either an effect or an intervening user action.
            changed = value != getattr(observed, step.field)
            if not changed and type(panel) is PanelSnapshot:
                # The reverse order is also possible. Only an independent
                # target before the first direct word proves a return here.
                witness = panel._readings(
                    self._expected, received, self._last_panel, trigger.ns
                ).get(step.field)
                changed = (
                    witness is not None
                    and witness.value == step.value
                    and witness.at.ns < first
                )
            self.abort("panel_change" if changed else "missing", observed)
        elif observed != self._expected:
            # A return from target to baseline was already caught by observe().
            # Without that transition the old snapshot may simply be late.
            self.abort("missing", observed)
        elif self._check_panel(panel, received, after_ns=after_ns):
            self._reserved = None
            self._attempted = False
            self._trigger = None
            self._confirmed_at = received
            self._last_read = readback
            # A later mode reply cannot refresh an earlier permission.
            expiry = first + _MAX_AGE_NS
            self._expires_ns = min(self._expires_ns, expiry) if self._done else expiry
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
