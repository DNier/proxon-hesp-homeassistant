"""One P2 transaction at a time. Explicit operations take priority over refreshes."""

import asyncio
import struct
import time
from copy import deepcopy
from dataclasses import dataclass
from select import select
from time import time as wall_time

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_UNIT_OF_MEASUREMENT
from homeassistant.core import Context, callback
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .bde_controls import (
    bde_current_value,
    bde_operating_conditions,
    control_entity_key,
    control_group,
    heat_ready,
)
from .bde_journal import BdeJournal, Intent
from .const import (
    BDE_CONTROL_OPTIONS,
    CONF_BDE_AUTO_READ,
    CONF_P2_BINDING,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    DOMAIN,
    PROFILE,
    STALE_SECONDS,
)
from .endpoint import owns_endpoint
from .hesp import bde_preset
from .hesp.bde_feedback import comfort_stage, operating_context
from .hesp.bde_heat import HeatPermission
from .hesp.bde_mode import PanelSettings
from .hesp.bde_recovery import DeliveryRecovery
from .hesp.bde_settings import (
    ModeStream,
    PanelChange,
    target_fan_conflict,
    target_fan_context,
)
from .hesp.bde_timing import PASSIVE_TICK_SECONDS, BdeTiming
from .hesp.bde_transaction import (
    TIMEOUT,
    BdeTransaction,
    BoostPresetRead,
    EcoSelectionRead,
    FeedbackMismatch,
    ModeRead,
    SelectionRead,
)
from .hesp.bde_window import (
    CYCLE_START,
    MAX_LEAD_MS,
    MIN_LEAD_MS,
    SEND_BUDGET,
    P2Sequence,
    is_lead_request,
    mode_lead,
)
from .hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    BDE_MODES,
    BDE_TARGET_KEY,
    ECO_LEVELS,
    ECO_MODES,
    Reading,
)
from .hesp.readiness import BOOST_OBSERVE_SECONDS, OBSERVE_SECONDS, ReadinessProbe
from .hesp.transport import ReadBatch, ReceiptReader, socket_input_pending
from .p2_binding import binding_for, binding_matches

# Keep the original deadline for accepting the trigger. On a low-latency
# gateway, leave a short idle interval for the serial direction change.
_TURNAROUND = 0.004
_MAX_TURNAROUND = 0.006

# These are saved menu choices, not live operating values or write receipts.
_REFRESH_SECONDS = 120
_DISPLAY_SECONDS = 300
_RETRY_SECONDS = 30

# A newer direct reply can contradict a periodic setting. Stored Eco choice
# (0196) has its own guard and is not the requested or the actual fan level.
_PANEL_SETTINGS = {
    BDE_MODE_KEY: "operating_mode",
    BDE_BOOST_KEY: "intensive_ventilation",
    BDE_TARGET_KEY: "target_temperature",
    BDE_FAN_POINTS[0x019D]: "fan_level",
    BDE_FAN_POINTS[0x0192]: "controller_fan_level",
}
_CONTROL_REPORTS = frozenset(_PANEL_SETTINGS.values()) | {
    "raw_006c",
    "raw_051c",
    "fan_controls",
    "room_temperature",
}


def _error(reason: str) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN, translation_key=f"bde_control_{reason}"
    )


@dataclass(frozen=True, slots=True)
class _HandoffStop:
    """Local explanation, independent of the durable command record."""

    operation_id: str
    step: str
    reason: str
    budget: dict | None


@dataclass(frozen=True, slots=True)
class _Refusal:
    """Unsent request, independent of the last journalled operation."""

    key: str
    mode_details: dict | None = None
    panel_conflict: str | None = None

    @property
    def reason(self) -> str:
        if self.panel_conflict:
            return self.panel_conflict
        return "mode_preservation" if self.mode_details else "eco_unknown"


class P2EntryRevision:
    """Keep the original immutable HA mappings throughout one operation.

    Update listeners can run after several edits. A revoked permission
    restored to its former value must never revive an older operation.
    """

    def __init__(self, entry) -> None:
        self._data = entry.data
        self._options = entry.options

    def matches(self, entry) -> bool:
        return (
            entry is not None
            and entry.data is self._data
            and entry.options is self._options
        )


class _ControlRevision(P2EntryRevision):
    """Tie both the command and its single-use receipt to one enabled control."""

    def __init__(self, hass, entry, key: str) -> None:
        super().__init__(entry)
        domain = {
            "boost": "switch",
            "ptc": "switch",
            "cooling": "switch",
            "duration": "number",
            "target": "number",
            "mode": "select",
            "eco_level": "select",
        }[key]
        self._registry = er.async_get(hass)
        entity_id = self._registry.async_get_entity_id(
            domain, DOMAIN, f"{entry.unique_id}_{control_entity_key(key)}"
        )
        self._row = self._registry.async_get(entity_id) if entity_id else None
        self._user = None

    async def bind_user(self, hass, context: Context) -> None:
        """Resolve the actor before reservation, never in the send window."""
        self._user = await hass.auth.async_get_user(context.user_id)
        if self._user is None or not self._user.is_active:
            raise Unauthorized(context=context)

    def target_updated(self, data) -> None:
        """A change of display unit cannot change a target already in Celsius."""
        old = self._row
        if old is None or old.entity_id != data["entity_id"]:
            return
        current = self._registry.async_get(old.entity_id)
        if current is old:
            return
        changes = data.get("changes", {})
        if (
            data["action"] != "update"
            # HA also recalculates min, max and step in the new display unit.
            or changes.keys() not in ({"options"}, {"capabilities"})
            or changes.get("options", old.options) != old.options
            or current is None
            or current.id != old.id
            or current.disabled
            or not self._unit_only(old.options, current.options)
        ):
            self._row = None
            return
        # Drain nested registry events first. In particular a disable and a
        # re-enable in the same HA callback must still invalidate this row.
        asyncio.get_running_loop().call_soon(self._accept_unit, old, current)

    @staticmethod
    def _unit_only(before, after) -> bool:
        def rest(options):
            other = dict(options)
            number = dict(other.pop("number", {}))
            number.pop(CONF_UNIT_OF_MEASUREMENT, None)
            return other, number

        return before != after and rest(before) == rest(after)

    def _accept_unit(self, old, current) -> None:
        if self._row is old and self._registry.async_get(old.entity_id) is current:
            self._row = current

    def matches(self, entry) -> bool:
        # HA can deliver both change events after a disable and a re-enable.
        # Checking only the current disabled flag would then revive the action.
        row = self._row
        return (
            super().matches(entry)
            and row is not None
            and not row.disabled
            and row.config_entry_id == entry.entry_id
            and self._registry.async_get(row.entity_id) is row
            and (
                self._user is None
                or (
                    self._user.is_active
                    and self._user.permissions.check_entity(
                        row.entity_id, POLICY_CONTROL
                    )
                )
            )
        )


@dataclass(frozen=True, slots=True)
class _ActionResult:
    """One successful HA step. Never restored from the device or the journal."""

    context_id: str
    user_id: str | None
    action: BdeTransaction
    status: str
    revision: _ControlRevision
    finished: float


class _InputSample:
    """Observe an empty input only during the prospective 02D9 reply."""

    def __init__(self, session, at: float, writer) -> None:
        self.session = session
        self.reader = session.runtime._reader
        self.writer = writer
        self.until = at + MAX_LEAD_MS / 1000
        self.empty_at: float | None = None
        self.earliest = at + MIN_LEAD_MS / 1000
        self.timer = asyncio.get_running_loop().call_later(
            max(0, self.earliest - time.monotonic()), self.sample
        )

    def current(self) -> bool:
        rt = self.session.runtime
        return (
            self.reader is not None
            and self.reader is rt._reader
            and self.writer is rt.writer
            and not rt.receiver_closed
        )

    def sample(self) -> None:
        # A readable socket may already hold the trigger. Keep the previous
        # lower bound. Never consume a byte or timestamp after the check.
        now = time.monotonic()
        if now > self.until or not self.current() or self.session._unprocessed_input():
            return
        # A timer can wake early. A packet already waiting before MIN_LEAD
        # cannot become admissible just because HA handles it later.
        if now >= self.earliest:
            self.empty_at = now
        self.timer = self._next_sample()

    def _next_sample(self):
        return asyncio.get_running_loop().call_later(0.0005, self.sample)


class _TriggerLead(_InputSample):
    """Owned exclusively by one operation. Never use a diagnostic sample."""

    def _next_sample(self):
        # A sub-millisecond timer can take longer than the 1.5 ms budget.
        # Yield to the socket and other tasks on every loop turn instead.
        # Only while a service call is active, from 14 to 24 ms after a
        # qualifying request, ending at the first input.
        return asyncio.get_running_loop().call_soon(self.sample)

    def __init__(self, session, at: float) -> None:
        self.action = session._action
        super().__init__(session, at, session._writer)

    def current(self) -> bool:
        session = self.session
        return (
            session._lead is self
            and self.action is session._action
            and session.pending is not None
            and not session.pending.done()
            and super().current()
        )


class _ProbeLead(_InputSample):
    """One local comparison, discarded at the next block or probe end."""

    def __init__(self, session, at: float) -> None:
        self.owner = session._probe
        super().__init__(session, at, session.runtime.writer)

    def current(self) -> bool:
        session = self.session
        return (
            session._probe_lead is self
            and self.owner is session._probe
            and session.pending is None
            and session.runtime._clock_pending is None
            and self.owner[1].observing(time.monotonic())
            and super().current()
        )


class BdeSession:
    """Bind the transaction lifetime to one connection and one authorization."""

    def __init__(self, runtime, reference: bool) -> None:
        self.runtime = runtime
        self.reference = reference and runtime.profile == PROFILE
        self.entry = None
        self._identity = None
        self.permissions = frozenset()
        self.pending = None
        self._mode_read: asyncio.Future[None] | None = None
        self._revision: _ControlRevision | None = None
        self._reserving: BdeTransaction | None = None
        self._conflict: str | None = None
        self.command_context: Context | None = None
        self._result: _ActionResult | None = None
        self._panel_replies: dict[str, tuple[float, Reading | None]] = {}
        self._preset_conflict_at: float | None = None
        self._last_choices = None
        self._display_cache: dict[str, tuple[float, bool | int]] = {}
        self._refresh_due: dict[str, float] = {}
        self._refresh_task: asyncio.Task | None = None
        self._refresh_mode: str | None = None
        self._panel_report: tuple[Reading | None, float | None] | None = None
        self.comfort_target_ready = True
        self._complete_fan_reports: set[str] = set()
        self._action = self._writer = None
        self.reservations_started = 0
        self.attempted = self.confirmed = self.sent_bytes = 0
        self.status = "idle"
        self.last_key = None
        self.already_current = None
        self._refusal: _Refusal | None = None
        self._handoff_stop: _HandoffStop | None = None
        self._baseline_wait: tuple[str, dict[str, float]] | None = None
        self._handoff_counts: dict[str, dict[str, int]] = {}
        self._skipped_slots = 0
        self._set_started = False
        self._dispatch: float | None = None
        self._last_request: float | None = None
        self._previous_read_in_time = False
        self._delivery: float | None = None

        self.journal = BdeJournal()
        self._recovery = DeliveryRecovery()
        self._timer: asyncio.TimerHandle | None = None
        self._silence_timer: asyncio.TimerHandle | None = None
        self._turnaround: asyncio.TimerHandle | None = None
        self._lead: _TriggerLead | None = None
        self._probe: tuple[ReceiptReader, ReadinessProbe] | None = None
        self._probe_lead: _ProbeLead | None = None
        self._mode_stream = ModeStream()
        self._timing = BdeTiming()
        self._settling = False
        self._idle = asyncio.Event()
        self._idle.set()

    async def open(self, entry) -> None:
        self.entry = entry
        self._identity = (entry.entry_id, entry.unique_id)
        await self.journal.open(self.runtime.hass, entry)
        if record := self.journal.record:
            self.last_key = record.key
            self.status = record.status
        self._update_issue()

    async def close(self) -> None:
        self.configure(frozenset())
        if self.entry is not None:
            ir.async_delete_issue(self.runtime.hass, DOMAIN, self._issue_id)
        self.entry = None
        self.disconnect()
        await self._idle.wait()

    def disconnect(self) -> None:
        self._reset_refresh()
        self._mode_stream = ModeStream()
        self._result = None
        self.already_current = None
        self._panel_replies.clear()
        self._preset_conflict_at = None
        self._last_choices = None
        self._panel_report = None
        self.comfort_target_ready = True
        self._complete_fan_reports.clear()
        self.abort()
        self._previous_read_in_time = False
        self._delivery = None
        self._refusal = None
        self._recovery.reset()
        self.interrupt_timing()
        self._timing = BdeTiming()

    def _stop_probe(self) -> None:
        if self._probe_lead is not None:
            self._probe_lead.timer.cancel()
            self._probe_lead = None
        if self._probe is not None:
            reader, probe = self._probe
            if reader.on_delivery == probe.delivered:
                reader.on_delivery = None
            probe.stop()

    def _record_probe(
        self,
        data: bytes,
        received_at: float | None,
        started: float,
        checked: float,
        *,
        bundle: bool,
        ready: bool,
        fast: bool,
        comparable: bool,
    ) -> None:
        reader, probe = self._probe
        lead = self._probe_lead
        if lead is not None:
            lead.timer.cancel()
            valid = lead.current()
            self._probe_lead = None
            if not valid:
                lead = None
        # A coalesced read has no unique receipt time. Its oldest delivery
        # can exclude the entire block, never admit an ambiguous frame.
        first = received_at if received_at is not None else reader.oldest_received_at
        if probe.past_end(first):
            return
        if not probe.record(received_at, bundle=bundle) or not probe.observing(checked):
            probe.compare_boost(
                data, started, None, ready=False, fast=False, timely_from_empty=False
            )
            return
        # Only compare isolated, valid pairs. Their occurrence alone
        # says nothing about the three prerequisite full rotations.
        timely = False
        if is_lead_request(data) and P2Sequence.complete_frames(data) == [data]:
            probe.lead.requests += 1
            self._probe_lead = _ProbeLead(self, received_at)
        elif (
            lead is not None
            and data.startswith(CYCLE_START)
            and P2Sequence.complete_frames(data) == [data]
        ):
            timely = probe.lead.observe(
                lead.empty_at, received_at, started, checked, fast=fast
            )
        probe.compare_boost(
            data,
            started,
            received_at if comparable else None,
            ready=ready,
            # Keep the inner candidate count above, but use the same end
            # of the passive check for both sequence comparisons.
            fast=fast
            and received_at is not None
            and received_at <= started <= checked < received_at + SEND_BUDGET,
            timely_from_empty=timely,
        )

    def interrupt_timing(self) -> None:
        self._stop_probe()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._timing.interrupt()

    def _timer_tick(self) -> None:
        # A local timer only, without any socket operation, entity update
        # or retained samples. Never run this timer during a command.
        self._timing.timer_tick(time.monotonic())
        self._timer = asyncio.get_running_loop().call_later(
            PASSIVE_TICK_SECONDS, self._timer_tick
        )

    def receive_timing(self) -> dict | None:
        """Return passive counters without building an export of stored captures."""
        return self._timing.diagnostics() if self.reference else None

    async def observe_readiness(self, *, boost_sequence: bool = False) -> dict | None:
        """Bound one admin comparison to the current passive TCP stream."""
        rt = self.runtime
        reader, writer = rt._reader, rt.writer
        if (
            self._probe is not None
            or reader is None
            or reader.on_delivery is not None
            or not self._bound()
            or (before := self.recent_timing()) is None
            or (sock := writer.get_extra_info("socket")) is None
        ):
            return None
        revision = P2EntryRevision(self.entry)
        probe = ReadinessProbe(
            BOOST_OBSERVE_SECONDS if boost_sequence else OBSERVE_SECONDS
        )
        self._probe = reader, probe
        reader.on_delivery = probe.delivered
        try:
            async with asyncio.timeout(probe.duration + 2):
                finished = await rt.hass.async_add_executor_job(probe.watch, sock)
            if (
                finished
                and self._bound()
                and revision.matches(self.entry)
                and rt._reader is reader
                and rt.writer is writer
                and (after := self.recent_timing()) is not None
                and before["series"] == after["series"]
            ):
                return probe.report()
            return None
        except OSError, ValueError, TypeError:
            # Closed or unsupported descriptor. Leave the receiver untouched.
            return None
        finally:
            self._stop_probe()
            self._probe = None

    def recent_timing(self) -> dict | None:
        """A command or clock operation cannot continue a passive series."""
        if (
            not self.reference
            or not self.runtime.connected
            or self.runtime.receiver_closed
            or self._unprocessed_input()
            or self.pending is not None
            or self.runtime._clock_pending is not None
        ):
            return None
        return self._timing.recent(time.monotonic())

    def processed(self, seconds: float) -> None:
        if self.reference and self.pending is None:
            self._timing.processed(seconds, finished_at=time.monotonic())
        elif self._action is not None:
            # Never borrow a sample from the passive observation. The caller
            # must have resumed reading before the earliest qualifying reply.
            limit = MIN_LEAD_MS / 1000
            self._previous_read_in_time = (
                self._delivery is not None
                and 0 <= seconds < limit
                and self._delivery <= time.monotonic() < self._delivery + limit
            )

    @property
    def blocked(self) -> bool:
        return self.pending is None and (self.journal.blocked or self._settling)

    def command_status(self) -> tuple[str, str | None]:
        """Local progress, distinct from both current telemetry and the audit log."""
        if self.journal.error:
            return "storage_error", self.last_key
        if self.pending is not None and not self._refreshing:
            return ("confirming" if self._set_started else "preparing"), self.last_key
        record = self.journal.record
        foreign = record is not None and (
            self.entry is None or not record.matches(self.entry)
        )
        if foreign and record.unresolved:
            return "binding_error", None
        if self.blocked:
            return "unconfirmed", self.last_key
        # A previous gateway's closed record stays on disk. A refusal or
        # no-op on the newly selected gateway has no reservation of its own.
        if foreign and (
            self.entry is None or self.runtime.p2_binding != binding_for(self.entry)
        ):
            return "idle", None
        if self._refusal:
            return "refused", self._refusal.key
        if self.already_current:
            return "unchanged", self.already_current
        if foreign:
            return "idle", None
        if record and record.resolution:
            return "reconciled", record.key
        return self.status, self.last_key

    def command_attributes(self) -> dict[str, str] | None:
        """Expose only evidence for the result currently shown by HA."""
        status, key = self.command_status()
        if key is None:
            return None
        details = {"setting": key}
        record = self.journal.record
        # Show the original direction, even when the panel has since changed.
        # During reservation the journal may still describe the opposite call.
        if key == "boost":
            if status in ("preparing", "confirming"):
                action = self._reserving or self._action
                if action is not None:
                    details["boost_request"] = "on" if action.requested else "off"
            elif (
                status in ("confirmed", "aborted", "unconfirmed", "reconciled")
                and record is not None
                and record.key == key
                and self.entry is not None
                and record.matches(self.entry)
            ):
                details["boost_request"] = "on" if record.requested else "off"
                if status == "reconciled" and type(record.observed) is bool:
                    details["boost_observed"] = "on" if record.observed else "off"
        if status == "refused" and self._refusal:
            details["refusal_reason"] = self._refusal.reason
        elif status in ("aborted", "unconfirmed", "reconciled"):
            if record and record.key == key:
                details.update(self._handoff_details(record))
                if record.conflict:
                    details["conflict"] = record.conflict
                if record.missing_confirmation:
                    details["missing_confirmation"] = record.missing_confirmation
                if status == "reconciled" and record.resolution:
                    details["resolution"] = record.resolution
        return details

    def _handoff_details(
        self, record: Intent | None, *, diagnostics: bool = False
    ) -> dict:
        stop = self._handoff_stop
        if (
            stop is None
            or record is None
            or self.entry is None
            or self.journal.error
            or record.operation_id != stop.operation_id
            or not record.matches(self.entry)
        ):
            return {}
        details = {"abort_step": stop.step, "abort_reason": stop.reason}
        if diagnostics and stop.budget is not None:
            details["handoff_budget"] = deepcopy(stop.budget)
        return details

    def _reject_handoff(self, action: BdeTransaction, reason: str) -> None:
        """Count a prepared but withheld frame once, never a cancelled call."""
        if self.pending is None or self.pending.done() or self._action is not action:
            return
        record = self.journal.record
        if isinstance(action, SelectionRead):
            counts = self._handoff_counts.setdefault("query", {})
            counts[reason] = counts.get(reason, 0) + 1
        elif record is not None and action.requested is not None:
            step = action.prepared_step
            self._handoff_stop = _HandoffStop(
                record.operation_id, step, reason, action.handoff_budget
            )
            counts = self._handoff_counts.setdefault(step, {})
            counts[reason] = counts.get(reason, 0) + 1
        self.abort()

    def configure(self, permissions: frozenset[str]) -> None:
        granted = (
            frozenset(BDE_CONTROL_OPTIONS).intersection(permissions)
            if self.reference
            else frozenset()
        )
        if self.permissions != granted:
            self._reset_refresh()
            self._mode_stream = ModeStream()
            self.abort()
            self._refusal = None
        self.permissions = granted

    @property
    def auto_read(self) -> bool:
        return (
            self.entry is not None
            and self.entry.options.get(CONF_BDE_AUTO_READ) is True
            and bool(self.permissions & {"boost", "ptc", "cooling"})
        )

    @property
    def _refreshing(self) -> bool:
        return self._refresh_task is not None and not self._refresh_task.done()

    def _reset_refresh(self) -> None:
        self._display_cache.clear()
        self._refresh_due.clear()
        self._refresh_mode = None
        if self._refreshing:
            self.abort()

    def display_setting(self, key: str, mode: str):
        """Never pass a saved display value to the command journal."""
        cached = self._display_cache.get(key)
        if (
            cached
            and self.auto_read
            and self._refresh_mode == mode
            and 0 <= time.monotonic() - cached[0] < _DISPLAY_SECONDS
        ):
            return cached[1]
        return None

    def displayed_cooling(self, mode: str) -> bool | None:
        """Prefer the cyclic report. A disagreement must remain visible."""
        current = self.cooling_readback()
        if current is not None or not self.auto_read:
            return current
        snapshot = self.runtime.cooling_observation.snapshot(time.monotonic()) or {}
        if snapshot.get("report"):
            return None
        cached = self.display_setting("cooling", mode)
        direct = snapshot.get("readback")
        if direct and bool(direct["value"]) is not cached:
            return None
        return cached

    def refresh_settings(self, now: float) -> None:
        """Run from the existing expiry sweep. Never queue a second query."""
        mode = self.panel_mode() if self.auto_read else None
        if mode != self._refresh_mode:
            self._reset_refresh()
            self._refresh_mode = mode
            self.runtime._notify()
        if not mode or mode == "off":
            return
        expired = [
            k
            for k, (at, _) in self._display_cache.items()
            if now - at >= _DISPLAY_SECONDS
        ]
        for key in expired:
            del self._display_cache[key]
        if expired:
            self.runtime._notify()
        if (
            self._refreshing
            or self.pending is not None
            or self.blocked
            or self._unprocessed_input()
        ):
            return
        candidates = []
        if "boost" in self.permissions and self._preset_active() is not None:
            candidates.append("boost")
        menu = PanelSettings(mode).menu_choices()
        if "ptc" in menu and "ptc" in self.permissions and heat_ready(self.runtime):
            candidates.append("ptc")
        elif (
            "cooling" in menu
            and "cooling" in self.permissions
            and self.cooling_readback() is None
            and heat_ready(self.runtime)
        ):
            candidates.append("cooling")
        for key in sorted(candidates, key=lambda k: self._refresh_due.get(k, 0)):
            if now >= self._refresh_due.get(key, 0) and self._allowed(key):
                self._refresh_due[key] = now + _RETRY_SECONDS
                self._refresh_task = self.entry.async_create_background_task(
                    self.runtime.hass,
                    self._refresh(key, mode),
                    "proxon_hesp_bde_read",
                    eager_start=False,
                )
                return

    async def _refresh(self, key: str, mode: str) -> None:
        if (
            not self.auto_read
            or self.panel_mode() != mode
            or self.blocked
            or self.pending is not None
        ):
            return
        try:
            await self._execute(key, None, None, read_only=True, automatic=True)
        except HomeAssistantError:
            # A local change or missed slot is normal. Try again on a later sweep.
            return
        if self._refresh_mode == mode:
            self._refresh_due[key] = time.monotonic() + _REFRESH_SECONDS

    async def _yield_to_user(self) -> None:
        task = self._refresh_task
        if self._refreshing and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _bound(self) -> bool:
        rt, entry = self.runtime, self.entry
        return (
            self.reference
            and rt.profile == PROFILE
            and entry is not None
            and entry.data.get(CONF_PROFILE) == PROFILE
            and bool(entry.unique_id)
            and (entry.entry_id, entry.unique_id) == self._identity
            and entry.options.get(CONF_P2_REFERENCE_DISPLAY) is True
            and entry.state is ConfigEntryState.LOADED
            and entry.disabled_by is None
            and not rt.hass.is_stopping
            and owns_endpoint(rt.hass, entry)
            and getattr(entry, "runtime_data", None) is rt
            and (entry.data.get(CONF_HOST), entry.data.get(CONF_PORT))
            == (rt.host, rt.port)
            and rt.connected
            and rt.writer is not None
            and not rt.writer.is_closing()
            # The last trigger can be delivered together with a read-side EOF.
            and not rt.receiver_closed
        )

    def _allowed(self, key: str) -> bool:
        return (
            self._bound()
            and (not self._refreshing or self.auto_read)
            and (self._revision is None or self._revision.matches(self.entry))
            and control_group(key) in self.permissions
            # _bound checks the P2 profile, reference display and the current
            # binding via owns_endpoint. Re-read just this grant on every frame.
            and self.entry.options.get(BDE_CONTROL_OPTIONS[control_group(key)]) is True
            and self.runtime._clock_pending is None
            and not self.runtime.clock.journal.blocked
        )

    @callback
    def target_updated(self, event) -> None:
        """Track the original control through a display-unit edit only."""
        revision = self._revision
        if revision is None and self._result is not None:
            revision = self._result.revision
        if revision is not None:
            revision.target_updated(event.data)

    @callback
    def user_changed(self, event) -> None:
        """Discard the original authorization even if the rights return."""
        user_id = event.data.get("user_id")
        if not user_id:
            return
        if self._result and self._result.user_id == user_id:
            self._result = None
        if self.command_context and self.command_context.user_id == user_id:
            self.abort()

    def abort(self, key: str | None = None) -> None:
        """Stop the current operation, optionally only for its owning control."""
        if self._result and key in (None, self._result.action.key):
            self._result = None
        if key is not None and key != self.last_key:
            return
        self._take_lead()
        self._cancel_turnaround()
        if self.pending is not None and not self.pending.done():
            self._cancel_silence_timer()
            self.pending.set_result(False)

    def _take_lead(self) -> float | None:
        """Only the very next delivery on the same connection can use a sample."""
        lead = self._lead
        if lead is None:
            return None
        lead.timer.cancel()
        empty_at = lead.empty_at if lead.current() else None
        self._lead = None
        return empty_at

    def _cancel_turnaround(self) -> None:
        if self._turnaround is not None:
            self._turnaround.cancel()
            self._turnaround = None

    def _cancel_silence_timer(self) -> None:
        if self._silence_timer is not None:
            self._silence_timer.cancel()
            self._silence_timer = None

    def _watch_silence(self, action: BdeTransaction) -> None:
        """Expire only this action, without touching the passive receiver."""
        if self._action is not action or self.pending.done():
            return
        self._cancel_silence_timer()
        # Re-read the current deadline on wakeup. An early timer, a more
        # recent cyclic sample or an ACK may have time remaining.
        left = action.silence_deadline_ns - round(time.monotonic() * 1_000_000_000)
        if left <= 0:
            # Until the first request there is no reply at risk. The next
            # delivery must rebuild the full qualification on this connection.
            if self._last_request is None and self._turnaround is None:
                return
            self.abort()
            return
        self._silence_timer = asyncio.get_running_loop().call_later(
            left / 1_000_000_000, self._watch_silence, action
        )

    def reject_candidate(self, source: str, now: float) -> bool:
        """Veto only operations depending on this exact route and field."""
        setting = _PANEL_SETTINGS.get(source, source)
        if setting in _CONTROL_REPORTS:
            # A damaged frame cannot prove a change or supply a replacement.
            # Keep the veto through the rest of the same transport delivery.
            previous = self._panel_replies.get(setting)
            self._panel_replies[setting] = (
                max(now, previous[0]) if previous else now,
                None,
            )
            self._complete_fan_reports.discard(setting)
        elif source == BDE_DURATION_KEY:
            self._preset_conflict_at = now
        elif source != BDE_FAN_POINTS[0x0196]:
            return False
        self._invalidate_ambiguous_reply(source)
        return True

    def observe_setting(
        self, source: str, readings: list[Reading], received: float | None, now: float
    ) -> None:
        """Track direct evidence arriving before a service call, in wire order."""
        if received is not None and not 0 <= now - received < STALE_SECONDS:
            received = None
        if source in ("operating_mode", "target_temperature"):
            # A 0227 before the return to Comfort may belong to the previous
            # mode. A conflicting direct 0191 can be the only trace of a
            # change between successive 020A broadcasts.
            direct = self._panel_replies.get("operating_mode")
            if direct and (direct[1] is None or direct[1].value != "comfort"):
                self.comfort_target_ready = False
            elif self._panel_report is not None:
                mode, mode_at = self._panel_report
                # An unknown or expired mode breaks the link to the cached
                # 0227 even if that target is younger than the preceding 020A.
                # Only a new target received under fresh Comfort may restore it.
                if (
                    mode is None
                    or mode.value != "comfort"
                    or mode_at is None
                    or not 0 <= now - mode_at < STALE_SECONDS
                ):
                    self.comfort_target_ready = False
                elif source == "target_temperature" and readings:
                    self.comfort_target_ready = True
            # A fresh mode and target may arrive together. They qualify a
            # new request, not the continuation from before the evidence gap.
            if (
                not self.comfort_target_ready
                and self._result is not None
                and self._result.action.key in ("target", "boost", "duration", "ptc")
            ):
                self._result = None
            if source == "operating_mode":
                # Distinguish a rejected mode from the first rotation, which
                # normally starts with the target before the first 020A.
                mode = next((r for r in readings if r.key == source), None)
                if self._refresh_mode and (
                    not mode or received is None or mode.value != self._refresh_mode
                ):
                    self._reset_refresh()
                if mode is None or (
                    self._last_choices and mode.value != self._last_choices[0]
                ):
                    self._last_choices = None
                self._panel_report = (mode, received)
        if source in ("controller_fan_level", "fan_controls"):
            # A rejected half of 00D7 leaves the older value in the sensor
            # cache. Never assemble a matching pair from different reports.
            if received is None or (source == "fan_controls" and len(readings) != 2):
                self._complete_fan_reports.discard(source)
                if self._result is not None and self._result.action.key in (
                    "boost",
                    "target",
                    "ptc",
                    "duration",
                ):
                    self._result = None
            else:
                self._complete_fan_reports.add(source)
        if source == BDE_DURATION_KEY:
            self._display_cache.pop("duration", None)
            # A repeated ON or OFF skips the direct preset check. A conflicting
            # 0195 is a veto only. Never let the same delivery clear it.
            if (
                received is None
                or received != self.runtime._latest_delivery
                or not any(
                    r.key == source and r.value in bde_preset.MINUTES for r in readings
                )
            ):
                self._preset_conflict_at = now
                self._invalidate_ambiguous_reply(source)
            elif (
                self._preset_conflict_at is not None
                and received > self._preset_conflict_at
            ):
                self._preset_conflict_at = None
            return
        if source not in _PANEL_SETTINGS and source not in self._panel_replies:
            return
        reading = next((r for r in readings if r.key == source), None)
        if setting := _PANEL_SETTINGS.get(source):
            # An ambiguous reply can block, never establish a new baseline.
            stamp = now if received is None else received
            previous = self._panel_replies.get(setting)
            # Two different direct replies without an intervening cyclic
            # update cannot confirm that the old cyclic setting still holds.
            if previous is not None:
                stamp = max(stamp, previous[0])
            if received is None or (previous is not None and previous[1] != reading):
                reading = None
            self._panel_replies[setting] = stamp, reading
            if reading is None:
                self._invalidate_ambiguous_reply(source)
        elif (
            received is not None
            and (
                reading is not None or (source == "fan_controls" and len(readings) == 2)
            )
            and received > self._panel_replies[source][0]
        ):
            # Only a later, independently dated cyclic update settles this
            # setting. Other fields and the remainder of this read cannot.
            del self._panel_replies[source]

    def invalidate_eco_evidence(self) -> None:
        """Cancel only dependent work, even if the next frame is conclusive."""
        self._invalidate_ambiguous_reply(BDE_FAN_POINTS[0x0196])

    def _invalidate_ambiguous_reply(self, source: str) -> None:
        """A later clear sample can qualify a new request only.

        The byte comparison in check_reservation cannot see a split frame or
        an expired delivery. Revoke the one-use continuation in wire order,
        even if the last bytes match. Do not rewrite an earlier journal result.
        """
        final = self._result is not None
        action = self._result.action if self._result else self._reserving
        if action is None:
            return
        if source == BDE_DURATION_KEY and action.key not in ("boost", "duration"):
            return
        if source == "room_temperature" and action.key != "target":
            return
        if source == BDE_FAN_POINTS[0x0196] and not action.guards_eco_selection(
            final=final
        ):
            return
        self.abort()

    def _fan_conflict(self, key: str, value) -> str | None:
        """A Comfort result needs the same 0208 and 00D7 as the transaction."""
        if key == "target":
            return target_fan_conflict(self.runtime, self._complete_fan_reports)
        if key not in ("boost", "duration"):
            return None
        if key == "duration":
            boost = self.runtime.control_input("intensive_ventilation")
            if boost is None or type(boost.value) is not bool:
                return "intensive_ventilation"
            expected = operating_context("boost", boost.value)
        else:
            expected = operating_context(key, value)
        status = self.runtime.control_input("raw_0208")
        valves = self.runtime.control_input("raw_006c")
        if (
            "controller_fan_level" not in self._complete_fan_reports
            or status is None
            or valves is None
            or comfort_stage(bytes.fromhex(status.value), bytes.fromhex(valves.value))
            != expected["stage"]
        ):
            return "controller_fan_level"
        supply = self.runtime.control_input("fan_supply_control")
        extract = self.runtime.control_input("fan_extract_control")
        if (
            "fan_controls" not in self._complete_fan_reports
            or supply is None
            or extract is None
            or (supply.value, extract.value) != struct.unpack("<ff", expected["drive"])
        ):
            return "fan_controls"
        return None

    def _unprocessed_input(self) -> bool:
        """Check the decoder, pending transport callbacks and OS input buffer."""
        return (
            self.runtime.pending_input
            or self.runtime.decoder.incomplete_reading
            or socket_input_pending(self.runtime.writer)
        )

    def _panel_conflict(self, key: str, unchanged: bool, current) -> str | None:
        if self._unprocessed_input():
            return "pending_input"
        if (
            (key == "duration" or (key == "boost" and unchanged))
            and self._preset_conflict_at is not None
            and time.monotonic() - self._preset_conflict_at < STALE_SECONDS
        ):
            return "duration"
        if key == "mode" and unchanged and current in ECO_MODES:
            level = self.runtime.control_input("fan_level")
            if level is None or self.runtime.fan_observation.conflicts(
                level.value, time.monotonic()
            ):
                return "eco_level"
        for source, (_, reply) in self._panel_replies.items():
            if source == "room_temperature" and key != "target":
                continue
            if reply is None:
                return source
            if source == "controller_fan_level":
                # Never substitute fan demand or a derived level for 0192.
                level, basis = self.runtime.controller_fan_level(time.monotonic())
                if basis != "reported_status_word" or reply.value != level:
                    return source
            else:
                regular = self.runtime.control_input(source)
                if regular is None or reply.value != regular.value:
                    return source
        if unchanged or key == "target":
            return self._fan_conflict(key, current)
        return None

    def observe_reservation(self, frame: bytes) -> None:
        """A matching later sample in the same receive cannot undo a conflict."""
        if result := self._result:
            if not 0 <= time.monotonic() - result.finished < STALE_SECONDS:
                self._result = None
            else:
                try:
                    result.action.check_reservation(frame, final=True)
                except FeedbackMismatch:
                    self._result = None
        if self._reserving is None or self.pending.done():
            return
        try:
            self._reserving.check_reservation(frame)
        except FeedbackMismatch as err:
            self._conflict = err.field
            self.abort()

    def _notify_outcome(self, context: Context | None) -> None:
        """Carry the calling HA context only during this status publication."""
        self.command_context = context
        try:
            self.runtime._notify_diagnostics()
        finally:
            self.command_context = None

    def _remember_result(
        self,
        action: BdeTransaction,
        context: Context | None,
        revision: _ControlRevision,
    ) -> None:
        # Observe counterexamples immediately, including while the journal
        # is closing. consume_result also checks the terminal journal status.
        if context is not None:
            self._result = _ActionResult(
                context.id,
                context.user_id,
                action,
                "confirmed"
                if action.confirmed and action.write_attempted
                else "unchanged",
                revision,
                time.monotonic(),
            )

    def _result_matches(self, result: _ActionResult) -> bool:
        key, value = result.action.key, result.action.requested
        if key == "mode" and result.status == "confirmed":
            # Only a confirmed SET can cause a valve transition. An unchanged
            # selection still depends on the entire original baseline.
            boost = self.runtime.control_input("intensive_ventilation")
            return (
                self.panel_mode() == value
                and boost is not None
                and boost.value is False
            )
        return (
            bde_current_value(self.runtime, key) == value
            and self._fan_conflict(key, value) is None
            and (key != "eco_level" or self.runtime.eco_selection() == value)
        )

    def consume_result(self, context: Context, key: str, expected: str) -> dict | None:
        """Validate one step of this automation before allowing it to continue."""
        result = self._result
        if (
            result is None
            or context.id != result.context_id
            or context.user_id != result.user_id
        ):
            return None
        self._result = None
        value = result.action.requested
        actual = ("on" if value else "off") if type(value) is bool else str(value)
        if (
            key != result.action.key
            or expected != actual
            or not 0 <= time.monotonic() - result.finished < STALE_SECONDS
            or not result.revision.matches(self.entry)
            or not self._allowed(key)
            or self.command_status() != (result.status, key)
            or self._unprocessed_input()
            or not self._result_matches(result)
        ):
            return None
        return {"setting": key, "status": result.status, "value": actual}

    async def execute(self, key: str, value, *, context: Context | None = None) -> None:
        self._result = None
        try:
            if key == "duration" and bde_current_value(self.runtime, key) is None:
                expected = self.display_setting("duration", "comfort")
                if expected is not None:
                    check = await self._execute("boost", None, context, read_only=True)
                    if check["preset_readback_minutes"] != expected:
                        raise _error("aborted")
            if key == "mode":
                await self._select_mode(value, context)
            else:
                await self._execute(key, value, context)
        except BaseException:
            # A cancelled service may still have durably confirmed the change.
            # Keep that record, but never let a failed call authorize a next step.
            self._result = None
            raise

    async def _select_mode(self, value: str, context: Context | None) -> None:
        """Return on direct readback. Keep the session until passive confirmation."""
        readback = asyncio.get_running_loop().create_future()

        async def change() -> None:
            try:
                await self._execute("mode", value, context, mode_read=readback)
            except HomeAssistantError:
                if not readback.done():
                    raise
                # A later failure is visible in the journal and command sensor.
                # No further writes are possible after the direct readback.

        task = self.runtime.hass.async_create_task(change(), eager_start=True)
        try:
            done, _ = await asyncio.wait(
                (task, readback), return_when=asyncio.FIRST_COMPLETED
            )
        except asyncio.CancelledError:
            if not readback.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            raise
        if task in done:
            await task  # Unchanged, rejected, or failed before direct readback.

    async def wait_for_mode_result(self, context: Context) -> None:
        """Only the calling automation may wait for its own pending receipt."""
        owner = self.command_context
        if (
            self._mode_read is not None
            and self._mode_read.done()
            and owner is not None
            and owner.id == context.id
            and owner.user_id == context.user_id
        ):
            await self._idle.wait()

    def abort_result(self) -> None:
        self._result = None

    def active_mode_readback(self) -> str | None:
        """Display a validated 0191 until the next regular mode report."""
        action = self._action
        if (
            not isinstance(action, PanelChange)
            or action.mode_readback is None
            or self.pending is None
            or self.pending.done()
            or self._panel_report is None
        ):
            return None
        value, at = action.mode_readback
        _, reported_at = self._panel_report
        if (
            reported_at is not None
            and reported_at < at
            and 0 <= time.monotonic() - at <= 5.5
        ):
            return value
        return None

    def panel_mode(self) -> str | None:
        menu = self._panel_options()
        return menu["mode"] if menu else None

    def cooling_readback(self) -> bool | None:
        snapshot = self.runtime.cooling_observation.snapshot(time.monotonic()) or {}
        report = snapshot.get("report")
        direct = snapshot.get("readback")
        if not report or (direct and direct["value"] != report["value"]):
            return None
        return bool(report["value"])

    def cooling_report_enabled(self) -> bool:
        return self.cooling_readback() is True

    def heat_readback(self) -> bool | None:
        now = time.monotonic()
        pair = self.runtime.ptc_observation.snapshot(now, STALE_SECONDS)
        if pair:
            return pair["value_at_readback"]
        if self._last_choices:
            mode, at, choices = self._last_choices
            if self.panel_mode() == mode and 0 <= now - at < STALE_SECONDS:
                return choices.get("ptc")
        return None

    async def read_permissions(self, context: Context) -> dict:
        """Read both choices, resolving only the corresponding pending grant."""
        key = "ptc" if "ptc" in self.permissions else "cooling"
        if (
            self.blocked
            and self.journal.record
            and self.journal.record.key in ("ptc", "cooling")
        ):
            key = self.journal.record.key
        return await self._execute(key, None, context, read_only=True)

    async def set_panel(self, changes: dict, context: Context) -> dict:
        """Authorize every requested field before the first change.

        Later steps start with a new panel read and compare the retained
        selections. A local change stops the chain, without a compensating SET.
        """
        await self._yield_to_user()
        start = self.panel_mode()
        if start is None:
            raise _error("unavailable")
        target = changes.get("mode", start)
        choices = PanelSettings(target).menu_choices()
        if not changes or changes.keys() - {"mode"} - choices.keys():
            raise _error("invalid")
        writer = self.runtime.writer
        revisions = {}
        for key in ("mode", "ptc", "cooling"):
            if key not in changes:
                continue
            if not self._allowed(key):
                raise _error("unavailable")
            rev = _ControlRevision(self.runtime.hass, self.entry, key)
            if context.user_id:
                await rev.bind_user(self.runtime.hass, context)
            revisions[key] = rev
        retained = {} if len(changes) > 1 else None
        applied = {}
        expected = start
        self._result = None
        try:
            for key, rev in revisions.items():
                if (
                    self.panel_mode() != expected
                    or self.runtime.writer is not writer
                    or any(
                        not r.matches(self.entry) or not self._allowed(k)
                        for k, r in revisions.items()
                    )
                ):
                    raise _error("aborted")
                result = await self._execute(
                    key, changes[key], context, retained=retained, revision=rev
                )
                expected = target
                if self.panel_mode() != expected or self.runtime.writer is not writer:
                    raise _error("aborted")
                if result and retained is not None:
                    retained.update(result)
                applied[key] = (
                    "unchanged" if self.already_current == key else "confirmed"
                )
            return {"mode": target, "settings": applied}
        except BaseException:
            self._result = None
            raise

    async def read_eco_level(self, context: Context) -> dict:
        """Query the panel without changing a selection or settling a past SET."""
        self._result = None
        return await self._execute("eco_level", None, context, read_only=True)

    async def read_mode(self, context: Context) -> dict:
        """Read 0191 under the mode grant, without planning a mode change."""
        self._result = None
        return await self._execute("mode", None, context, read_only=True)

    async def read_boost_preset(self, context: Context) -> dict:
        """Use the boost switch's grant and entity permissions for a single GET."""
        self._result = None
        return await self._execute("boost", None, context, read_only=True)

    def _baseline(self, key: str, read_only: bool):
        if read_only and key == "boost":
            return self._preset_active()
        if read_only and key == "mode":
            mode = self.runtime.control_input("operating_mode")
            return (
                mode.value
                if mode and bde_operating_conditions(self.runtime, key)
                else None
            )
        return bde_current_value(self.runtime, key)

    def _preset_active(self) -> bool | None:
        """A duration GET needs the Comfort run state, never a write baseline."""
        mode = self.runtime.control_input("operating_mode")
        request = self.runtime.control_input("fan_level")
        boost = self.runtime.control_input("intensive_ventilation")
        if (
            mode
            and mode.value == "comfort"
            and boost
            and type(boost.value) is bool
            and request
            and type(request.value) is int
            and request.value == (4 if boost.value else 3)
            and bde_operating_conditions(self.runtime, "boost")
        ):
            return boost.value
        return None

    def _eco_inputs(self, *, read_only: bool) -> tuple[str, int] | None:
        mode = self.runtime.control_input("operating_mode")
        request = self.runtime.control_input("fan_level")
        boost = self.runtime.control_input("intensive_ventilation")
        if (
            mode
            and request
            and type(request.value) is int
            and (
                (mode.value in ECO_MODES and request.value in ECO_LEVELS)
                or (read_only and mode.value == "comfort" and request.value == 3)
            )
            and boost
            and boost.value is False
            and bde_operating_conditions(self.runtime, "eco_level")
        ):
            return mode.value, request.value
        return None

    def _can_read_blocked(self, key: str) -> bool:
        # A preset GET uses the boost switch, but only reconciles 0195.
        setting = {"ptc": "ptc", "cooling": "cooling", "boost": "duration"}.get(key)
        return self._can_reconcile() and self.journal.record.key == setting

    def requested_preset(self, code, received_at) -> bool:
        """Only a matching timed GET can interpret an additional menu code."""
        return (
            self._action is not None
            and not self.pending.done()
            and received_at is not None
            and type(code) is int
            and code in bde_preset.MINUTES
            and self._action.preset_reply == (code, received_at)
        )

    async def _execute(
        self,
        key: str,
        value,
        context: Context | None,
        *,
        read_only: bool = False,
        automatic: bool = False,
        retained: dict | None = None,
        revision: _ControlRevision | None = None,
        mode_read: asyncio.Future[None] | None = None,
    ) -> dict | None:
        if automatic:
            if (
                not read_only
                or not self.auto_read
                or asyncio.current_task() is not self._refresh_task
                or key not in ("boost", "ptc", "cooling")
                or value is not None
                or self.blocked
            ):
                raise _error("invalid")
        else:
            await self._yield_to_user()
        try:
            if key in ("ptc", "cooling"):
                if not read_only and type(value) is not bool:
                    raise ValueError("Explicit permission required")
                action = None
            elif key == "eco_level":
                if not read_only and (
                    type(value) is not int or value not in ECO_LEVELS
                ):
                    raise ValueError("Invalid fixed Eco level")
                action = None
            elif key in ("mode", "target") or (read_only and key == "boost"):
                action = None
            elif key == "duration":
                if type(value) is not int or value not in bde_preset.MINUTES:
                    raise ValueError("Unsupported duration")
                action = None
            else:
                action = BdeTransaction(key, value, time.monotonic())
        except ValueError as exc:
            raise _error("invalid") from exc
        if self.pending is not None or not self._allowed(key):
            raise _error("busy")
        if self.blocked and not (read_only and self._can_read_blocked(key)):
            raise _error("blocked")
        preauthorized = revision is not None
        revision = revision or _ControlRevision(self.runtime.hass, self.entry, key)
        if not preauthorized and context is not None and context.user_id is not None:
            await revision.bind_user(self.runtime.hass, context)
            # A concurrent action or reload can supersede an authorization.
            if (
                self.pending is not None
                or not self._allowed(key)
                or (self.blocked and not (read_only and self._can_read_blocked(key)))
            ):
                raise _error("busy")
        if not revision.matches(self.entry):
            raise _error("unavailable")
        if key == "mode" and not read_only and self._unprocessed_input():
            # A normal receive can be queued when the service starts. Let
            # the owner consume it before selecting a fresh baseline.
            writer = self.runtime.writer
            for _ in range(3):
                await asyncio.sleep(0)
                if not self._unprocessed_input():
                    break
            if (
                self.pending is not None
                or self.blocked
                or self.runtime.writer is not writer
                or not self._allowed(key)
                or not revision.matches(self.entry)
            ):
                raise _error("unavailable")
        current = self._baseline(key, read_only)
        if key in ("ptc", "cooling"):
            mode = self.panel_mode()
            if not mode or not heat_ready(self.runtime):
                raise _error("unavailable")
            if not read_only and key not in PanelSettings(mode).menu_choices():
                raise _error("invalid")

            def reading(source):
                sample = self.runtime.control_input(source)
                return sample.value if sample else None

            if (
                key == "ptc"
                and not automatic
                and not retained
                and mode == "comfort"
                and self.cooling_report_enabled()
                and reading("target_temperature") == 21.0
                and reading("compressor_rpm") == 0
                and reading("raw_0208") == "1a100080"
                and reading("raw_006c") == "25000000"
            ):
                action = HeatPermission(
                    value, time.monotonic(), None if read_only else current
                )
            else:
                try:
                    action = PanelChange(
                        key,
                        value,
                        time.monotonic(),
                        mode=mode,
                        previous=None if read_only else current,
                        retained=retained,
                    )
                except ValueError as exc:
                    raise _error("unavailable") from exc
        elif key == "eco_level":
            inputs = self._eco_inputs(read_only=read_only)
            if inputs is None or (not read_only and current is None):
                raise _error("unavailable")
            if read_only:
                action = EcoSelectionRead(*inputs, time.monotonic())
            else:
                action = BdeTransaction(
                    key,
                    value,
                    time.monotonic(),
                    previous_level=current,
                    eco_mode=inputs[0],
                )
                action.pin_eco_context(
                    self.runtime.control_input("target_temperature").value,
                    self.runtime.control_input("compressor_rpm").value,
                )
        elif current is None:
            raise _error("unavailable")
        elif key == "mode" and read_only:
            action = ModeRead(current, time.monotonic())
        elif key in ("target", "mode"):
            try:
                action = PanelChange(
                    key,
                    value,
                    time.monotonic(),
                    mode=self.runtime.control_input("operating_mode").value,
                    fan_context=target_fan_context(self.runtime)
                    if key == "target"
                    else None,
                    previous=current,
                    retained=retained,
                )
            except ValueError as exc:
                raise _error("invalid") from exc
        elif key == "boost" and read_only:
            action = BoostPresetRead(current, time.monotonic())
        elif key == "boost":
            action.pin_boost_context(
                self.runtime.control_input("target_temperature").value,
                self.runtime.control_input("compressor_rpm").value,
                bytes.fromhex(self.runtime.control_input("raw_006c").value),
            )
        if key == "mode" and current == value and current in ECO_MODES:
            action.eco_selection = self.runtime.control_input("fan_level").value
        if not automatic:
            self._refusal = None
        if (
            key == "eco_level"
            and not read_only
            and (
                self.runtime.fan_observation.conflicts(current, time.monotonic())
                or (current == value and self.runtime.eco_selection() != value)
            )
        ):
            self.already_current = None
            self._refusal = _Refusal(key)
            self._notify_outcome(context)
            raise _error("eco_unknown")
        if conflict := self._panel_conflict(
            key, not read_only and current == value, current
        ):
            if not automatic:
                self.already_current = None
                self._refusal = _Refusal(key, panel_conflict=conflict)
                self._notify_outcome(context)
            raise _error("panel_conflict")
        # A standalone pair plus 022C is not a direct cooling confirmation.
        # With no joint comparison, check both choices even for a repeated Yes.
        if (
            not read_only
            and current == value
            and (
                key not in ("ptc", "cooling")
                or isinstance(action, HeatPermission)
                and self.runtime.ptc_observation.permission_comparison(
                    time.monotonic(), STALE_SECONDS
                )
                is not None
            )
        ):
            self.already_current = key
            if action is not None:
                self._remember_result(action, context, revision)
            self._notify_outcome(context)
            return

        if key == "duration":
            boost = self.runtime.control_input("intensive_ventilation")
            if (
                boost is None
                or type(current) is not int
                or current not in bde_preset.MINUTES
                or self._fan_conflict(key, current)
            ):
                raise _error("unavailable")
            action = bde_preset.PresetChange(current, value).prepare(
                time.monotonic(), active=boost.value
            )
            action.pin_boost_context(
                self.runtime.control_input("target_temperature").value,
                self.runtime.control_input("compressor_rpm").value,
                bytes.fromhex(self.runtime.control_input("raw_006c").value),
            )
        if not automatic:
            self.already_current = None
        self.interrupt_timing()
        self._idle.clear()
        self._writer = self.runtime.writer
        if not automatic:
            self.last_key = key
        self._set_started = False
        self._dispatch = None
        self._last_request = None
        if not read_only:
            self._handoff_stop = None
            self._baseline_wait = None
        self._conflict = None
        self._reserving = action
        self.command_context = context
        self._revision = revision
        self.pending = asyncio.get_running_loop().create_future()
        self._mode_read = mode_read
        if not automatic:
            self.status = "pending"
        completed = False
        try:
            self.runtime._notify_diagnostics()
            try:
                async with asyncio.timeout(TIMEOUT):
                    # No packet can be sent while persistence yields to HA.
                    # Reuse passive history only. Every handoff needs a new lead.
                    # Keep zero-byte failures visible after the next receipt.
                    if not read_only:
                        self.reservations_started += 1
                        await self.journal.reserve(self.entry, key, value, current)
                    self._reserving = None
                    if (
                        not self.pending.done()
                        and self.runtime.writer is self._writer
                        and self._allowed(key)
                        # Input accumulated while HA saved the reservation
                        # cannot qualify the first slot of the new action.
                        and not self._unprocessed_input()
                        and (key not in ("ptc", "cooling") or heat_ready(self.runtime))
                        and (
                            key != "eco_level"
                            or self._eco_inputs(read_only=read_only) == inputs
                        )
                        and (
                            isinstance(action, EcoSelectionRead)
                            or self._baseline(key, read_only) == current
                        )
                        and not (
                            key == "eco_level"
                            and not read_only
                            and self.runtime.fan_observation.conflicts(
                                current, time.monotonic()
                            )
                        )
                    ):
                        if automatic:
                            stream, self._mode_stream = self._mode_stream, ModeStream()
                            try:
                                stream.begin_read(action, time.monotonic())
                            except ValueError:
                                raise _error("aborted") from None
                        elif isinstance(action, PanelChange) and key == "mode":
                            stream, self._mode_stream = self._mode_stream, ModeStream()
                            try:
                                action.use_mode_stream(stream, time.monotonic())
                            except ValueError:
                                raise _error("aborted") from None
                        else:
                            self._mode_stream = ModeStream()
                        self._action = action
                        if isinstance(action, PanelChange) and key in (
                            "mode",
                            "target",
                        ):
                            completed = await self._wait_for_panel(action)
                        else:
                            completed = await self.pending
            except TimeoutError:
                pass
            except ValueError as exc:
                raise _error("storage") from exc
            if read_only:
                if (
                    not completed
                    or not action.confirmed
                    or not self._allowed(key)
                    or self._unprocessed_input()
                ):
                    raise _error("aborted")
                if isinstance(action, ModeRead):
                    raw = action.raw_selection
                    direct = BDE_MODES.get(raw)
                    if (
                        raw is None
                        or self._baseline(key, read_only) != current
                        or direct is not None
                        and direct != current
                    ):
                        raise _error("aborted")
                    return {"mode": current, "raw_0191": raw, "readback_mode": direct}
                if isinstance(action, BoostPresetRead):
                    status = self.runtime.boost_status() or {}
                    minutes = status.get("preset_readback_minutes")
                    candidate = status.get("unconfirmed_preset_code")
                    if (
                        action.received_at is None
                        or self.runtime.bde_display.preset_expires_at
                        != action.received_at + STALE_SECONDS
                        or action.raw_selection not in (minutes, candidate)
                        or self._preset_active() is not current
                    ):
                        raise _error("aborted")
                    if (
                        minutes is not None
                        and self.auto_read
                        and self._refresh_mode == "comfort"
                    ):
                        self._display_cache["duration"] = action.received_at, minutes
                    if self.journal.blocked:
                        if minutes is None:
                            raise _error("aborted")
                        try:
                            await self.journal.resolve("panel", minutes)
                        except ValueError as exc:
                            raise _error("storage") from exc
                    return {
                        "mode": "comfort",
                        "active": current,
                        "raw_0195": action.raw_selection,
                        "preset_readback_minutes": minutes,
                        "unconfirmed_preset_code": candidate,
                    }
                if isinstance(action, EcoSelectionRead):
                    raw = action.raw_selection
                    # In Comfort, demand and controller describe Comfort. Only
                    # the isolated direct reply describes the dormant Eco choice.
                    # Never seed a later Eco write from this one-shot comparison.
                    stored = raw if raw in ECO_LEVELS else None
                    if (
                        raw is None
                        or self._eco_inputs(read_only=True) != inputs
                        or (
                            inputs[0] in ECO_MODES
                            and self.runtime.eco_selection() != stored
                        )
                    ):
                        raise _error("aborted")
                    comparison = self.runtime.fan_comparison() or {}
                    return {
                        "mode": inputs[0],
                        "raw_0196": raw,
                        "stored_level": stored,
                        "requested_level": inputs[1],
                        "controller_level": comparison.get("controller_level"),
                    }
                if isinstance(action, PanelChange):
                    self._last_choices = (
                        action.initial_mode,
                        time.monotonic(),
                        action.choices.copy(),
                    )
                    if self.auto_read and self._refresh_mode == action.initial_mode:
                        for choice, setting in action.choices.items():
                            if choice in self.permissions:
                                self._display_cache[choice] = time.monotonic(), setting
                    if self.journal.blocked:
                        await self.journal.resolve("panel", action.choices[key])
                    return {
                        "mode": action.initial_mode,
                        "heat_elements": action.choices["ptc"],
                        "active_cooling": action.choices["cooling"],
                    }
                if self.heat_readback() is not action.previous:
                    raise _error("aborted")
                if self.journal.blocked:
                    try:
                        await self.journal.resolve("panel", action.previous)
                    except ValueError as exc:
                        raise _error("storage") from exc
                return {
                    "mode": "comfort",
                    "heat_elements": action.previous,
                    "active_cooling": True,
                }
            if self.status not in ("confirmed", "unchanged"):
                if self._set_started:
                    if key == "boost" and value is False:
                        raise _error("boost_stop_unconfirmed")
                    raise _error("unconfirmed")
                if key == "boost" and value is False and self._conflict is None:
                    raise _error("boost_stop_aborted")
                if (
                    self._last_request is None
                    and self._handoff_details(self.journal.record).get("abort_reason")
                    == "no_window"
                ):
                    raise _error("no_window")
                raise _error("aborted")
            if isinstance(action, PanelChange) and action.choices:
                self._last_choices = (
                    self.panel_mode(),
                    time.monotonic(),
                    action.choices.copy(),
                )
                return action.choices.copy()
            if isinstance(action, HeatPermission):
                return {"ptc": value, "cooling": True}
        finally:
            self._take_lead()
            self._cancel_turnaround()
            self._cancel_silence_timer()
            self._reserving = None
            writer = self._writer
            if (
                automatic
                and action.confirmed
                and self.runtime.writer is writer
                and self.auto_read
            ):
                self._mode_stream = stream
            elif (
                isinstance(action, PanelChange)
                and self.status == "confirmed"
                and writer is self.runtime.writer
                and self._allowed("mode")
                and (stream := action.completed_mode_stream()) is not None
            ):
                # Don't make a subsequent command learn the same 98 frames
                # again. Every new send still needs a fresh idle sample.
                self._mode_stream = stream
            self._action = self._writer = None
            if self.status == "pending":
                self.status = "unconfirmed" if self._set_started else "aborted"
            try:
                if read_only and not automatic:
                    record = self.journal.record
                    self.status = record.status if record else "idle"
                    self.last_key = record.key if record else None
                elif not read_only and self.journal.blocked and not self.journal.error:
                    missing = None
                    if self.status == "unconfirmed":
                        missing = action.missing_confirmation or "unknown"
                    operation_id = self.journal.record.operation_id
                    try:
                        if key in ("ptc", "cooling") and (
                            action.write_attempted or action.confirmed
                        ):
                            # Only a complete preflight can supply the old word.
                            await self.journal.finish(
                                self.status,
                                missing,
                                conflict=self._conflict,
                                permission_baseline=action.previous,
                            )
                        else:
                            await self.journal.finish(
                                self.status, missing, conflict=self._conflict
                            )
                    finally:
                        # The journal drains pending I/O before propagating
                        # cancellation. Use only a successfully saved receipt.
                        if action.key == "boost" and self.status == "confirmed":
                            self._bind_boost(action, writer, operation_id)
            except ValueError as exc:
                raise _error("storage") from exc
            finally:
                self.pending = None
                self._mode_read = None
                self._revision = None
                self._idle.set()
                self._recovery.reset()
                try:
                    self._notify()
                finally:
                    self.command_context = None

    def _bind_boost(self, action: BdeTransaction, writer, operation_id: str) -> None:
        record = self.journal.record
        if (
            self.journal.error
            or record is None
            or record.status != "confirmed"
            or record.operation_id != operation_id
            or self.runtime.writer is not writer
            or not self._allowed("boost")
        ):
            return
        if action.confirmed_boost:
            self.runtime.confirm_boost_start(*action.confirmed_boost)
        if receipt := action.boost_receipt(self._dispatch):
            self.runtime.boost_response.bind(operation_id, receipt)

    @property
    def _issue_id(self) -> str:
        return f"bde_control_{self.entry.entry_id}"

    def _update_issue(self) -> None:
        """Explain how to restore use of controls even after a restart."""
        if self.entry is None:
            return
        record = self.journal.record
        if not self.blocked:
            ir.async_delete_issue(self.runtime.hass, DOMAIN, self._issue_id)
            return
        placeholders = {"name": self.entry.title}
        if self.journal.error:
            reason = "storage"
        elif not record.matches(self.entry):
            reason = "binding"
        elif record.key == "eco_level":
            reason = "eco_level"
            placeholders["operation_id"] = record.operation_id
        elif record.key in ("ptc", "cooling"):
            reason = record.key
        elif record.key == "duration":
            reason = "duration"
        elif record.key == "boost" and record.requested is False:
            reason = "boost_stop_waiting"
        else:
            reason = "waiting"
        ir.async_create_issue(
            self.runtime.hass,
            DOMAIN,
            self._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=f"bde_control_{reason}",
            translation_placeholders=placeholders,
        )

    def _notify(self) -> None:
        self._update_issue()
        self.runtime._notify()
        self.runtime._notify_diagnostics()

    def _can_reconcile(self) -> bool:
        record = self.journal.record
        return (
            record is not None
            and record.unresolved
            and not self.journal.error
            and self.pending is None
            and not self._settling
            and self._bound()
            and not self.runtime.pending_input
            and record.matches(self.entry)
        )

    def _observe(self, data: bytes) -> None:
        if not self._can_reconcile():
            self._recovery.reset()
            return
        record = self.journal.record
        pinned = CONF_P2_BINDING in self.entry.options and binding_matches(self.entry)
        if record.key in ("ptc", "cooling", "duration"):
            # Neither stored selection can be recovered from cyclic values.
            return
        if record.key == "mode" and "mode" in self.permissions and self.reference:
            mode = self._mode_stream.stable_mode(time.monotonic())
            if mode and not self._unprocessed_input():
                # This confirms only the current operating mode, never the
                # earlier command, the fan setting or the stored permissions.
                self.runtime.hass.async_create_task(
                    self._resolve("passive", mode), eager_start=True
                )
            return
        reference_boost = record.key == "boost" and pinned
        snapshot = self._recovery.feed(
            data,
            time.monotonic(),
            self._delivery,
            reference_boost=reference_boost,
            reference_eco=record.key == "eco_level" and pinned,
        )
        if snapshot is None:
            return
        value = snapshot.setting(record.key, reference_boost=reference_boost)
        if value is None:
            return
        # A regular request is never an Eco selection. The independently
        # decoded 0196 must still be valid in this same Eco mode interval.
        method = "passive"
        if record.key == "eco_level":
            if self.runtime.eco_selection() != value:
                return
            method = "panel"
        # The recovery parser has seen this delivery. The telemetry decoder
        # may still be completing a split frame. Check only the socket here,
        # after _can_reconcile has checked the reader and before resolving.
        if socket_input_pending(self.runtime.writer):
            self._recovery.reset()
            return
        # Reconciliation never changes the original outcome to success.
        self.runtime.hass.async_create_task(
            self._resolve(method, value), eager_start=True
        )

    async def reconcile_eco(self, operation_id: str, level: int) -> None:
        """Check the operator's stored Eco selection against fresh demand."""
        record = self.journal.record
        sample = self._recovery.stable(time.monotonic())
        if (
            not self._can_reconcile()
            or record.key != "eco_level"
            or operation_id != record.operation_id
            or type(level) is not int
            or level not in ECO_LEVELS
            or sample is None
            or sample.mode not in ECO_MODES
            or sample.boost
            or sample.level != level
            or self.runtime.fan_observation.conflicts(level, time.monotonic())
        ):
            raise _error("mismatch")
        if self._unprocessed_input():
            self._recovery.reset()
            raise _error("mismatch")
        await self._resolve("manual", level)
        if self.journal.error:
            raise _error("storage")

    async def _resolve(self, method: str, value) -> None:
        # Start synchronously with the qualifying receive. Nobody may take
        # ownership of this session until the durable update has finished.
        self._settling = True
        self._idle.clear()
        try:
            await self.journal.resolve(method, value)
        except ValueError:
            # Keep telemetry running. The journal latches storage failures.
            pass
        finally:
            self._settling = False
            self._idle.set()
            self._recovery.reset()
            self._notify()

    def feed(
        self, data: bytes, received_at: float | None, *, batch: ReadBatch | None = None
    ) -> None:
        """Only an isolated trigger can reserve a slot. New input cancels it."""
        if self._turnaround is not None:
            self.abort()
            return
        empty_at = self._take_lead()
        previous_in_time = self._previous_read_in_time
        self._previous_read_in_time = False
        self._delivery = received_at
        # Check an earlier result once, before this batch replaces any
        # expired prerequisite (including 0196). The same batch may finish
        # a transaction with new fan feedback that is not yet in the cache.
        # observe_reservation still checks each frame for contradictions.
        if self._result is not None and not self._result_matches(self._result):
            self._result = None
        if (
            self.reference
            and self._action is None
            and ("mode" in self.permissions or self.auto_read)
        ):
            if received_at is None or self.runtime._clock_pending is not None:
                self._mode_stream = ModeStream()
            else:
                try:
                    self._mode_stream.observe(data, time.monotonic(), received_at)
                except ValueError:
                    self._mode_stream = ModeStream()
        if self.pending is None:
            if self.reference and self.runtime._clock_pending is None:
                if self._timer is None and self.entry is not None:
                    self._timer = asyncio.get_running_loop().call_later(
                        PASSIVE_TICK_SECONDS, self._timer_tick
                    )
                bundles = self._timing.bundles
                candidates = self._timing.candidates
                fast = self._timing.candidates_with_fast_processing
                started = time.monotonic()
                comparable = self._timing.feed(
                    data,
                    started,
                    clock=time.monotonic,
                    timer_active=self._timer is not None,
                    wall_time=wall_time(),
                    delivered_at=received_at,
                    ambiguous=received_at is None,
                    batch=batch,
                )
                if self._probe is not None:
                    self._record_probe(
                        data,
                        received_at,
                        started,
                        time.monotonic(),
                        bundle=self._timing.bundles > bundles,
                        ready=self._timing.candidates > candidates,
                        fast=self._timing.candidates_with_fast_processing > fast,
                        comparable=comparable,
                    )
            if self.journal.blocked and not self.journal.error:
                self._observe(data)
            return
        if self.pending.done():
            return
        if self._action is None:
            if isinstance(self._reserving, (HeatPermission, PanelChange)):
                # The telemetry decoder intentionally skips 023F/028F and
                # ACKs. Do not lose an intervention during journal I/O.
                frames = P2Sequence.complete_frames(data)
                if received_at is None or not frames:
                    self.abort()
                for frame in frames:
                    self.observe_reservation(frame)
            return
        writer, action = self._writer, self._action
        try:
            # A ready Future can spend time waiting on the event loop. Never
            # re-date the trigger, direct reply or closing frame at resumption.
            now = time.monotonic()
            # Delivery must follow the actual request. A queued reply can
            # otherwise predate dispatch while still following the trigger.
            if received_at is None or (
                self._last_request is not None and not self._last_request < received_at
            ):
                self.abort()
                return
            if self.runtime.writer is not writer or not self._allowed(action.key):
                self.abort()
                return
            if not (
                action.rolling_mode and self._set_started
            ) and not bde_operating_conditions(self.runtime, action.key):
                self.abort()
                return
            if self._last_request is None:
                action.observe_pause(now, received_at, data)
            # An isolated trigger arrived inside its slot but the short HA
            # queue consumed the rest. Never extend the slot or reuse it.
            queued_past_slot = (
                empty_at is not None
                and previous_in_time
                and empty_at <= received_at < empty_at + SEND_BUDGET <= now
                and now < received_at + SEND_BUDGET
                and data.startswith(CYCLE_START)
            )
            # A stale empty-input sample cannot grant this slot. A standalone
            # query or still-unsent SET can observe it without transmitting.
            if (
                previous_in_time
                and empty_at is not None
                and empty_at <= received_at <= now
                and now >= empty_at + SEND_BUDGET
                and data.startswith(CYCLE_START)
                and (
                    isinstance(action, SelectionRead)
                    or (
                        now < received_at + SEND_BUDGET and action.can_wait_for_set(now)
                    )
                )
            ):
                queued_past_slot = True
            if action.rolling_mode:
                # The passive observer never supplies a socket sample. Skip
                # any lead that arrived before the action or missed its turn.
                queued_past_slot = (
                    not previous_in_time
                    or empty_at is None
                    or not empty_at <= received_at <= now < empty_at + SEND_BUDGET
                )
            frame = action.feed(
                data, now, delivered_at=received_at, queued_past_slot=queued_past_slot
            )
            if (
                self._mode_read is not None
                and not self._mode_read.done()
                and isinstance(action, PanelChange)
                and action.mode_readback is not None
            ):
                self._mode_read.set_result(None)
            if action.confirmed:
                timely = now <= time.monotonic() < action.deadline
                if timely and action.requested is not None:
                    # The caller can be cancelled after this delivery but
                    # before its task resumes. Keep the verified outcome for
                    # the journal even when execute() discards the receipt.
                    self._remember_result(action, self.command_context, self._revision)
                    if action.key in ("ptc", "cooling") and not self._set_started:
                        self.status = "unchanged"
                        self.already_current = action.key
                    else:
                        self.confirmed += 1
                        self.status = "confirmed"
                self.pending.set_result(timely)
                return
            if frame is None and not (queued_past_slot and action.waiting_for_baseline):
                if self._silence_timer is None:
                    self._watch_silence(action)
                lead_request = mode_lead if action.rolling_mode else is_lead_request
                if lead_request(data):
                    self._lead = _TriggerLead(self, received_at)
                return
            # A zero-time readiness check consumes no bytes. Refuse when
            # another frame is already queued or output could be deferred.
            if not previous_in_time:
                self._reject_handoff(action, "previous_processing")
                return
            if empty_at is None:
                self._reject_handoff(action, "no_empty_sample")
                return
            if not empty_at <= received_at <= now:
                self._reject_handoff(action, "timing_order")
                return
            if self.runtime.pending_input:
                self._reject_handoff(action, "pending_input")
                return
            try:
                sock = writer.get_extra_info("socket")
                ready = (
                    sock is not None
                    and select([sock], [sock], [sock], 0) == ([], [sock], [])
                    and writer.transport.get_write_buffer_size() == 0
                )
            except (
                AttributeError,
                OSError,
                TypeError,
                ValueError,
                OverflowError,
                RuntimeError,
            ):
                ready = False
            if not ready:
                self._reject_handoff(action, "transport_not_ready")
                return
            if frame is None:
                # The gate consumed the trigger, with no reply reservation.
                # Keep the delay separate from any later handoff failure.
                self._baseline_wait = (
                    self.journal.record.operation_id,
                    {
                        "before_delivery": round((received_at - empty_at) * 1e6, 3),
                        "queue": round((now - received_at) * 1e6, 3),
                    },
                )
                return
            dispatch = action.dispatch_time(
                empty_at, now, time.monotonic, delivered_at=received_at
            )
            if self.pending.done():
                return
            if dispatch is None:
                if (
                    (self._last_request is None or action.rolling_mode)
                    and action.transmission_limit() is not None
                    and now <= time.monotonic() < action.deadline
                ):
                    self._skip_unsent_slot(action)
                    return
                self._reject_handoff(action, "time_budget")
                return
            self._schedule_turnaround(action, writer, frame, dispatch)
        except FeedbackMismatch as err:
            if err.field in ("ptc", "cooling"):
                self._display_cache.pop(err.field, None)
                self._last_choices = None
            self._conflict = err.field
            self.abort()
        except ValueError, OSError, RuntimeError, AttributeError, TypeError:
            self.abort()

    async def _wait_for_panel(self, action: PanelChange) -> bool:
        """Never wait past the last feasible first read for a panel change."""
        latest = action.latest_pre_read()
        if latest is None:
            return await self.pending

        def expire_unsent() -> None:
            if self._last_request is None:
                self._reject_handoff(action, "no_window")

        timer = asyncio.get_running_loop().call_later(
            max(0, latest - time.monotonic()), expire_unsent
        )
        try:
            return await self.pending
        finally:
            timer.cancel()

    def _skip_unsent_slot(self, action) -> None:
        # No packet was handed to the socket. Keep observing this exact
        # operation, its baseline, sequence, permissions and original deadline.
        action.discard_unsent_slot()
        if self._last_request is None:
            self._skipped_slots += 1

    def _schedule_turnaround(self, action, writer, frame, reserved) -> None:
        # Wake one timer tick early. The final millisecond yields to HA
        # between checks and cannot move either transmission boundary.
        delay = max(0, reserved + _TURNAROUND - 0.001 - time.monotonic())
        self._turnaround = asyncio.get_running_loop().call_later(
            delay, self._send_reserved, action, writer, frame, reserved
        )

    def _send_reserved(self, action, writer, frame: bytes, reserved: float) -> None:
        if self._action is not action or self._turnaround is None:
            return
        self._turnaround = None
        if self.pending is None or self.pending.done():
            return
        try:
            wake = time.monotonic()
            if not wake >= reserved:
                self._reject_handoff(action, "timing_order")
                return
            if wake < reserved + _TURNAROUND:
                self._turnaround = asyncio.get_running_loop().call_soon(
                    self._send_reserved, action, writer, frame, reserved
                )
                return
            if (
                self.runtime.writer is not writer
                or not self._allowed(action.key)
                or (
                    not (action.rolling_mode and self._set_started)
                    and not bde_operating_conditions(self.runtime, action.key)
                )
                or self._unprocessed_input()
                or writer.transport.get_write_buffer_size()
            ):
                self._reject_handoff(action, "pending_input")
                return
            sock = writer.get_extra_info("socket")
            if sock is None or select([sock], [sock], [sock], 0) != ([], [sock], []):
                self._reject_handoff(action, "transport_not_ready")
                return
            # Recheck the original command, authorization and step deadline.
            # A late callback cannot extend the prerequisite or readback period.
            limit = action.transmission_limit()
            now = time.monotonic()
            if (
                self.pending is None
                or self.pending.done()
                or self._action is not action
            ):
                return
            if limit is None or now > limit or now >= action.deadline:
                self._reject_handoff(action, "time_budget")
                return
            if not reserved + _TURNAROUND <= now < reserved + _MAX_TURNAROUND:
                if (
                    self._last_request is None or action.rolling_mode
                ) and now >= reserved + _MAX_TURNAROUND:
                    self._skip_unsent_slot(action)
                else:
                    self._reject_handoff(action, "time_budget")
                return
            self._write_frame(action, writer, frame, now)
        except (
            ValueError,
            OSError,
            RuntimeError,
            AttributeError,
            TypeError,
            OverflowError,
        ):
            self.abort()

    def _write_frame(self, action, writer, frame: bytes, dispatch: float) -> None:
        if self._refreshing and (
            not self.auto_read or not frame.startswith(b"\x10\x40\0")
        ):
            self.abort()
            return
        if frame[0] == 0x31:
            if action.key in ("mode", "ptc", "cooling", "duration"):
                self._display_cache.clear()
                self._refresh_due.clear()
            if action.rolling_mode:
                action.mark_write_attempted()
            self._set_started = True
            self.attempted += 1
        writer.write(frame)
        self._last_request = dispatch
        if frame[0] == 0x31:
            self._dispatch = dispatch
        self.sent_bytes += len(frame)
        self.runtime.application_bytes_sent += len(frame)
        if writer.transport.get_write_buffer_size():
            # Drop deferred output instead of flushing into another slot.
            self.abort()
            writer.transport.abort()
            return
        # Only a new request shortens the running timer. Keep timer
        # management out of the time-critical path before writer.write.
        self._watch_silence(action)
        if frame[0] == 0x31:
            # Notify only after the time-critical send is fully finished.
            asyncio.get_running_loop().call_soon(self.runtime._notify_diagnostics)

    def _panel_options(self) -> dict | None:
        """Describe only the reference BDE menu for a fresh regular mode."""
        if self._panel_report is None or not self._bound():
            return None
        mode = self.runtime.control_input("operating_mode")
        if mode is None or mode is not self._panel_report[0]:
            return None
        if "operating_mode" in self._panel_replies:
            _, reply = self._panel_replies["operating_mode"]
            if reply is None or reply.value != mode.value:
                return None
        panel = PanelSettings(mode.value)
        return {"mode": panel.mode, "choices": panel.menu_choices()}

    def permission_attributes(self) -> dict:
        """Only show a permission for a fresh, applicable panel question."""
        menu = self._panel_options()
        if menu is None:
            return {}
        choices = menu["choices"]
        if "ptc" in choices:
            choices["ptc"] = self.heat_readback()
        if "cooling" in choices:
            cooling = self.runtime.cooling_observation.snapshot(time.monotonic())
            if cooling and menu["mode"] == "comfort":
                choices["cooling"] = cooling["comfort_selection_at_readback"]
            if (
                self._last_choices
                and self._last_choices[0] == menu["mode"]
                and 0 <= time.monotonic() - self._last_choices[1] < STALE_SECONDS
                and self.cooling_readback() is self._last_choices[2].get("cooling")
            ):
                choices["cooling"] = self.cooling_readback()

        def display(field):
            if field not in choices:
                return "not_applicable"
            return {None: "unknown", True: "yes", False: "no"}[choices[field]]

        return {"heat_elements": display("ptc"), "active_cooling": display("cooling")}

    def diagnostics(self) -> dict:
        record = self.journal.record if self.pending is None else None
        # Never combine a failed reservation with a previous operation's ID.
        # A failed final save, by contrast, leaves this reservation unresolved.
        if self.journal.error and record and not record.unresolved:
            record = None
        status = record.status if record else self.status
        extra = {}
        if self.auto_read:
            extra["auto_read"] = {
                "pending": self._refreshing,
                "age_seconds": {
                    k: int(time.monotonic() - at)
                    for k, (at, _) in self._display_cache.items()
                },
            }
        if (
            self._baseline_wait
            and record
            and not self.journal.error
            and record.operation_id == self._baseline_wait[0]
            and self.entry is not None
            and record.matches(self.entry)
        ):
            extra["boost_baseline_wait_us"] = self._baseline_wait[1].copy()
        return {
            **extra,
            "already_current": self.already_current,
            "panel_options": self._panel_options(),
            "mode_refusal": self._refusal.mode_details if self._refusal else None,
            "panel_conflict": self._refusal.panel_conflict if self._refusal else None,
            "timing": self.receive_timing(),
            "blocked": self.blocked,
            "storage_error": self.journal.error,
            "operation_id": record.operation_id if record else None,
            **self._handoff_details(record, diagnostics=True),
            "skipped_initial_slots": self._skipped_slots,
            "handoff_rejections": {
                step: counts.copy() for step, counts in self._handoff_counts.items()
            },
            "missing_confirmation": record.missing_confirmation if record else None,
            "conflict": record.conflict if record else None,
            "resolution": record.resolution if record else None,
            "observed": record.observed if record else None,
            "requested": record.requested if record else None,
            "previous": record.previous if record else None,
            "enabled": sorted(self.permissions),
            "last_setting": self.last_key,
            "status": "pending" if self.pending is not None else status,
            "reservations_started": self.reservations_started,
            "settings_attempted": self.attempted,
            "settings_confirmed": self.confirmed,
            "bytes_sent": self.sent_bytes,
        }
