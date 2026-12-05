"""Synthetic, offline T300 proposals; no device, transport or write callback."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from zoneinfo import ZoneInfo

import pytest

from custom_components.proxon_hesp.t300_write_plan import (
    ClockProposal,
    SingleRegisterIntent,
    WriteRange,
    propose_clock,
    propose_d04,
    propose_target_temperature,
)

BERLIN = ZoneInfo("Europe/Berlin")
LIMITS = WriteRange(15, 60, Decimal("0.5"), "synthetic-test-write-limits")


@pytest.mark.parametrize(("desired", "raw"), [(False, 0), (True, 1)])
def test_d04_has_only_its_configured_flag_and_fc06_candidate(desired, raw):
    intent = propose_d04(desired)
    assert intent.function_code == 6
    assert intent.affected_addresses == (25,)
    assert intent.readback_expectation == ((25, raw),)
    assert intent.register_type == "holding"
    assert intent.profile == "t300_v38_modbus"
    assert intent.capability_status == "proposal_only"
    assert intent.write_range is None
    assert intent.source_id.endswith(":D04")


@pytest.mark.parametrize("desired", [0, 1, None, "true", 1.0, Decimal(1)])
def test_d04_requires_a_real_boolean(desired):
    with pytest.raises(ValueError, match="invalid_d04_target"):
        propose_d04(desired)


@pytest.mark.parametrize("desired", [15, 49.5, Decimal("60.0")])
def test_target_uses_explicit_limits_and_exact_tenths(desired):
    intent = propose_target_temperature(desired, write_range=LIMITS)
    assert intent.function_code == 6
    assert intent.affected_addresses == (0,)
    assert intent.readback_expectation == ((0, int(Decimal(str(desired)) * 10)),)
    assert intent.source_id == LIMITS.source_id
    assert intent.write_range is LIMITS


def test_grid_is_anchored_at_the_declared_minimum():
    limits = WriteRange(Decimal("15.5"), Decimal("59.5"), 1, "synthetic-offset-grid")
    assert propose_target_temperature(16.5, write_range=limits).raw_value == 165
    with pytest.raises(ValueError, match="target_off_write_grid"):
        propose_target_temperature(16, write_range=limits)


@pytest.mark.parametrize("desired", [14.5, 60.5])
def test_target_must_be_inside_explicit_write_limits(desired):
    with pytest.raises(ValueError, match="target_outside_write_range"):
        propose_target_temperature(desired, write_range=LIMITS)


@pytest.mark.parametrize(
    "desired",
    [
        49.3,
        49.99999999999999,
        Decimal("50.01"),
        Decimal("49.500000000000000000000000000000000001"),
    ],
)
def test_target_is_rejected_instead_of_rounded_to_a_grid(desired):
    with pytest.raises(
        ValueError, match="target_off_write_grid|unrepresentable_target_temperature"
    ):
        propose_target_temperature(desired, write_range=LIMITS)


@pytest.mark.parametrize(
    "desired", [True, False, None, "49.5", float("nan"), float("inf"), Decimal("NaN")]
)
def test_target_rejects_non_numeric_bool_and_non_finite_values(desired):
    with pytest.raises(ValueError, match="invalid_temperature_number"):
        propose_target_temperature(desired, write_range=LIMITS)


def test_read_plausibility_limits_are_never_a_default_write_range():
    with pytest.raises(TypeError):
        propose_target_temperature(48)
    with pytest.raises(ValueError, match="missing_explicit_write_range"):
        propose_target_temperature(48, write_range=None)


@pytest.mark.parametrize(
    "args",
    [
        (60, 15, 1, "test"),
        (15, 60, 0, "test"),
        (15, 60, -1, "test"),
        (15, 60, True, "test"),
        (15, float("nan"), 1, "test"),
        (15, 60, 1, ""),
        (15, 60, 1, "  "),
        (15, 60, 1, None),
        (-1, 60, 1, "test"),
        (15, 6553.6, 1, "test"),
        (15, 60, Decimal("0.05"), "test"),
        (15, 60, Decimal("1e-999999999"), "test"),
        (15, 60, Decimal("1e999999999"), "test"),
    ],
)
def test_invalid_or_unrepresentable_sourced_ranges_are_rejected(args):
    with pytest.raises(ValueError):
        WriteRange(*args)


def test_numeric_range_normalization_is_immutable_and_preserves_its_source():
    assert LIMITS.minimum == Decimal(15)
    assert type(LIMITS.minimum) is Decimal
    with pytest.raises(FrozenInstanceError):
        LIMITS.source_id = "other"
    intent = propose_target_temperature(49.5, write_range=LIMITS)
    with pytest.raises(FrozenInstanceError):
        intent.raw_value = 500
    with pytest.raises(TypeError):
        replace(intent, function_code=16)
    with pytest.raises(TypeError):
        replace(intent, profile="other")


@pytest.mark.parametrize(
    "args",
    [
        ("legionella_config", True),
        ("legionella_config", 2),
        ("legionella_config", 1, LIMITS),
        ("target_temperature", 480),
        ("target_temperature", 481, LIMITS),
        ("other", 1),
        ("legionella_config", -1),
        ("legionella_config", 65536),
    ],
)
def test_direct_intent_construction_cannot_bypass_invariants(args):
    with pytest.raises(ValueError):
        SingleRegisterIntent(*args)


def test_decimal_context_cannot_round_a_raw_intent_onto_the_write_grid():
    with localcontext() as context:
        context.prec = 1
        limits = WriteRange(15, 60, 1, "synthetic-whole-degrees")
        with pytest.raises(ValueError, match="target_off_write_grid"):
            SingleRegisterIntent("target_temperature", 495, limits)
        assert propose_target_temperature(49, write_range=limits).raw_value == 490


def clock(desired, *, before_format=1, timezone=BERLIN):
    return propose_clock(desired, timezone=timezone, before_format=before_format)


def test_clock_is_a_local_minute_target_and_not_a_write_sequence():
    requested = datetime(2026, 12, 5, 23, 59, 59, 999999, tzinfo=UTC)
    proposal = clock(requested)
    assert proposal.target_minute == datetime(2026, 12, 6, 0, 59, tzinfo=BERLIN)
    assert proposal.requested_at_utc == requested
    assert proposal.requested_at_local == requested.astimezone(BERLIN)
    assert proposal.target_registers == frozenset(
        {(200, 0), (201, 59), (202, 7), (203, 6), (204, 12), (205, 26)}
    )
    assert proposal.readback_expectation == (
        (200, 0),
        (201, 59),
        (202, 7),
        (203, 6),
        (204, 12),
        (205, 26),
        (206, 1),
    )
    assert proposal.affected_addresses == (200, 201, 202, 203, 204, 205)
    assert 206 not in proposal.affected_addresses
    assert proposal.function_code is None
    assert proposal.capability_status == "procedure_unverified"
    assert proposal.seconds_policy == "floor_to_local_minute"
    assert proposal.resolution_seconds == 60
    assert proposal.dst_automatic is None


def test_year_is_an_offset_without_an_invented_two_digit_limit():
    proposal = clock(datetime(2100, 3, 1, 12, tzinfo=UTC))
    assert (205, 100) in proposal.target_registers
    assert (202, 1) in proposal.target_registers


def test_clock_is_immutable_and_metadata_cannot_be_replaced():
    proposal = clock(datetime(2026, 12, 5, tzinfo=UTC))
    assert isinstance(proposal.target_registers, frozenset)
    with pytest.raises(FrozenInstanceError):
        proposal.before_format = 0
    with pytest.raises(TypeError):
        replace(proposal, function_code=16)
    with pytest.raises(TypeError):
        replace(proposal, affected_addresses=(206,))
    with pytest.raises(TypeError):
        replace(proposal, capability_status="verified")


@pytest.mark.parametrize("desired", [None, "2026-12-05", datetime(2026, 12, 5)])
def test_clock_needs_an_aware_target(desired):
    with pytest.raises(ValueError, match="naive_clock_target"):
        clock(desired)


@pytest.mark.parametrize("before_format", [True, False, None, 2, 1.0])
def test_known_format_requires_an_actual_supported_integer(before_format):
    with pytest.raises(ValueError, match="invalid_clock_format"):
        clock(datetime(2026, 12, 5, tzinfo=UTC), before_format=before_format)


def test_twelve_hour_format_does_not_invent_an_am_pm_encoding():
    with pytest.raises(ValueError, match="ambiguous_12h_clock"):
        clock(datetime(2026, 12, 5, tzinfo=UTC), before_format=0)


def test_timezone_has_to_be_explicit_zoneinfo():
    with pytest.raises(ValueError, match="invalid_clock_timezone"):
        clock(datetime(2026, 12, 5, tzinfo=UTC), timezone=UTC)


def test_nonexistent_aware_source_is_not_silently_normalized_by_conversion():
    with pytest.raises(ValueError, match="nonexistent_clock_target"):
        clock(datetime(2026, 3, 29, 2, 30, tzinfo=BERLIN))


@pytest.mark.parametrize("utc_hour", [0, 1])
def test_both_utc_instants_in_a_dst_fold_are_rejected(utc_hour):
    with pytest.raises(ValueError, match="ambiguous_local_minute"):
        clock(datetime(2026, 10, 25, utc_hour, 30, tzinfo=UTC))


def test_minutes_next_to_dst_transition_keep_the_correct_offset():
    before = clock(datetime(2026, 3, 29, 0, 59, 59, tzinfo=UTC))
    after = clock(datetime(2026, 3, 29, 1, 0, tzinfo=UTC))
    assert before.target_minute.hour == 1
    assert before.target_minute.minute == 59
    assert before.target_minute.utcoffset() == timedelta(hours=1)
    assert after.target_minute.hour == 3
    assert after.target_minute.utcoffset() == timedelta(hours=2)


def test_pre_2000_local_target_cannot_be_encoded_as_unsigned_year_offset():
    with pytest.raises(ValueError, match="invalid_clock_words"):
        clock(datetime(1999, 6, 1, tzinfo=UTC))


def test_direct_clock_construction_uses_the_same_validation():
    with pytest.raises(ValueError, match="naive_clock_target"):
        ClockProposal(datetime(2026, 12, 5), BERLIN, 1)
