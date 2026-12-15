"""Pure T300 V0038 proposals: no transport, execution, or write authorization.

Single-word proposals describe FC06 candidates. A clock proposal deliberately
has no function code or write order: that procedure is still unverified.
Source IDs record provenance supplied by the caller; they do not certify it.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from .t300_clock import decode_clock
from .t300_settings import SETTINGS

type Number = int | float | Decimal
type RegisterValues = tuple[tuple[int, int], ...]

_CLOCK_SOURCE = "zathras777/t300@d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8:get_time"


def _decimal(value: Number) -> Decimal:
    """Keep decimal inputs exact and reject bool, strings and non-finite data."""
    if type(value) not in (int, float, Decimal):
        raise ValueError("invalid_temperature_number")
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("invalid_temperature_number")
    return result


def _raw_temperature(value: Decimal) -> int:
    """Require exact tenths; never round a proposed temperature."""
    if not 0 <= value <= Decimal("6553.5"):
        raise ValueError("unrepresentable_target_temperature")
    if not value:
        return 0
    _, digits, exponent = value.as_tuple()
    # Inspect decimal digits without context rounding or expanding enormous
    # denominators for inputs such as Decimal("1e-999999999").
    if exponent < -1:
        fractional_digits = -exponent - 1
        if fractional_digits >= len(digits) or any(digits[-fractional_digits:]):
            raise ValueError("unrepresentable_target_temperature")
        digits = digits[:-fractional_digits]
        exponent = -1
    coefficient = int("".join(map(str, digits)))
    return coefficient * 10 ** (exponent + 1)


def displayed_target_raw(value: Number) -> int:
    """Encode the current Menu B display using read limits only."""
    raw = _raw_temperature(_decimal(value))
    if not 50 <= raw <= 800:
        raise ValueError("invalid_temperature_readback")
    return raw


@dataclass(frozen=True, slots=True)
class WriteRange:
    """Explicit, sourced write limits; there is no default from read limits."""

    minimum: Number
    maximum: Number
    step: Number
    source_id: str

    def __post_init__(self) -> None:
        minimum, maximum, step = map(_decimal, (self.minimum, self.maximum, self.step))
        if minimum > maximum or step <= 0:
            raise ValueError("invalid_write_range")
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("missing_write_range_source")
        # A range/grid describing fractions below one raw register unit cannot
        # be represented by this particular tenths-of-a-degree proposal codec.
        for value in (minimum, maximum, step):
            _raw_temperature(value)
        object.__setattr__(self, "minimum", minimum)
        object.__setattr__(self, "maximum", maximum)
        object.__setattr__(self, "step", step)

    def raw_value(self, desired: Number) -> int:
        """Validate the range and its grid anchored at the explicit minimum."""
        value = _decimal(desired)
        if not self.minimum <= value <= self.maximum:
            raise ValueError("target_outside_write_range")
        raw = _raw_temperature(value)
        if (raw - _raw_temperature(self.minimum)) % _raw_temperature(self.step):
            raise ValueError("target_off_write_grid")
        return raw


@dataclass(frozen=True, slots=True)
class SingleRegisterIntent:
    """An immutable candidate with a derived address and readback expectation."""

    capability: Literal[
        "legionella_config",
        "target_temperature",
        "boost_configured",
        "operation_enabled",
        "heat_rod_target",
        "display_standby",
        "pv_priority_configured",
    ]
    raw_value: int
    write_range: WriteRange | None = None
    profile: Literal["t300_v38_modbus"] = field(default="t300_v38_modbus", init=False)
    function_code: Literal[6] = field(default=6, init=False)
    register_type: Literal["holding"] = field(default="holding", init=False)
    capability_status: Literal["proposal_only"] = field(
        default="proposal_only", init=False
    )

    def __post_init__(self) -> None:
        if type(self.raw_value) is not int or not 0 <= self.raw_value <= 0xFFFF:
            raise ValueError("invalid_intent_raw_value")
        if self.capability == "legionella_config":
            if self.raw_value not in (0, 1) or self.write_range is not None:
                raise ValueError("invalid_d04_intent")
        elif self.capability == "target_temperature":
            if not isinstance(self.write_range, WriteRange):
                raise ValueError("missing_explicit_write_range")
            value = Decimal(f"{self.raw_value // 10}.{self.raw_value % 10}")
            self.write_range.raw_value(value)
        elif isinstance(self.capability, str) and self.capability in SETTINGS:
            setting = SETTINGS[self.capability]
            if self.write_range is not None or not setting.valid_write(self.raw_value):
                raise ValueError("invalid_setting_intent")
        else:
            raise ValueError("unsupported_write_capability")

    @property
    def address(self) -> int:
        """Derive the address, so it cannot contradict the capability."""
        return SETTINGS[self.capability].address

    @property
    def affected_addresses(self) -> tuple[int, ...]:
        """Return the one address derived from the validated capability."""
        return (self.address,)

    @property
    def readback_expectation(self) -> RegisterValues:
        """Describe a subsequent FC03 value, not evidence that it was written."""
        return ((self.affected_addresses[0], self.raw_value),)

    @property
    def source_id(self) -> str:
        """Retain the source of the accepted write range or flag."""
        if self.write_range is not None:
            return self.write_range.source_id
        return SETTINGS[self.capability].source_id


def propose_d04(desired: bool) -> SingleRegisterIntent:
    """Propose the configured Legionella flag, without claiming a cycle ran."""
    if type(desired) is not bool:
        raise ValueError("invalid_d04_target")
    return SingleRegisterIntent("legionella_config", int(desired))


def propose_setting(capability: str, desired: bool | Number) -> SingleRegisterIntent:
    """Propose one additional setting. D04 and Menu B have dedicated codecs."""
    if (
        not isinstance(capability, str)
        or capability not in SETTINGS
        or capability in ("legionella_config", "target_temperature")
    ):
        raise ValueError("unsupported_write_capability")
    return SingleRegisterIntent(capability, SETTINGS[capability].encode(desired))


def propose_target_temperature(
    desired: Number, *, write_range: WriteRange
) -> SingleRegisterIntent:
    """Require explicitly sourced limits and exact range/grid membership."""
    if not isinstance(write_range, WriteRange):
        raise ValueError("missing_explicit_write_range")
    return SingleRegisterIntent(
        "target_temperature", write_range.raw_value(desired), write_range
    )


@dataclass(frozen=True, slots=True)
class ClockProposal:
    """An unordered clock target, with no approved FC06/FC16 procedure.

    Seconds are floored to their enclosing local minute, never rounded up.
    Register 206 is preserved only as a readback expectation and is excluded
    from affected addresses. Neither it nor this proposal represents DST
    automation. Twelve-hour targets lack a proven AM/PM encoding and fail.
    """

    requested_at: datetime
    timezone: ZoneInfo
    before_format: int
    target_minute: datetime = field(init=False)
    requested_at_utc: datetime = field(init=False)
    requested_at_local: datetime = field(init=False)
    target_registers: frozenset[tuple[int, int]] = field(init=False)
    readback_expectation: RegisterValues = field(init=False)
    affected_addresses: tuple[int, ...] = field(
        default=(200, 201, 202, 203, 204, 205), init=False
    )
    profile: Literal["t300_v38_modbus"] = field(default="t300_v38_modbus", init=False)
    register_type: Literal["holding"] = field(default="holding", init=False)
    capability_status: Literal["procedure_unverified"] = field(
        default="procedure_unverified", init=False
    )
    function_code: None = field(default=None, init=False)
    resolution_seconds: Literal[60] = field(default=60, init=False)
    seconds_policy: Literal["floor_to_local_minute"] = field(
        default="floor_to_local_minute", init=False
    )
    dst_automatic: None = field(default=None, init=False)
    source_id: str = field(default=_CLOCK_SOURCE, init=False)

    def __post_init__(self) -> None:
        desired = self.requested_at
        if not isinstance(desired, datetime) or desired.utcoffset() is None:
            raise ValueError("naive_clock_target")
        if not isinstance(self.timezone, ZoneInfo):
            raise ValueError("invalid_clock_timezone")
        if type(self.before_format) is not int or self.before_format not in (0, 1):
            raise ValueError("invalid_clock_format")
        try:
            instant = desired.astimezone(UTC)
            restored = instant.astimezone(desired.tzinfo)
            local = instant.astimezone(self.timezone)
        except (OverflowError, ValueError) as err:
            raise ValueError("clock_target_out_of_range") from err
        if (
            restored.replace(tzinfo=None) != desired.replace(tzinfo=None)
            or restored.utcoffset() != desired.utcoffset()
        ):
            raise ValueError("nonexistent_clock_target")
        words = [
            local.hour,
            local.minute,
            local.isoweekday(),
            local.day,
            local.month,
            local.year - 2000,
            self.before_format,
        ]
        clock = decode_clock(words, timezone=self.timezone, observed_at=instant)
        expectation = tuple(enumerate(words, start=200))
        object.__setattr__(self, "target_minute", clock.device_minute)
        object.__setattr__(self, "requested_at_utc", instant)
        object.__setattr__(self, "requested_at_local", local)
        object.__setattr__(self, "target_registers", frozenset(expectation[:6]))
        object.__setattr__(self, "readback_expectation", expectation)


def propose_clock(
    desired: datetime, *, timezone: ZoneInfo, before_format: int
) -> ClockProposal:
    """Build a minute-resolution target without choosing a write procedure."""
    return ClockProposal(desired, timezone, before_format)
