"""Preparation of durable, bounded single-register T300 command transactions.

Only explicit control setup constructs this controller. Passing the default
native ModbusUnit directly fails before I/O; the strict owner requires a
completed exclusive setup handover and a durable write guard. The explicit HA
clock action can correct H201 only. Reconciliation remains read-only.
"""

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from .t300_clock_qualification import (
    BERLIN,
    MAX_SECONDS,
    CalendarObservation,
    ClockCheck,
    ClockMinuteResult,
    before_deadline,
    calendar_words,
    clock_time_intent,
    read_block_calendar,
    read_calendar,
)
from .t300_clock_qualification import (
    CAPABILITY as CLOCK_MINUTE,
)
from .t300_settings import SETTINGS

if TYPE_CHECKING:
    from .t300_write_guard import T300WriteGuard

from .t300_write_plan import (
    SingleRegisterIntent,
    WriteRange,
    propose_clock,
    propose_d04,
    propose_target_temperature,
)

CAPABILITIES = frozenset(SETTINGS)
_ERROR_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
# Local handoff limit including the port's normal 100 ms spacing. A delayed
# event loop must not spend the entire preflight budget on a stale target.
_TARGET_HANDOFF_NS = 200_000_000


def _error_code(error: Exception) -> str:
    code = getattr(error, "error_code", None)
    if isinstance(code, str) and _ERROR_CODE.fullmatch(code):
        return code
    name = type(error).__name__
    return name if _ERROR_CODE.fullmatch(name) else "command_error"


class SingleFramePort(Protocol):
    """A future adapter must provide evidence for its single-frame guarantee."""

    single_frame_writes_verified: bool

    async def read_input_registers(self, address: int, count: int) -> list[int]: ...
    async def read_holding_registers(self, address: int, count: int) -> list[int]: ...
    async def write_register_once(
        self,
        address: int,
        value: int,
        *,
        before_dispatch: Callable[[], None] | None = None,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class WritePolicy:
    """An explicit allowlist; enabling it is not evidence about the hardware."""

    enabled: bool = False
    allowed_capabilities: frozenset[str] = frozenset()
    temperature_range: WriteRange | None = None

    def __post_init__(self) -> None:
        if (
            type(self.enabled) is not bool
            or type(self.allowed_capabilities) is not frozenset
            or not self.allowed_capabilities <= CAPABILITIES
            or (
                self.temperature_range is not None
                and not isinstance(self.temperature_range, WriteRange)
            )
        ):
            raise ValueError("invalid_t300_write_policy")


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Backend-level observations, not original frames or a cycle-success claim."""

    status: str
    capability: str
    address: int
    requested_raw: int
    before_raw: int
    after_raw: int | None
    write_attempted: bool | None
    acknowledged: bool
    error_code: str | None = None
    operation_id: str | None = None


class CommandRejected(ValueError):
    """A bounded refusal before the write operation starts."""


@dataclass(frozen=True, slots=True)
class _WriteWindow:
    """Local admission limits. They are not timing claims about the tank."""

    key: str
    requested_ns: int
    preflight_ns: int

    def check(self, target_read_ns: int | None = None) -> None:
        now = time.monotonic_ns()
        if not self.requested_ns <= self.preflight_ns <= now:
            raise CommandRejected(f"t300_{self.key}_preflight_expired")
        if now - self.requested_ns >= 30_000_000_000:
            raise CommandRejected(f"t300_{self.key}_request_expired")
        if now - self.preflight_ns >= 2_000_000_000:
            raise CommandRejected(f"t300_{self.key}_preflight_expired")
        if target_read_ns is not None and (
            target_read_ns < self.preflight_ns
            or not 0 <= now - target_read_ns < _TARGET_HANDOFF_NS
        ):
            raise CommandRejected(f"t300_{self.key}_preflight_expired")


@dataclass(slots=True)
class _DispatchCheck:
    """One synchronous final decision, after the port's own admission wait."""

    validate: Callable[[], None]
    reached: bool = False
    refusal: CommandRejected | None = None
    closed: bool = False

    def __call__(self) -> None:
        if self.closed:
            raise CommandRejected("t300_invalid_dispatch")
        try:
            if self.reached or self.refusal is not None:
                raise CommandRejected("t300_invalid_dispatch")
            self.validate()
        except CommandRejected as rejected:
            self.refusal = rejected
            raise
        self.reached = True


class CommandUnconfirmed(RuntimeError):
    """The latest write outcome requires explicit read-only reconciliation."""

    def __init__(self, result: CommandResult | ClockMinuteResult) -> None:
        self.result = result
        super().__init__(result.status)


def _word(words: list[int], *, count: int = 1, offset: int = 0) -> int:
    """Extract one register only from a complete response."""
    if (
        not isinstance(words, list)
        or len(words) != count
        or not 0 <= offset < count
        or type(words[offset]) is not int
        or not 0 <= words[offset] < 0xFFFE
    ):
        raise ValueError("invalid_command_readback")
    return words[offset]


def pending_register(pending: dict) -> CommandResult:
    """Recover a validated single-register intent without inferring an ACK."""
    if pending["intent"]["capability"] not in SETTINGS:
        raise CommandRejected("t300_typed_clock_reconciliation_required")
    intent = pending["intent"]
    return CommandResult(
        "outcome_unconfirmed",
        intent["capability"],
        intent["address"],
        intent["requested_raw"],
        intent["before_raw"],
        None,
        None,
        False,
        "pending_durable_intent",
        pending["operation_id"],
    )


def validate_register_expectation(previous: CommandResult, expected_raw: int) -> None:
    """Reject the wrong display or an impossible value before any device I/O."""
    setting = SETTINGS.get(previous.capability)
    if (
        setting is None
        or setting.address != previous.address
        or not setting.valid_read(expected_raw)
    ):
        raise CommandRejected("invalid_expected_reconciliation_value")


def readback_source_check(port, check_current, *, clock=False):
    """Keep the menu or both D06 copies on one connection and firmware proof."""
    return _source_check(
        port,
        "t300_clock_reconciliation_read_failed"
        if clock
        else "t300_reconciliation_read_failed",
        check_current,
    )


def _source_check(port, failure, check_current=None):
    """Bind the full operation, including its wait, to a single source.

    The native SDK does not expose a firmware epoch. The strict port may
    establish its first proof with the explicit I81 read. Once observed,
    even a replacement by another 0038 proof invalidates this comparison.
    """
    generation = getattr(port, "generation", None)
    missing = object()
    firmware = getattr(port, "clock_firmware_epoch", missing)

    def check(*, before_firmware=False):
        nonlocal firmware
        if check_current is not None:
            check_current()
        current = getattr(port, "clock_firmware_epoch", missing)
        if firmware is None:
            firmware = current
        if (
            getattr(port, "generation", None) != generation
            or (firmware is None and not before_firmware)
            or current is not firmware
        ):
            raise CommandRejected(failure)

    return check


async def reconcile_register_readback(
    previous: CommandResult, expected_raw: int, after: int, guard: T300WriteGuard | None
) -> CommandResult:
    """Persist an explicit observation while the caller owns the operation lock."""
    if after != expected_raw:
        raise CommandRejected("t300_reconciliation_value_changed")
    if guard is not None:
        try:
            await guard.resolve(
                previous.operation_id,
                {
                    "after_raw": after,
                    "acknowledged": False,
                    "error_code": "explicit_read_reconciliation",
                },
                kind="reconciled",
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            raise CommandRejected("t300_reconciliation_not_saved") from None
    return _reconciled_register_result(previous, after)


def _reconciled_register_result(previous: CommandResult, after: int) -> CommandResult:
    return CommandResult(
        "explicitly_reconciled",
        previous.capability,
        previous.address,
        previous.requested_raw,
        previous.before_raw,
        after,
        False,
        previous.acknowledged,
        previous.error_code,
        previous.operation_id,
    )


class T300Commands:
    """Serialize complete transactions with the existing owner's operation lock.

    This class never creates, reconnects or configures a connection, never
    writes F17, never retries a write and never performs a rollback. A supplied
    port's claim must be established independently before production wiring.
    """

    def __init__(
        self,
        port: SingleFramePort,
        operation_lock: asyncio.Lock,
        policy: WritePolicy,
        *,
        write_guard: T300WriteGuard | None = None,
        is_current: Callable[[], bool] | None = None,
        can_write: Callable[[], bool] | None = None,
        check_clock_request: Callable[[], None] | None = None,
        on_result: Callable[[CommandResult | ClockMinuteResult], None] | None = None,
        on_uncertain_register: Callable[[str], None] | None = None,
        on_before_change: Callable[[str, int | None], None] | None = None,
        on_shared_setting: Callable[[str, int | None], None] | None = None,
        require_control: bool = False,
    ) -> None:
        if not isinstance(policy, WritePolicy):
            raise ValueError("invalid_t300_write_policy")
        self.port = port
        self.operation_lock = operation_lock
        self.write_guard = write_guard
        self._is_current = is_current or (lambda: True)
        self._can_write = can_write or (lambda: True)
        self._check_clock_request = check_clock_request or (lambda: None)
        self._on_result = on_result
        self._on_uncertain_register = on_uncertain_register
        self._on_before_change = on_before_change
        self._on_shared_setting = on_shared_setting
        self._require_control = require_control
        self._controls: dict[str, Callable[[], bool]] = {}
        self._observations: dict[str, tuple[int, bool | float | None]] = {}
        self._closed = False
        self._generation = 0
        self.policy = policy
        self.last_result: CommandResult | ClockMinuteResult | None = None
        self.last_clock_check: ClockCheck | None = None
        self._unconfirmed: CommandResult | ClockMinuteResult | None = None

    @property
    def policy(self) -> WritePolicy:
        return self._policy

    @policy.setter
    def policy(self, value: WritePolicy) -> None:
        if not isinstance(value, WritePolicy):
            raise ValueError("invalid_t300_write_policy")
        self._policy = value
        self._generation += 1

    @property
    def inhibited(self) -> bool:
        return (
            self._closed
            or self._unconfirmed is not None
            or self.write_guard is None
            or not self.write_guard.ready
            or self.write_guard.pending is not None
            or self._can_write() is not True
        )

    def close(self) -> None:
        """Revoke queued work synchronously, before waiting for an owner's lock."""
        self._closed = True
        self._generation += 1

    def revoke_intents(self) -> None:
        """Discard queued requests without changing policy or write uncertainty."""
        self._generation += 1

    def observe_setting(self, capability: str, value: bool | float | None) -> None:
        """Invalidate only requests queued before a change, including A → B → A."""
        previous = self._observations.get(capability)
        if previous is None or previous[1] != value:
            revision = 1 if previous is None else previous[0] + 1
            self._observations[capability] = (revision, value)

    def bind_control(
        self, capability: str, current: Callable[[], bool]
    ) -> Callable[[], None]:
        """Bind the lifetime of one HA entity without affecting other settings."""
        self._controls[capability] = current

        def remove() -> None:
            if self._controls.get(capability) is current:
                del self._controls[capability]

        return remove

    def _confirmed(
        self, result: CommandResult | ClockMinuteResult
    ) -> CommandResult | ClockMinuteResult:
        self.last_result = result
        if self._on_result is not None:
            self._on_result(result)
        return result

    def _lifecycle_gate(self, generation: int) -> None:
        if self._closed or self._is_current() is not True:
            raise CommandRejected("t300_command_owner_unavailable")
        if generation != self._generation:
            raise CommandRejected("t300_command_intent_revoked")

    @property
    def _reference_control(self) -> str | None:
        return getattr(getattr(self.port, "config", None), "reference_control", None)

    def _intent(self, intent: SingleRegisterIntent) -> SingleRegisterIntent:
        if not isinstance(intent, SingleRegisterIntent):
            raise CommandRejected("unsupported_t300_write_intent")
        # Revalidate at the execution boundary instead of trusting cached fields.
        intent = SingleRegisterIntent(
            intent.capability, intent.raw_value, intent.write_range
        )
        if intent.capability == "legionella_config":
            return propose_d04(bool(intent.raw_value))
        if intent.capability != "target_temperature":
            if self._reference_control != "combined":
                raise CommandRejected("t300_write_capability_disabled")
            return intent
        limits = self.policy.temperature_range
        if limits is None or limits != intent.write_range:
            raise CommandRejected("unapproved_temperature_write_range")
        target = SETTINGS[intent.capability]
        if not target.valid_read(intent.raw_value) or (
            self._reference_control == "combined"
            and not target.valid_write(intent.raw_value)
        ):
            raise CommandRejected("t300_target_outside_readback_model")
        desired = Decimal(f"{intent.raw_value // 10}.{intent.raw_value % 10}")
        return propose_target_temperature(desired, write_range=limits)

    def _gate(
        self,
        intent: SingleRegisterIntent,
        generation: int,
        control: Callable[[], bool] | None,
        *,
        own_operation_id: str | None = None,
    ) -> None:
        if self._unconfirmed is not None:
            raise CommandRejected("t300_write_outcome_unconfirmed")
        if not self.policy.enabled:
            raise CommandRejected("t300_writes_disabled")
        capability = intent.capability
        if control is not None and (
            self._controls.get(capability) is not control or not control()
        ):
            raise CommandRejected("t300_command_intent_revoked")
        if capability not in self.policy.allowed_capabilities or (
            self._reference_control == "combined" and capability not in SETTINGS
        ):
            raise CommandRejected("t300_write_capability_disabled")
        if getattr(self.port, "single_frame_writes_verified", False) is not True:
            raise CommandRejected("t300_single_frame_transport_unverified")
        if not callable(getattr(self.port, "write_register_once", None)):
            raise CommandRejected("t300_single_frame_transport_unverified")
        self._lifecycle_gate(generation)
        if self._require_control and control is None:
            raise CommandRejected("t300_command_intent_revoked")
        if self._can_write() is not True:
            raise CommandRejected("t300_write_readiness_unavailable")
        if self.write_guard is None or not self.write_guard.ready:
            raise CommandRejected("t300_durable_write_guard_unavailable")
        pending = self.write_guard.pending
        if own_operation_id is not None and pending is None:
            raise CommandRejected("t300_durable_write_guard_unavailable")
        if pending is not None and pending["operation_id"] != own_operation_id:
            raise CommandRejected("t300_write_outcome_unconfirmed")

    async def _read_target(
        self, capability: str, generation: int, check_source: Callable[[], None]
    ) -> int:
        setting = SETTINGS[capability]
        # Combined and reference modes read the regular block even when
        # reconciling an intent from a different profile. Legacy Menu B also
        # permits a single H0 read and keeps its original transaction shape.
        control = self._reference_control
        if control and not (control == "target_temperature" and setting.address == 0):
            start, count = setting.block
        else:
            start, count = setting.address, 1
        words = await self.port.read_holding_registers(start, count)
        check_source()
        if (
            count > 1
            and isinstance(words, list)
            and len(words) == count
            and not self._closed
            and generation == self._generation
            and self._is_current()
        ):
            # H0–H3 and H9–H10 are shared even when a narrower profile
            # reconciles a previous command. A panel edit supersedes requests
            # for that word, even if the next block shows the old value again.
            # Only the addressed word can confirm the active operation.
            for key, other in SETTINGS.items():
                offset = other.address - start
                if key == capability or not 0 <= offset < count:
                    continue
                raw = words[offset] if other.valid_read(words[offset]) else None
                observed = other.decode(raw) if raw is not None else None
                self.observe_setting(key, observed)
                if self._on_shared_setting is not None:
                    self._on_shared_setting(key, raw)
        word = _word(words, count=count, offset=setting.address - start)
        if not setting.valid_read(word):
            raise ValueError("invalid_command_readback")
        return word

    async def _preflight(self, recheck: Callable[[], None]) -> None:
        if _word(await self.port.read_input_registers(81, 1)) != 38:
            raise CommandRejected("unsupported_t300_firmware")
        recheck()
        if _word(await self.port.read_holding_registers(39, 1)) != 1:
            raise CommandRejected("t300_modbus_write_not_enabled")
        recheck()

    def _report_interrupted_observation(
        self, capability: str, generation: int, observed: int | None
    ) -> None:
        """Publish only to the original owner without replacing the failure."""
        if (
            self._on_before_change is not None
            and not self._closed
            and self._generation == generation
            and self._is_current()
        ):
            self._on_before_change(capability, observed)

    async def _read_observation(
        self, capability: str, generation: int, check_source: Callable[[], None]
    ) -> int:
        """Invalidate only a failed target read during preflight or reconciliation."""
        try:
            return await self._read_target(capability, generation, check_source)
        except CommandRejected:
            raise
        except Exception, asyncio.CancelledError:
            self._report_interrupted_observation(capability, generation, None)
            raise

    def _unresolved(
        self,
        intent: SingleRegisterIntent,
        before: int,
        acknowledged: bool,
        error_code: str,
        after: int | None = None,
        *,
        operation_id: str | None = None,
        write_attempted: bool | None = True,
    ) -> CommandResult:
        result = CommandResult(
            "outcome_unconfirmed",
            intent.capability,
            intent.address,
            intent.raw_value,
            before,
            after,
            write_attempted,
            acknowledged,
            error_code,
            operation_id,
        )
        self._unconfirmed = self.last_result = result
        # Invalidate the previous display under the operation lock. Never
        # publish an unconfirmed readback as a successful command result.
        if (
            self._on_uncertain_register is not None
            and write_attempted is not False
            and not self._closed
            and self._is_current()
        ):
            self._on_uncertain_register(intent.capability)
        return result

    async def _arm(self, intent: SingleRegisterIntent, before: int) -> str:
        """Retain an unresolved reservation if persistence is interrupted."""
        try:
            return await self.write_guard.arm(
                {
                    "capability": intent.capability,
                    "address": intent.address,
                    "requested_raw": intent.raw_value,
                    "before_raw": before,
                    "source_id": intent.source_id,
                }
            )
        except Exception:
            raise CommandRejected("t300_durable_intent_not_saved") from None

    async def _close_unsent(self, operation_id: str, observed: int) -> None:
        """Only for this reservation, with a valid observation and no writer call."""
        try:
            await self.write_guard.resolve(
                operation_id,
                {
                    "after_raw": observed,
                    "acknowledged": False,
                    "error_code": "not_sent_preflight",
                },
                kind="reconciled",
            )
        except Exception:
            raise CommandRejected("t300_reconciliation_not_saved") from None

    async def apply(
        self, intent: SingleRegisterIntent, *, expected_before_raw: int | None = None
    ) -> CommandResult:
        intent = self._intent(intent)
        generation = self._generation
        # Snapshot before waiting. A replacement entity must never inherit
        # the previous entity's requests. Readback after dispatch stays active.
        control = self._controls.get(intent.capability)
        observation = self._observations.get(intent.capability)
        check_source = _source_check(self.port, "t300_command_source_changed")
        combined = self._reference_control == "combined"
        requested = time.monotonic_ns()
        if combined:
            setting = SETTINGS[intent.capability]
            if expected_before_raw is None or not setting.valid_write(
                expected_before_raw
            ):
                raise CommandRejected("invalid_expected_before_value")
        elif expected_before_raw is not None and (
            type(expected_before_raw) is not int
            or not 0 <= expected_before_raw < 0xFFFE
        ):
            raise CommandRejected("invalid_expected_before_value")
        async with self.operation_lock:
            intent = self._intent(intent)
            operation_id = None
            window = _WriteWindow(
                {"legionella_config": "d04", "target_temperature": "h0"}.get(
                    intent.capability, "setting"
                ),
                requested,
                time.monotonic_ns(),
            )
            target_read_ns = None

            def recheck(*, before_firmware=False) -> None:
                self._gate(intent, generation, control, own_operation_id=operation_id)
                check_source(before_firmware=before_firmware)
                if self._observations.get(intent.capability) != observation:
                    raise CommandRejected("t300_before_value_changed")
                window.check(target_read_ns)

            def received_baseline() -> None:
                nonlocal target_read_ns
                target_read_ns = time.monotonic_ns()
                check_source()

            before = None
            changed_before = False
            try:
                recheck(before_firmware=True)
                if self._require_control and expected_before_raw is None:
                    raise CommandRejected("invalid_expected_before_value")
                await self._preflight(recheck)
                # HA has an observed baseline. Reserve it before the final
                # FC03 so a panel change during disk I/O wins. Unchanged
                # requests still get one fresh read but need no reservation.
                if self._require_control and expected_before_raw != intent.raw_value:
                    operation_id = await self._arm(intent, expected_before_raw)
                    recheck()
                before = await self._read_observation(
                    intent.capability, generation, received_baseline
                )
                # The read can still belong to this receiver after HA disables
                # just its control. Keep the observation but give revocation
                # precedence over a competing value in the error response.
                changed_before = (
                    expected_before_raw is not None and before != expected_before_raw
                )
                recheck()
                if changed_before:
                    raise CommandRejected("t300_before_value_changed")
                if intent.capability == "target_temperature" and (
                    combined or self._reference_control == "target_temperature"
                ):
                    # A readable but out-of-range baseline is not an
                    # accepted Menu B setting. Never clamp it on write.
                    intent.write_range.raw_value(before / 10)
            except CommandRejected:
                if operation_id is not None and before is not None:
                    try:
                        await self._close_unsent(operation_id, before)
                    except CommandRejected, asyncio.CancelledError:
                        # The panel edit was observed even if the durable
                        # reservation could not close. Never settle or retry it.
                        if changed_before:
                            self._report_interrupted_observation(
                                intent.capability, generation, before
                            )
                        raise
                # Notify after closing the reservation. Otherwise HA would
                # see all seven controls as inhibited until the next poll.
                if changed_before and self._on_before_change is not None:
                    self._lifecycle_gate(generation)
                    self._on_before_change(intent.capability, before)
                raise
            except Exception:
                raise CommandRejected("t300_preflight_read_failed") from None
            if before == intent.raw_value:
                result = CommandResult(
                    "unchanged",
                    intent.capability,
                    intent.address,
                    intent.raw_value,
                    before,
                    before,
                    False,
                    False,
                )
                return self._confirmed(result)
            # Revocations during preflight must take effect before the writer.
            intent = self._intent(intent)
            recheck()
            if operation_id is None:
                # Standalone callers can lack an earlier HA observation.
                operation_id = await self._arm(intent, before)
            # A disable, unload or disable/re-enable while persisting must not
            # resurrect a queued intent under the new policy/runtime generation.
            intent = self._intent(intent)

            recheck()
            admission = _DispatchCheck(recheck)
            error = None
            try:
                await self.port.write_register_once(
                    intent.address, intent.raw_value, before_dispatch=admission
                )
            except asyncio.CancelledError:
                if not admission.reached:
                    # The pending intent survives cancellation in the local
                    # wait. Do not record an attempted device operation.
                    raise
                self._unresolved(
                    intent,
                    before,
                    False,
                    "cancelled_during_write",
                    operation_id=operation_id,
                )
                raise
            except Exception as err:
                if not admission.reached:
                    # The port may close during its local spacing wait.
                    # Keep the reservation without inferring an attempt.
                    if admission.refusal is err:
                        raise
                    raise CommandRejected("t300_dispatch_unavailable") from None
                # The only next operation is a read, never another write.
                error = _error_code(err)
            finally:
                admission.closed = True
            if not admission.reached or admission.refusal is not None:
                # An adapter that skipped or repeated the check cannot
                # certify the echo, even if a panel edit matches our target.
                raise CommandUnconfirmed(
                    self._unresolved(
                        intent,
                        before,
                        False,
                        "t300_invalid_dispatch",
                        operation_id=operation_id,
                        write_attempted=True if admission.reached else None,
                    )
                )
            acknowledged = error is None
            try:
                self._lifecycle_gate(generation)
                check_source()
                after = await self._read_target(
                    intent.capability, generation, check_source
                )
                self._lifecycle_gate(generation)
            except CommandRejected as rejected:
                raise CommandUnconfirmed(
                    self._unresolved(
                        intent,
                        before,
                        acknowledged,
                        str(rejected),
                        operation_id=operation_id,
                    )
                ) from None
            except asyncio.CancelledError:
                self._unresolved(
                    intent,
                    before,
                    acknowledged,
                    "cancelled_during_readback",
                    operation_id=operation_id,
                )
                raise
            except Exception:
                raise CommandUnconfirmed(
                    self._unresolved(
                        intent,
                        before,
                        acknowledged,
                        error or "readback_failed",
                        operation_id=operation_id,
                    )
                ) from None
            if after != intent.raw_value:
                raise CommandUnconfirmed(
                    self._unresolved(
                        intent,
                        before,
                        acknowledged,
                        "readback_mismatch",
                        after,
                        operation_id=operation_id,
                    )
                )
            if error is not None:
                # The value matches, but the operation has no validated ACK.
                # Keep the uncertainty latched until explicit reconciliation.
                raise CommandUnconfirmed(
                    self._unresolved(
                        intent,
                        before,
                        False,
                        error,
                        after,
                        operation_id=operation_id,
                    )
                )
            result = CommandResult(
                "readback_verified",
                intent.capability,
                intent.address,
                intent.raw_value,
                before,
                after,
                True,
                acknowledged,
                error,
                operation_id,
            )
            try:
                await self.write_guard.resolve(
                    operation_id,
                    {"after_raw": after, "acknowledged": True, "error_code": None},
                    kind="verified",
                )
            except asyncio.CancelledError:
                if self.write_guard.ready and self.write_guard.pending is None:
                    # The verified terminal event settled before cancellation.
                    if (
                        generation == self._generation
                        and not self._closed
                        and self._is_current()
                    ):
                        self._confirmed(result)
                else:
                    self._unresolved(
                        intent,
                        before,
                        True,
                        "cancelled_during_confirmation_save",
                        after,
                        operation_id=operation_id,
                    )
                raise
            except Exception:
                raise CommandUnconfirmed(
                    self._unresolved(
                        intent,
                        before,
                        True,
                        "confirmation_save_failed",
                        after,
                        operation_id=operation_id,
                    )
                ) from None
            self._lifecycle_gate(generation)
            return self._confirmed(result)

    async def reconcile(
        self, *, expected_raw: int, expected_operation_id: str
    ) -> CommandResult:
        """An explicit read-only reconciliation; it sends no write or rollback."""
        if type(expected_raw) is not int or not 0 <= expected_raw < 0xFFFE:
            raise CommandRejected("invalid_expected_reconciliation_value")
        if not isinstance(expected_operation_id, str) or not expected_operation_id:
            raise CommandRejected("invalid_expected_reconciliation_operation")
        generation = self._generation
        async with self.operation_lock:
            self._lifecycle_gate(generation)
            if self.write_guard is None:
                raise CommandRejected("t300_durable_write_guard_unavailable")
            try:
                await self.write_guard.reload()
            except asyncio.CancelledError:
                raise
            except Exception:
                raise CommandRejected("t300_write_guard_recovery_failed") from None
            self._lifecycle_gate(generation)
            previous = self._unconfirmed
            pending = self.write_guard.pending
            if previous is not None and previous.capability == CLOCK_MINUTE:
                raise CommandRejected("t300_typed_clock_reconciliation_required")
            if pending is not None:
                previous = pending_register(pending)
            if previous is None:
                raise CommandRejected("no_unconfirmed_t300_write")
            if previous.operation_id != expected_operation_id:
                raise CommandRejected("t300_reconciliation_operation_changed")
            validate_register_expectation(previous, expected_raw)
            check_source = readback_source_check(
                self.port, lambda: self._lifecycle_gate(generation)
            )
            try:
                if _word(await self.port.read_input_registers(81, 1)) != 38:
                    raise CommandRejected("unsupported_t300_firmware")
                check_source()
                after = await self._read_observation(
                    previous.capability, generation, check_source
                )
            except CommandRejected:
                raise
            except Exception:
                raise CommandRejected("t300_reconciliation_read_failed") from None
            check_source()
            try:
                result = await reconcile_register_readback(
                    previous,
                    expected_raw,
                    after,
                    self.write_guard if pending is not None else None,
                )
            except asyncio.CancelledError:
                # The guard waits for its append before propagating cancellation.
                # A settled operation must not leave the live owner locked out
                # with no pending ID to reconcile. Never replay a command.
                if (
                    pending is not None
                    and self.write_guard.ready
                    and self.write_guard.pending is None
                    and generation == self._generation
                    and not self._closed
                    and self._is_current()
                ):
                    self._unconfirmed = None
                    self._confirmed(_reconciled_register_result(previous, after))
                raise
            except CommandRejected:
                # The explicit read supersedes an older poll even when the
                # operator's expectation differs or the journal cannot close.
                # Publish only the observation and keep the original intent.
                self._lifecycle_gate(generation)
                if self._on_before_change is not None:
                    self._on_before_change(previous.capability, after)
                raise
            self._lifecycle_gate(generation)
            self._unconfirmed = None
            return self._confirmed(result)

    async def _clock_observation(self, deadline, check_source, trace: ClockCheck):
        self.last_clock_check = trace
        control = getattr(getattr(self.port, "config", None), "reference_control", None)
        if control:
            return await read_block_calendar(
                self.port,
                deadline,
                check_source,
                before_dispatch=self._check_clock_request,
                trace=trace,
            )
        return await read_calendar(
            self.port,
            deadline,
            check_current=check_source,
            trace=trace,
        )

    async def sync_clock(
        self,
        now: Callable[[], datetime],
        *,
        expected_before: tuple[int, ...] | None = None,
        authorize: Callable[[str | None], None] | None = None,
    ) -> ClockMinuteResult:
        """Set HA local time to the minute, retaining the device date and format."""
        generation = self._generation
        guard = self.write_guard
        write = getattr(self.port, "write_clock_once", None)
        if (
            self._reference_control != "combined"
            or not self.policy.enabled
            or not self.policy.allowed_capabilities
            or self.inhibited
            or guard is None
            or not callable(write)
            or self.port.single_frame_writes_verified is not True
            or self.operation_lock.locked()
        ):
            raise CommandRejected("t300_write_readiness_unavailable")

        deadline = time.monotonic() + MAX_SECONDS
        operation_id = None

        def check_current():
            self._lifecycle_gate(generation)
            self._check_clock_request()
            pending = guard.pending
            if (
                not self._can_write()
                or not guard.ready
                or self._unconfirmed is not None
                or (pending["operation_id"] if pending else None) != operation_id
                or time.monotonic() >= deadline
            ):
                raise CommandRejected("t300_write_readiness_unavailable")

        def ha_words():
            proposal = propose_clock(now(), timezone=BERLIN, before_format=1)
            return tuple(value for _, value in proposal.readback_expectation)

        check_source = _source_check(self.port, "t300_source_changed", check_current)
        async with self.operation_lock:
            check_current()
            await before_deadline(self._preflight(check_source), deadline)
            target = ha_words()
            before = await self._clock_observation(
                deadline, check_source, ClockCheck("before", target, None)
            )
            if ha_words() != target:
                raise CommandRejected("clock_minute_boundary")
            if before.words == target:
                return self._confirmed(
                    ClockMinuteResult(
                        "unchanged",
                        target[1],
                        before.words,
                        before.words,
                        False,
                        False,
                        before_observation=before,
                        after_observations=(before,),
                    )
                )
            if before.words[2:] != target[2:]:
                raise CommandRejected("t300_clock_calendar_differs")
            if expected_before is not None and before.words != expected_before:
                # Never replace a new D06 selection with a correction justified
                # by an earlier pair. A fresh manual request can still proceed.
                raise CommandRejected("t300_before_value_changed")
            plan = clock_time_intent(before.words, *target[:2])
            attempted = acknowledged = False
            after = None

            def check_minute():
                check_source()
                if authorize:
                    authorize(operation_id)
                if (
                    ha_words() != target
                    or time.monotonic_ns() - before.requests[-1].end_monotonic_ns
                    > 2_000_000_000
                ):
                    raise CommandRejected("t300_setting_preflight_expired")

            def dispatch():
                nonlocal attempted
                check_minute()
                if attempted:
                    raise CommandRejected("t300_command_intent_revoked")
                attempted = True

            check_minute()
            operation_id = await guard.arm(plan.guard_intent())
            try:
                await before_deadline(write(plan, before_dispatch=dispatch), deadline)
                acknowledged = True
                check_source()
                after = await self._clock_observation(
                    deadline, check_source, ClockCheck("after", target, operation_id)
                )
                if not attempted or after.words != target or ha_words() != target:
                    raise ValueError("clock_readback_mismatch")
                await guard.resolve(
                    operation_id,
                    {
                        "after_words": list(after.words),
                        "acknowledged": True,
                        "error_code": None,
                    },
                )
            except Exception as exc:
                result = ClockMinuteResult(
                    "unconfirmed",
                    plan.requested_raw,
                    before.words,
                    after.words if after else None,
                    attempted,
                    acknowledged,
                    _error_code(exc),
                    operation_id,
                    address=plan.address,
                    before_observation=before,
                    after_observations=(after,) if after else (),
                )
                self._unconfirmed = self.last_result = result
                raise CommandUnconfirmed(result) from exc
            return self._confirmed(
                ClockMinuteResult(
                    "verified",
                    plan.requested_raw,
                    before.words,
                    after.words,
                    True,
                    True,
                    operation_id=operation_id,
                    address=plan.address,
                    before_observation=before,
                    after_observations=(after,),
                )
            )

    async def reconcile_clock_minute(
        self, *, expected_words: list[int], expected_operation_id: str
    ) -> ClockMinuteResult:
        """Explicit typed read-only resolution, also with writes/F17 disabled.

        No writer method or transport write proof is needed. This acknowledges
        only the operator-selected observed calendar, never a lost FC06 ACK.
        """
        generation = self._generation

        def check_current():
            self._lifecycle_gate(generation)

        async def observe(deadline, trace):
            self._check_clock_request()
            check_source = readback_source_check(self.port, check_current, clock=True)
            firmware = _word(
                await before_deadline(self.port.read_input_registers(81, 1), deadline)
            )
            if firmware != 38:
                raise CommandRejected("unsupported_t300_firmware")
            check_source()
            return await self._clock_observation(deadline, check_source, trace)

        def on_confirmed(result):
            self._unconfirmed = None
            self._confirmed(result)

        return await reconcile_clock_readback(
            expected_words=expected_words,
            expected_operation_id=expected_operation_id,
            operation_lock=self.operation_lock,
            write_guard=self.write_guard,
            check_current=check_current,
            observe=observe,
            on_confirmed=on_confirmed,
        )


async def reconcile_clock_readback(
    *,
    expected_words: list[int],
    expected_operation_id: str,
    operation_lock: asyncio.Lock,
    write_guard: T300WriteGuard | None,
    check_current: Callable[[], None],
    observe: Callable[[float, ClockCheck], Awaitable[CalendarObservation]],
    on_confirmed: Callable[[ClockMinuteResult], None],
) -> ClockMinuteResult:
    """Resolve exactly one known H201 operation without acquiring a writer."""
    try:
        expected = calendar_words(expected_words)
    except ValueError:
        raise CommandRejected("invalid_clock_reconciliation_value") from None
    if not isinstance(expected_operation_id, str) or not expected_operation_id:
        raise CommandRejected("invalid_expected_reconciliation_operation")
    deadline = time.monotonic() + MAX_SECONDS
    try:
        await before_deadline(operation_lock.acquire(), deadline)
    except TimeoutError:
        raise CommandRejected("clock_reconciliation_expired") from None
    try:
        check_current()
        if write_guard is None:
            raise CommandRejected("t300_durable_write_guard_unavailable")
        try:
            await write_guard.reload()
        except asyncio.CancelledError:
            raise
        except Exception:
            raise CommandRejected("t300_write_guard_recovery_failed") from None
        check_current()
        pending = write_guard.pending
        if (
            pending is None
            or pending["intent"]["capability"] != CLOCK_MINUTE
            or pending["operation_id"] != expected_operation_id
        ):
            raise CommandRejected("t300_clock_reconciliation_operation_changed")
        try:
            observed = await observe(
                deadline, ClockCheck("reconciliation", expected, expected_operation_id)
            )
        except CommandRejected:
            raise
        except Exception:
            raise CommandRejected("t300_clock_reconciliation_read_failed") from None
        if not observed.complete or observed.words != expected:
            raise CommandRejected("t300_reconciliation_value_changed")
        check_current()
        try:
            await write_guard.resolve(
                expected_operation_id,
                {
                    "after_words": list(expected),
                    "acknowledged": False,
                    "error_code": "explicit_read_reconciliation",
                },
                kind="reconciled",
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            raise CommandRejected("t300_reconciliation_not_saved") from None
        intent = pending["intent"]
        result = ClockMinuteResult(
            "explicitly_reconciled",
            intent["requested_raw"],
            tuple(intent["expected_words"]),
            expected,
            False,
            False,
            "explicit_read_reconciliation",
            expected_operation_id,
            address=intent["address"],
            after_observations=(observed,),
        )
        check_current()
        on_confirmed(result)
        return result
    finally:
        operation_lock.release()
