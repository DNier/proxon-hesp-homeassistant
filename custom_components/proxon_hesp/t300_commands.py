"""Preparation of durable, bounded single-register T300 command transactions.

Only explicit control setup constructs this controller. Passing the default
native ModbusUnit directly fails before I/O; the strict owner requires a
completed exclusive setup handover. Clock
proposals are not executable. Only the separate H201 qualification action is
executable; it does not qualify a calendar procedure. A durable guard is required
before any write can start.
"""

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from .t300_clock_qualification import (
    CAPABILITY as CLOCK_MINUTE,
)
from .t300_clock_qualification import (
    MAX_READBACKS,
    MAX_SECONDS,
    CalendarObservation,
    ClockCheck,
    ClockMinuteResult,
    before_deadline,
    calendar_words,
    minute_intent,
    read_block_calendar,
    read_calendar,
)
from .t300_settings import SETTINGS

if TYPE_CHECKING:
    from .t300_write_guard import T300WriteGuard

from .t300_write_plan import (
    SingleRegisterIntent,
    WriteRange,
    propose_d04,
    propose_target_temperature,
)

CAPABILITIES = frozenset({*SETTINGS, CLOCK_MINUTE})
_ERROR_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")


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

    def check(self) -> None:
        now = time.monotonic_ns()
        if not self.requested_ns <= self.preflight_ns <= now:
            raise CommandRejected(f"t300_{self.key}_preflight_expired")
        if now - self.requested_ns >= 30_000_000_000:
            raise CommandRejected(f"t300_{self.key}_request_expired")
        if now - self.preflight_ns >= 2_000_000_000:
            raise CommandRejected(f"t300_{self.key}_preflight_expired")


@dataclass(slots=True)
class _DispatchCheck:
    """One synchronous final decision, after the port's own admission wait."""

    validate: Callable[[], None]
    reached: bool = False
    refusal: CommandRejected | None = None

    def __call__(self) -> None:
        if self.reached or self.refusal is not None:
            raise CommandRejected("t300_invalid_dispatch")
        try:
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
        )

    def close(self) -> None:
        """Revoke queued work synchronously, before waiting for an owner's lock."""
        self._closed = True
        self._generation += 1

    def revoke_intents(self) -> None:
        """Discard queued requests without changing policy or write uncertainty."""
        self._generation += 1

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
        intent: SingleRegisterIntent | str,
        generation: int,
        *,
        own_operation_id: str | None = None,
    ) -> None:
        if self._unconfirmed is not None:
            raise CommandRejected("t300_write_outcome_unconfirmed")
        if not self.policy.enabled:
            raise CommandRejected("t300_writes_disabled")
        capability = intent if isinstance(intent, str) else intent.capability
        if capability not in self.policy.allowed_capabilities or (
            self._reference_control == "combined" and capability not in SETTINGS
        ):
            raise CommandRejected("t300_write_capability_disabled")
        if getattr(self.port, "single_frame_writes_verified", False) is not True:
            raise CommandRejected("t300_single_frame_transport_unverified")
        if not callable(getattr(self.port, "write_register_once", None)):
            raise CommandRejected("t300_single_frame_transport_unverified")
        self._lifecycle_gate(generation)
        if self._can_write() is not True:
            raise CommandRejected("t300_write_readiness_unavailable")
        if self.write_guard is None or not self.write_guard.ready:
            raise CommandRejected("t300_durable_write_guard_unavailable")
        pending = self.write_guard.pending
        if own_operation_id is not None and pending is None:
            raise CommandRejected("t300_durable_write_guard_unavailable")
        if pending is not None and pending["operation_id"] != own_operation_id:
            raise CommandRejected("t300_write_outcome_unconfirmed")

    async def _read_target(self, capability: str) -> int:
        setting = SETTINGS[capability]
        # Combined and reference modes read the regular block even when
        # reconciling an intent from a different profile. Legacy Menu B also
        # permits a single H0 read and keeps its original transaction shape.
        control = self._reference_control
        if control and not (control == "target_temperature" and setting.address == 0):
            start, count = setting.block
        else:
            start, count = setting.address, 1
        word = _word(
            await self.port.read_holding_registers(start, count),
            count=count,
            offset=setting.address - start,
        )
        if not setting.valid_read(word):
            raise ValueError("invalid_command_readback")
        return word

    async def _preflight(self, recheck: Callable[[], None] | None = None) -> None:
        if _word(await self.port.read_input_registers(81, 1)) != 38:
            raise CommandRejected("unsupported_t300_firmware")
        if recheck:
            recheck()
        if _word(await self.port.read_holding_registers(39, 1)) != 1:
            raise CommandRejected("t300_modbus_write_not_enabled")
        if recheck:
            recheck()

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

    async def apply(
        self, intent: SingleRegisterIntent, *, expected_before_raw: int | None = None
    ) -> CommandResult:
        intent = self._intent(intent)
        generation = self._generation
        combined = self._reference_control == "combined"
        bounded = (
            combined
            or intent.capability == "legionella_config"
            or self._reference_control == "target_temperature"
        )
        requested = time.monotonic_ns() if bounded else None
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
            self._gate(intent, generation)
            window = (
                _WriteWindow(
                    {"legionella_config": "d04", "target_temperature": "h0"}.get(
                        intent.capability, "setting"
                    ),
                    requested,
                    time.monotonic_ns(),
                )
                if requested is not None
                else None
            )

            def recheck() -> None:
                self._gate(intent, generation)
                if window:
                    window.check()

            try:
                if window:
                    window.check()
                await self._preflight(recheck if window else None)
                before = await self._read_target(intent.capability)
                if window:
                    recheck()
                    if intent.capability == "target_temperature":
                        # A readable but out-of-range baseline is not an
                        # accepted Menu B setting. Never clamp it on write.
                        intent.write_range.raw_value(before / 10)
            except CommandRejected:
                raise
            except Exception:
                raise CommandRejected("t300_preflight_read_failed") from None
            if expected_before_raw is not None and before != expected_before_raw:
                raise CommandRejected("t300_before_value_changed")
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
            try:
                operation_id = await self.write_guard.arm(
                    {
                        "capability": intent.capability,
                        "address": intent.address,
                        "requested_raw": intent.raw_value,
                        "before_raw": before,
                        "source_id": intent.source_id,
                    }
                )
            except asyncio.CancelledError:
                # The durable intent may have completed during cancellation.
                # No writer was invoked; keep a surviving pending intent blocked.
                raise
            except Exception:
                raise CommandRejected("t300_durable_intent_not_saved") from None
            # A disable, unload or disable/re-enable while persisting must not
            # resurrect a queued intent under the new policy/runtime generation.
            intent = self._intent(intent)

            def revalidate() -> None:
                self._gate(intent, generation, own_operation_id=operation_id)
                if window:
                    window.check()

            revalidate()
            admission = _DispatchCheck(revalidate) if window else None
            acknowledged = False
            error = None
            try:
                if admission:
                    await self.port.write_register_once(
                        intent.address, intent.raw_value, before_dispatch=admission
                    )
                else:
                    await self.port.write_register_once(
                        intent.address, intent.raw_value
                    )
                acknowledged = True
            except asyncio.CancelledError:
                if admission and not admission.reached:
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
                if admission and admission.refusal is err:
                    # Durable intent remains pending. No implicit readback.
                    raise
                # The only next operation is a read, never another write.
                error = _error_code(err)
            try:
                self._lifecycle_gate(generation)
                after = await self._read_target(intent.capability)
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
            try:
                if _word(await self.port.read_input_registers(81, 1)) != 38:
                    raise CommandRejected("unsupported_t300_firmware")
                self._lifecycle_gate(generation)
                after = await self._read_target(previous.capability)
            except CommandRejected:
                raise
            except Exception:
                raise CommandRejected("t300_reconciliation_read_failed") from None
            self._lifecycle_gate(generation)
            result = await reconcile_register_readback(
                previous,
                expected_raw,
                after,
                self.write_guard if pending is not None else None,
            )
            self._lifecycle_gate(generation)
            self._unconfirmed = None
            return self._confirmed(result)

    async def _clock_observation(self, deadline, generation, trace: ClockCheck):
        self.last_clock_check = trace
        control = getattr(getattr(self.port, "config", None), "reference_control", None)
        if control:
            return await read_block_calendar(
                self.port,
                deadline,
                lambda: self._lifecycle_gate(generation),
                before_dispatch=self._check_clock_request,
                trace=trace,
            )
        return await read_calendar(
            self.port,
            deadline,
            check_current=lambda: self._lifecycle_gate(generation),
            trace=trace,
        )

    async def qualify_clock_minute(
        self, *, expected_words: list[int], target_minute: int
    ) -> ClockMinuteResult:
        """One fixed H201 FC06; no retries, calendar writes or rollback.

        Thirty seconds include the lock wait and device operations. A durable
        disk job is drained on cancellation even if that exceeds the deadline;
        it can only retain a pending intent, never cause a late dispatch.
        """
        try:
            intent = minute_intent(expected_words, target_minute)
        except ValueError:
            raise CommandRejected("invalid_clock_minute_qualification") from None
        generation = self._generation
        requested = time.monotonic_ns()
        deadline = time.monotonic() + MAX_SECONDS
        self._gate(CLOCK_MINUTE, generation)
        try:
            await before_deadline(self.operation_lock.acquire(), deadline)
        except TimeoutError:
            raise CommandRejected("clock_qualification_expired") from None
        try:
            self._gate(CLOCK_MINUTE, generation)

            # A fast second D06 block alone cannot establish that the earlier
            # firmware and F17 observations still belong to a fresh preflight.
            window = (
                _WriteWindow("h201", requested, time.monotonic_ns())
                if getattr(
                    getattr(self.port, "config", None), "reference_control", None
                )
                == CLOCK_MINUTE
                else None
            )

            def check_before_read():
                self._gate(CLOCK_MINUTE, generation)
                self._check_clock_request()
                if window:
                    window.check()

            try:
                check_before_read()
                await before_deadline(self._preflight(check_before_read), deadline)
                before = await self._clock_observation(
                    deadline,
                    generation,
                    ClockCheck("preflight", intent.before_words, None),
                )
                check_before_read()
                if before.words != intent.before_words:
                    raise CommandRejected("t300_clock_before_value_changed")
                before.require_fresh()
            except CommandRejected:
                raise
            except Exception:
                raise CommandRejected("t300_clock_preflight_read_failed") from None
            try:
                operation_id = await self.write_guard.arm(intent.guard_intent())
            except asyncio.CancelledError:
                raise
            except Exception:
                raise CommandRejected("t300_durable_intent_not_saved") from None

            def recheck_clock() -> None:
                self._gate(CLOCK_MINUTE, generation, own_operation_id=operation_id)
                self._check_clock_request()
                if window:
                    window.check()
                try:
                    before.require_fresh()
                    if time.monotonic() >= deadline:
                        raise ValueError("clock_qualification_expired")
                except ValueError:
                    raise CommandRejected("clock_before_read_expired") from None

            recheck_clock()
            admission = _DispatchCheck(recheck_clock)
            observations = []
            acknowledged = False
            error = None

            def unconfirmed(code, after=None):
                result = ClockMinuteResult(
                    "outcome_unconfirmed",
                    intent.requested_raw,
                    intent.before_words,
                    after,
                    True,
                    acknowledged,
                    code,
                    operation_id,
                    before,
                    tuple(observations),
                )
                self._unconfirmed = self.last_result = result
                return result

            try:
                await before_deadline(
                    self.port.write_register_once(
                        201, intent.requested_raw, before_dispatch=admission
                    ),
                    deadline,
                )
                acknowledged = True
            except asyncio.CancelledError:
                if admission.reached:
                    unconfirmed("cancelled_during_write")
                raise
            except Exception as err:
                if admission.refusal is err:
                    raise
                if isinstance(err, TimeoutError) and not admission.reached:
                    raise CommandRejected("clock_qualification_expired") from None
                error = _error_code(err)
            after = None
            for _ in range(MAX_READBACKS):
                try:
                    observation = await self._clock_observation(
                        deadline,
                        generation,
                        ClockCheck("readback", intent.target_words, operation_id),
                    )
                except asyncio.CancelledError:
                    unconfirmed("cancelled_during_readback", after)
                    raise
                except Exception:
                    raise CommandUnconfirmed(
                        unconfirmed(error or "clock_readback_failed", after)
                    ) from None
                observations.append(observation)
                after = observation.words
                if any(after[i] != intent.before_words[i] for i in (0, 2, 3, 4, 5, 6)):
                    raise CommandUnconfirmed(
                        unconfirmed("clock_preserved_fields_changed", after)
                    )
                if after == intent.target_words:
                    break
            if error is not None or after != intent.target_words:
                raise CommandUnconfirmed(
                    unconfirmed(error or "clock_readback_mismatch", after)
                )
            result = ClockMinuteResult(
                "readback_verified",
                intent.requested_raw,
                intent.before_words,
                after,
                True,
                True,
                None,
                operation_id,
                before,
                tuple(observations),
            )
            try:
                await self.write_guard.resolve(
                    operation_id,
                    {
                        "after_words": list(after),
                        "acknowledged": True,
                        "error_code": None,
                    },
                    kind="verified",
                )
            except asyncio.CancelledError:
                if self.write_guard.ready and self.write_guard.pending is None:
                    if (
                        generation == self._generation
                        and not self._closed
                        and self._is_current()
                    ):
                        self._confirmed(result)
                else:
                    unconfirmed("cancelled_during_confirmation_save", after)
                raise
            except Exception:
                raise CommandUnconfirmed(
                    unconfirmed("confirmation_save_failed", after)
                ) from None
            self._lifecycle_gate(generation)
            return self._confirmed(result)
        finally:
            self.operation_lock.release()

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
            firmware = _word(
                await before_deadline(self.port.read_input_registers(81, 1), deadline)
            )
            if firmware != 38:
                raise CommandRejected("unsupported_t300_firmware")
            self._lifecycle_gate(generation)
            return await self._clock_observation(deadline, generation, trace)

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
            after_observations=(observed,),
        )
        check_current()
        on_confirmed(result)
        return result
    finally:
        operation_lock.release()
