"""One explicit P2 operation on the current receiver, with no background queue."""

import asyncio
import struct
import time
from dataclasses import dataclass
from select import select
from time import time as wall_time

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from .bde_controls import bde_current_value, bde_operating_conditions, bde_permissions
from .bde_journal import BdeJournal
from .const import (
    BDE_CONTROL_OPTIONS,
    CONF_P2_BINDING,
    CONF_P2_REFERENCE_DISPLAY,
    DOMAIN,
    PROFILE,
    STALE_SECONDS,
)
from .endpoint import owns_endpoint
from .hesp.bde_feedback import operating_context
from .hesp.bde_mode import ModeRejected, PanelSettings, plan_change
from .hesp.bde_recovery import DeliveryRecovery
from .hesp.bde_timing import BdeTiming
from .hesp.bde_transaction import TIMEOUT, BdeTransaction, FeedbackMismatch
from .hesp.bde_window import MIN_LEAD_MS, SEND_BUDGET
from .hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    BDE_TARGET_KEY,
    Reading,
)
from .hesp.transport import ReadBatch
from .p2_binding import binding_matches

# A newer direct reply can contradict a periodic setting. Stored Eco choice
# (0196) has its own guard and is not the requested or the actual fan level.
_PANEL_SETTINGS = {
    BDE_MODE_KEY: "operating_mode",
    BDE_BOOST_KEY: "intensive_ventilation",
    BDE_TARGET_KEY: "target_temperature",
    BDE_FAN_POINTS[0x019D]: "fan_level",
    BDE_FAN_POINTS[0x0192]: "controller_fan_level",
}


def _error(reason: str) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN, translation_key=f"bde_control_{reason}"
    )


@dataclass(frozen=True, slots=True)
class _Refusal:
    """Unsent request, independent of the last journalled operation."""

    key: str
    mode_details: dict | None = None
    panel_conflict: str | None = None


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


@dataclass(frozen=True, slots=True)
class _ActionResult:
    """One successful HA step. Never restored from the device or the journal."""

    context_id: str
    user_id: str | None
    action: BdeTransaction
    status: str
    revision: P2EntryRevision
    finished: float


class BdeSession:
    """Bind the transaction lifetime to one connection and one authorization."""

    def __init__(self, runtime, reference: bool) -> None:
        self.runtime = runtime
        self.reference = reference and runtime.profile == PROFILE
        self.entry = None
        self._identity = None
        self.permissions = frozenset()
        self.pending = None
        self._revision: P2EntryRevision | None = None
        self._reserving: BdeTransaction | None = None
        self._conflict: str | None = None
        self.command_context: Context | None = None
        self._result: _ActionResult | None = None
        self._panel_replies: dict[str, tuple[float, Reading | None]] = {}
        self._complete_fan_reports: set[str] = set()
        self._action = self._writer = None
        self.attempted = self.confirmed = self.sent_bytes = 0
        self.status = "idle"
        self.last_key = None
        self.already_current = None
        self._refusal: _Refusal | None = None
        self._set_started = False
        self._dispatch: float | None = None
        self._last_request: float | None = None
        self._previous_read_in_time = False
        self._delivery: float | None = None

        self.journal = BdeJournal()
        self._recovery = DeliveryRecovery()
        self._timer: asyncio.TimerHandle | None = None
        self._silence_timer: asyncio.TimerHandle | None = None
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
        self._result = None
        self._panel_replies.clear()
        self._complete_fan_reports.clear()
        self.abort()
        self._previous_read_in_time = False
        self._delivery = None
        self._refusal = None
        self._recovery.reset()
        self.interrupt_timing()
        self._timing = BdeTiming()

    def interrupt_timing(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._timing.interrupt()

    def _timer_tick(self) -> None:
        # A local timer only, without any socket operation, entity update
        # or retained samples. Never run this timer during a command.
        self._timing.timer_tick(time.monotonic())
        self._timer = asyncio.get_running_loop().call_later(0.1, self._timer_tick)

    def receive_timing(self) -> dict | None:
        """Return passive counters without building an export of stored captures."""
        return self._timing.diagnostics() if self.reference else None

    def recent_timing(self) -> dict | None:
        """A command or clock operation cannot continue a passive series."""
        if (
            not self.reference
            or not self.runtime.connected
            or self.runtime.receiver_closed
            or self.runtime.pending_input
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
        if self.pending is not None:
            return ("confirming" if self._set_started else "preparing"), self.last_key
        record = self.journal.record
        if record and (self.entry is None or not record.matches(self.entry)):
            return ("binding_error", None) if record.unresolved else ("idle", None)
        if self.blocked:
            return "unconfirmed", self.last_key
        if self._refusal:
            return "refused", self._refusal.key
        if self.already_current:
            return "unchanged", self.already_current
        if record and record.resolution:
            return "reconciled", record.key
        return self.status, self.last_key

    def configure(self, permissions: frozenset[str]) -> None:
        granted = (
            frozenset(BDE_CONTROL_OPTIONS).intersection(permissions)
            if self.reference
            else frozenset()
        )
        if self.permissions != granted:
            self.abort()
            self._refusal = None
        self.permissions = granted

    def _bound(self) -> bool:
        rt, entry = self.runtime, self.entry
        return (
            self.reference
            and rt.profile == PROFILE
            and entry is not None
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
            and (self._revision is None or self._revision.matches(self.entry))
            and key in self.permissions
            and key in bde_permissions(self.entry)
            and self.runtime._clock_pending is None
            and not self.runtime.clock.journal.blocked
        )

    def abort(self, key: str | None = None) -> None:
        """Stop the current operation, optionally only for its owning control."""
        if self._result and key in (None, self._result.action.key):
            self._result = None
        if key is not None and key != self.last_key:
            return
        if self.pending is not None and not self.pending.done():
            self._cancel_silence_timer()
            self.pending.set_result(False)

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
            self.abort()
            return
        self._silence_timer = asyncio.get_running_loop().call_later(
            left / 1_000_000_000, self._watch_silence, action
        )

    def observe_setting(
        self, source: str, readings: list[Reading], received: float | None, now: float
    ) -> None:
        """Track direct evidence arriving before a service call, in wire order."""
        if received is not None and not 0 <= now - received < STALE_SECONDS:
            received = None
        if source in ("controller_fan_level", "fan_controls"):
            # A rejected half of 00D7 leaves the older value in the sensor
            # cache. Never assemble a matching pair from different reports.
            if received is None or (source == "fan_controls" and len(readings) != 2):
                self._complete_fan_reports.discard(source)
                if self._result is not None and self._result.action.key == "boost":
                    self._result = None
            else:
                self._complete_fan_reports.add(source)
        if source == BDE_DURATION_KEY:
            if received is None:
                self._invalidate_ambiguous_reply(source)
            return
        if source not in _PANEL_SETTINGS and source not in self._panel_replies:
            return
        reading = next((r for r in readings if r.key == source), None)
        if setting := _PANEL_SETTINGS.get(source):
            # An ambiguous reply can block, never establish a new baseline.
            stamp = now if received is None else received
            previous = self._panel_replies.get(setting)
            if received is None or (
                previous is not None and previous[0] >= stamp and previous[1] != reading
            ):
                reading = None
            self._panel_replies[setting] = stamp, reading
            if reading is None:
                self._invalidate_ambiguous_reply(source)
        elif (
            received is not None
            and reading is not None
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
        if source == BDE_DURATION_KEY and action.key != "boost":
            return
        if source == BDE_FAN_POINTS[0x0196] and not action.guards_eco_selection(
            final=final
        ):
            return
        self.abort()

    def _boost_conflict(self, active: bool) -> str | None:
        """Check the same 0208 and 00D7 as the transaction, never a derived stage."""
        expected = operating_context("boost", active)
        status = self.runtime.validated_input("raw_0208")
        if (
            "controller_fan_level" not in self._complete_fan_reports
            or status is None
            or status.value != expected["stage"].hex()
        ):
            return "controller_fan_level"
        supply = self.runtime.validated_input("fan_supply_control")
        extract = self.runtime.validated_input("fan_extract_control")
        if (
            "fan_controls" not in self._complete_fan_reports
            or supply is None
            or extract is None
            or (supply.value, extract.value) != struct.unpack("<ff", expected["drive"])
        ):
            return "fan_controls"
        return None

    def _panel_conflict(self, key: str, unchanged: bool, current) -> str | None:
        if unchanged and (
            self.runtime.pending_input or self.runtime.decoder.incomplete_reading
        ):
            return "pending_input"
        if (
            key == "mode"
            and unchanged
            and current == "eco_winter"
            and self.runtime.fan_observation.conflicts(3, time.monotonic())
        ):
            return "eco_level"
        for source, (_, reply) in self._panel_replies.items():
            if reply is None:
                return source
            if source == "controller_fan_level":
                # Never substitute fan demand or a derived level for 0192.
                level, basis = self.runtime.controller_fan_level(time.monotonic())
                if basis != "reported_status_word" or reply.value != level:
                    return source
            else:
                regular = self.runtime.validated_input(source)
                if regular is None or reply.value != regular.value:
                    return source
        if unchanged and key == "boost":
            return self._boost_conflict(current)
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

    def _remember_result(self, action: BdeTransaction, context: Context | None) -> None:
        # Observe counterexamples immediately, including while the journal
        # is closing. consume_result also checks the terminal journal status.
        if context is not None:
            self._result = _ActionResult(
                context.id,
                context.user_id,
                action,
                "confirmed" if action.confirmed else "unchanged",
                self._revision or P2EntryRevision(self.entry),
                time.monotonic(),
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
            or self.runtime.pending_input
            or self.runtime.decoder.incomplete_reading
            or bde_current_value(self.runtime, key) != value
            or (key == "boost" and self._boost_conflict(value))
            or (key == "eco_level" and self.runtime.eco_selection() != value)
        ):
            return None
        return {"setting": key, "status": result.status, "value": actual}

    async def execute(self, key: str, value, *, context: Context | None = None) -> None:
        self._result = None
        try:
            action = BdeTransaction(key, value, time.monotonic())
        except ValueError as exc:
            raise _error("invalid") from exc
        if self.pending is not None or not self._allowed(key):
            raise _error("busy")
        if self.blocked:
            raise _error("blocked")
        current = bde_current_value(self.runtime, key)
        if current is None:
            raise _error("unavailable")
        self._refusal = None
        if key == "eco_level" and (
            self.runtime.fan_observation.conflicts(current, time.monotonic())
            or (current == value and self.runtime.eco_selection() != value)
        ):
            self.already_current = None
            self._refusal = _Refusal(key)
            self._notify_outcome(context)
            raise _error("eco_unknown")
        # A mode SET can have side effects even though the frame itself
        # contains no PTC or cooling field. The recorded 0191/020A changes
        # have no independent before/after record of either stored option.
        # Check before reserving the journal or requesting any readback.
        if key == "mode":
            try:
                plan_change(
                    PanelSettings(current),
                    {"mode": value},
                    self.permissions,
                    verified={},
                )
            except ModeRejected as exc:
                self.already_current = None
                self._refusal = _Refusal(
                    key,
                    {
                        "from": current,
                        "to": value,
                        "reason": exc.reason,
                        "permissions": list(exc.fields),
                        "status": "not_sent",
                    },
                )
                self._notify_outcome(context)
                raise _error("mode_preservation") from exc
        if conflict := self._panel_conflict(key, current == value, current):
            self.already_current = None
            self._refusal = _Refusal(key, panel_conflict=conflict)
            self._notify_outcome(context)
            raise _error("panel_conflict")
        if current == value:
            self.already_current = key
            self._remember_result(action, context)
            self._notify_outcome(context)
            return

        self.already_current = None
        self.interrupt_timing()
        self._idle.clear()
        self._writer = self.runtime.writer
        self.last_key = key
        self._set_started = False
        self._dispatch = None
        self._last_request = None
        self._conflict = None
        self._reserving = action
        self.command_context = context
        self._revision = P2EntryRevision(self.entry)
        self.pending = asyncio.get_running_loop().create_future()
        self.status = "pending"
        try:
            self.runtime._notify_diagnostics()
            try:
                async with asyncio.timeout(TIMEOUT):
                    # No packet can be sent while persistence yields to HA.
                    # Reserve before collecting timing evidence, not in a slot.
                    await self.journal.reserve(self.entry, key, value, current)
                    self._reserving = None
                    if (
                        not self.pending.done()
                        and self.runtime.writer is self._writer
                        and self._allowed(key)
                        and bde_current_value(self.runtime, key) == current
                        and not (
                            key == "eco_level"
                            and self.runtime.fan_observation.conflicts(
                                current, time.monotonic()
                            )
                        )
                    ):
                        self._action = action
                        if await self.pending:
                            self.confirmed += 1
                            self.status = "confirmed"
                            return
            except TimeoutError:
                pass
            except ValueError as exc:
                raise _error("storage") from exc
            raise _error("unconfirmed" if self._set_started else "aborted")
        finally:
            self._cancel_silence_timer()
            self._reserving = None
            writer = self._writer
            self._action = self._writer = None
            if self.status == "pending":
                self.status = "unconfirmed" if self._set_started else "aborted"
            try:
                if self.journal.blocked and not self.journal.error:
                    missing = None
                    if self.status == "unconfirmed":
                        missing = action.missing_confirmation or "unknown"
                    await self.journal.finish(
                        self.status, missing, conflict=self._conflict
                    )
                    if (
                        self.status == "confirmed"
                        and action.key == "boost"
                        and self.runtime.writer is writer
                    ):
                        if action.confirmed_boost:
                            self.runtime.confirm_boost_start(*action.confirmed_boost)
                        if receipt := action.boost_receipt(self._dispatch):
                            self.runtime.boost_response.bind(
                                self.journal.record.operation_id, receipt
                            )
            except ValueError as exc:
                raise _error("storage") from exc
            finally:
                self.pending = None
                self._revision = None
                self._idle.set()
                self._recovery.reset()
                try:
                    self._notify()
                finally:
                    self.command_context = None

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
        snapshot = self._recovery.feed(
            data,
            time.monotonic(),
            self._delivery,
            reference_boost=record.key == "boost" and pinned,
            reference_eco=record.key == "eco_level" and pinned,
        )
        if snapshot is None or (value := snapshot.setting(record.key)) is None:
            return
        # A regular request is never an Eco selection. The independently
        # decoded 0196 must still be valid in this same Eco Winter interval.
        method = "passive"
        if record.key == "eco_level":
            if self.runtime.eco_selection() != value:
                return
            method = "panel"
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
            or level not in (2, 3)
            or sample is None
            or sample.mode != "eco_winter"
            or sample.boost
            or sample.level != level
            or self.runtime.fan_observation.conflicts(level, time.monotonic())
        ):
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
        """Never await between receiving an isolated trigger and using its slot."""
        previous_in_time = self._previous_read_in_time
        self._previous_read_in_time = False
        self._delivery = received_at
        if self.pending is None:
            if self.reference and self.runtime._clock_pending is None:
                if self._timer is None and self.entry is not None:
                    self._timer = asyncio.get_running_loop().call_later(
                        0.1, self._timer_tick
                    )
                self._timing.feed(
                    data,
                    time.monotonic(),
                    clock=time.monotonic,
                    timer_active=self._timer is not None,
                    wall_time=wall_time(),
                    delivered_at=received_at,
                    ambiguous=received_at is None,
                    batch=batch,
                )
            if self.journal.blocked and not self.journal.error:
                self._observe(data)
            return
        if self.pending.done() or self._action is None:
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
            if not bde_operating_conditions(self.runtime, action.key):
                self.abort()
                return
            frame = action.feed(data, now, delivered_at=received_at)
            if action.confirmed:
                timely = now <= time.monotonic() < action.deadline
                if timely:
                    self._remember_result(action, self.command_context)
                self.pending.set_result(timely)
                return
            if frame is None:
                if self._silence_timer is None:
                    self._watch_silence(action)
                return
            # A zero-time readiness check consumes no bytes. Refuse when
            # another frame is already queued or output could be deferred.
            sock = writer.get_extra_info("socket")
            if (
                not previous_in_time
                or sock is None
                or select([sock], [sock], [sock], 0) != ([], [sock], [])
                or writer.transport.get_write_buffer_size() != 0
            ):
                self.abort()
                return
            dispatch = time.monotonic()
            if (
                self.pending.done()
                or not received_at <= now <= dispatch < received_at + SEND_BUDGET
                or not action.has_send_budget(dispatch)
            ):
                self.abort()
                return
            if frame[0] == 0x31:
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
        except FeedbackMismatch as err:
            self._conflict = err.field
            self.abort()
        except ValueError, OSError, RuntimeError, AttributeError, TypeError:
            self.abort()

    def diagnostics(self) -> dict:
        record = self.journal.record if self.pending is None else None
        return {
            "already_current": self.already_current,
            "mode_refusal": self._refusal.mode_details if self._refusal else None,
            "panel_conflict": self._refusal.panel_conflict if self._refusal else None,
            "timing": self.receive_timing(),
            "blocked": self.blocked,
            "storage_error": self.journal.error,
            "operation_id": record.operation_id if record else None,
            "missing_confirmation": record.missing_confirmation if record else None,
            "conflict": record.conflict if record else None,
            "resolution": record.resolution if record else None,
            "observed": record.observed if record else None,
            "requested": record.requested if record else None,
            "previous": record.previous if record else None,
            "enabled": sorted(self.permissions),
            "last_setting": self.last_key,
            "status": self.status,
            "settings_attempted": self.attempted,
            "settings_confirmed": self.confirmed,
            "bytes_sent": self.sent_bytes,
        }
