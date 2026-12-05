"""Offline preparation of bounded single-register T300 command transactions.

No production platform or setup imports this module. The current native HA
transport has no verified single-frame adapter for this interface, so passing a
native ModbusUnit directly fails before I/O. Clock proposals are not executable.
"""

import asyncio
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from .t300_write_plan import (
    SingleRegisterIntent,
    WriteRange,
    propose_d04,
    propose_target_temperature,
)

CAPABILITIES = frozenset({"legionella_config", "target_temperature"})


class SingleFramePort(Protocol):
    """A future adapter must provide evidence for its single-frame guarantee."""

    single_frame_writes_verified: bool

    async def read_input_registers(self, address: int, count: int) -> list[int]: ...
    async def read_holding_registers(self, address: int, count: int) -> list[int]: ...
    async def write_register_once(self, address: int, value: int) -> None: ...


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
    write_attempted: bool
    acknowledged: bool
    error_code: str | None = None


class CommandRejected(ValueError):
    """A bounded refusal before the write operation starts."""


class CommandUnconfirmed(RuntimeError):
    """The latest write outcome requires explicit read-only reconciliation."""

    def __init__(self, result: CommandResult) -> None:
        self.result = result
        super().__init__(result.status)


def _word(words: list[int]) -> int:
    if (
        not isinstance(words, list)
        or len(words) != 1
        or type(words[0]) is not int
        or not 0 <= words[0] < 0xFFFE
    ):
        raise ValueError("invalid_command_readback")
    return words[0]


class T300Commands:
    """Serialize complete transactions with the existing owner's operation lock.

    This class never creates, reconnects or configures a connection, never
    writes F17, never retries a write and never performs a rollback. A supplied
    port's claim must be established independently before production wiring.
    """

    def __init__(
        self, port: SingleFramePort, operation_lock: asyncio.Lock, policy: WritePolicy
    ) -> None:
        if not isinstance(policy, WritePolicy):
            raise ValueError("invalid_t300_write_policy")
        self.port = port
        self.operation_lock = operation_lock
        self.policy = policy
        self.last_result: CommandResult | None = None
        self._unconfirmed: CommandResult | None = None

    @property
    def policy(self) -> WritePolicy:
        return self._policy

    @policy.setter
    def policy(self, value: WritePolicy) -> None:
        if not isinstance(value, WritePolicy):
            raise ValueError("invalid_t300_write_policy")
        self._policy = value

    @property
    def inhibited(self) -> bool:
        return self._unconfirmed is not None

    def _intent(self, intent: SingleRegisterIntent) -> SingleRegisterIntent:
        if not isinstance(intent, SingleRegisterIntent):
            raise CommandRejected("unsupported_t300_write_intent")
        # Revalidate at the execution boundary instead of trusting cached fields.
        intent = SingleRegisterIntent(
            intent.capability, intent.raw_value, intent.write_range
        )
        if intent.capability == "legionella_config":
            return propose_d04(bool(intent.raw_value))
        limits = self.policy.temperature_range
        if limits is None or limits != intent.write_range:
            raise CommandRejected("unapproved_temperature_write_range")
        if not 50 <= intent.raw_value <= 800:
            raise CommandRejected("t300_target_outside_readback_model")
        desired = Decimal(f"{intent.raw_value // 10}.{intent.raw_value % 10}")
        return propose_target_temperature(desired, write_range=limits)

    def _gate(self, intent: SingleRegisterIntent) -> None:
        if self.inhibited:
            raise CommandRejected("t300_write_outcome_unconfirmed")
        if not self.policy.enabled:
            raise CommandRejected("t300_writes_disabled")
        if intent.capability not in self.policy.allowed_capabilities:
            raise CommandRejected("t300_write_capability_disabled")
        if getattr(self.port, "single_frame_writes_verified", False) is not True:
            raise CommandRejected("t300_single_frame_transport_unverified")
        if not callable(getattr(self.port, "write_register_once", None)):
            raise CommandRejected("t300_single_frame_transport_unverified")

    async def _read_target(self, capability: str, address: int) -> int:
        word = _word(await self.port.read_holding_registers(address, 1))
        if capability == "legionella_config" and word not in (0, 1):
            raise ValueError("invalid_d04_readback")
        if capability == "target_temperature" and not 50 <= word <= 800:
            # This is the existing *read* plausibility bound, not a write range.
            raise ValueError("invalid_temperature_readback")
        return word

    async def _preflight(self) -> None:
        if _word(await self.port.read_input_registers(81, 1)) != 38:
            raise CommandRejected("unsupported_t300_firmware")
        if _word(await self.port.read_holding_registers(39, 1)) != 1:
            raise CommandRejected("t300_modbus_write_not_enabled")

    def _unresolved(
        self,
        intent: SingleRegisterIntent,
        before: int,
        acknowledged: bool,
        error_code: str,
        after: int | None = None,
    ) -> CommandResult:
        result = CommandResult(
            "outcome_unconfirmed",
            intent.capability,
            intent.address,
            intent.raw_value,
            before,
            after,
            True,
            acknowledged,
            error_code,
        )
        self._unconfirmed = self.last_result = result
        return result

    async def apply(
        self, intent: SingleRegisterIntent, *, expected_before_raw: int | None = None
    ) -> CommandResult:
        intent = self._intent(intent)
        if expected_before_raw is not None and (
            type(expected_before_raw) is not int
            or not 0 <= expected_before_raw < 0xFFFE
        ):
            raise CommandRejected("invalid_expected_before_value")
        async with self.operation_lock:
            intent = self._intent(intent)
            self._gate(intent)
            try:
                await self._preflight()
                before = await self._read_target(intent.capability, intent.address)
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
                self.last_result = result
                return result
            # Revocations during preflight must take effect before the writer.
            intent = self._intent(intent)
            self._gate(intent)
            acknowledged = False
            error = None
            try:
                await self.port.write_register_once(intent.address, intent.raw_value)
                acknowledged = True
            except asyncio.CancelledError:
                self._unresolved(intent, before, False, "cancelled_during_write")
                raise
            except Exception as err:
                # The only next operation is a read, never another write.
                error = type(err).__name__
            try:
                after = await self._read_target(intent.capability, intent.address)
            except asyncio.CancelledError:
                self._unresolved(
                    intent, before, acknowledged, "cancelled_during_readback"
                )
                raise
            except Exception:
                raise CommandUnconfirmed(
                    self._unresolved(intent, before, acknowledged, "readback_failed")
                ) from None
            if after != intent.raw_value:
                raise CommandUnconfirmed(
                    self._unresolved(
                        intent, before, acknowledged, "readback_mismatch", after
                    )
                )
            if error is not None:
                # The value matches, but the operation has no validated ACK.
                # Keep the uncertainty latched until explicit reconciliation.
                raise CommandUnconfirmed(
                    self._unresolved(intent, before, False, error, after)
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
            )
            self.last_result = result
            return result

    async def reconcile(self, *, expected_raw: int) -> CommandResult:
        """An explicit read-only reconciliation; it sends no write or rollback."""
        if type(expected_raw) is not int or not 0 <= expected_raw < 0xFFFE:
            raise CommandRejected("invalid_expected_reconciliation_value")
        async with self.operation_lock:
            previous = self._unconfirmed
            if previous is None:
                raise CommandRejected("no_unconfirmed_t300_write")
            try:
                if _word(await self.port.read_input_registers(81, 1)) != 38:
                    raise CommandRejected("unsupported_t300_firmware")
                after = await self._read_target(previous.capability, previous.address)
            except CommandRejected:
                raise
            except Exception:
                raise CommandRejected("t300_reconciliation_read_failed") from None
            if after != expected_raw:
                raise CommandRejected("t300_reconciliation_value_changed")
            result = CommandResult(
                "explicitly_reconciled",
                previous.capability,
                previous.address,
                previous.requested_raw,
                previous.before_raw,
                after,
                False,
                previous.acknowledged,
                previous.error_code,
            )
            self.last_result = result
            self._unconfirmed = None
            return result
