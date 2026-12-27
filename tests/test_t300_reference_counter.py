"""Counter arithmetic and freshness in exported, read-only T300 diagnostics."""

import pytest
from modbus_connection import ModbusError

from custom_components.proxon_hesp.const import CONF_T300_REFERENCE_STOPPED
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests.test_t300_reference import EXPECTED, reference  # noqa: F401

KEY = "counter_59_60_seconds"


@pytest.mark.parametrize(
    ("before", "after", "seconds"),
    [
        ((7199, 100), (30, 101), 31),
        ((7165, 200), (2, 201), 37),
        ((7199, 0x7FFF), (0, 0x8000), 1),
    ],
)
async def test_carry_without_extra_reads(hass, reference, before, after, seconds):  # noqa: F811
    entry, owner, unit = reference
    results = []
    for low, high in (before, after):
        unit.words[4, 59], unit.words[4, 60] = low, high
        await owner.async_refresh()
        export = await async_get_config_entry_diagnostics(hass, entry)
        assert KEY not in export["values"]
        results.append(export["read_diagnostics"]["reference"][KEY])
    assert results[0] == 7200 * before[1] + before[0]
    assert results[1] - results[0] == seconds
    assert unit.calls == [(4, 81, 1), *EXPECTED, *EXPECTED]


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (0, 0, 0),
        (7199, 0xFFFD, 7200 * 0xFFFD + 7199),
        (7200, 1, None),
        (0xFFFE, 1, None),
        (0xFFFF, 1, None),
        (0, 0xFFFE, None),
        (0, 0xFFFF, None),
    ],
)
async def test_counter_bounds_do_not_fail_poll(reference, low, high, expected):  # noqa: F811
    _, owner, unit = reference
    unit.words[4, 59], unit.words[4, 60] = low, high
    await owner.async_refresh()
    assert owner.last_update_success
    assert owner.read_diagnostics["reference"][KEY] == expected


async def test_only_current_complete_cycle_is_decoded(reference, monkeypatch):  # noqa: F811
    _, owner, unit = reference
    assert owner.read_diagnostics["reference"][KEY] is None
    await owner.async_refresh()
    baseline = owner.read_diagnostics["reference"]
    assert baseline[KEY] is not None
    original = unit.read

    async def read(function, address, count):
        assert owner.read_diagnostics["reference"][KEY] is None
        return await original(function, address, count)

    monkeypatch.setattr(unit, "read", read)
    unit.fail_at, unit.reply = (4, 59), ModbusError("synthetic read failure")
    await owner.async_refresh()
    assert not owner.last_update_success
    failed = owner.read_diagnostics["reference"]
    assert failed[KEY] is None
    assert failed["last_complete_raw_words"] == baseline["last_complete_raw_words"]
    unit.fail_at = None
    unit.words[4, 59] += 60
    await owner.async_refresh()
    assert owner.read_diagnostics["reference"][KEY] == baseline[KEY] + 60


async def test_stop_hides_previous_successful_counter(hass, reference):  # noqa: F811
    entry, owner, _ = reference
    await owner.async_refresh()
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_T300_REFERENCE_STOPPED: True}
    )
    assert owner.last_update_success
    assert owner.read_diagnostics["reference"][KEY] is None


@pytest.mark.parametrize("change", ["endpoint", "owner"])
async def test_retired_reader_keeps_only_historical_words(
    hass,
    reference,  # noqa: F811
    change,
):
    entry, owner, unit = reference
    await owner.async_refresh()
    before = owner.read_diagnostics["reference"]
    assert before[KEY] == 7200 * 500 + 3600
    if change == "endpoint":
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "host": "replacement.invalid"}
        )
    else:
        entry.runtime_data = object()

    retired = owner.read_diagnostics["reference"]
    assert retired[KEY] is None
    assert retired["last_complete_raw_words"] == before["last_complete_raw_words"]
    assert unit.calls == [(4, 81, 1), *EXPECTED]


async def test_reject_inconsistent_snapshot(reference):  # noqa: F811
    _, owner, _ = reference
    await owner.async_refresh()
    block = owner._reference_complete_reads[-1]
    block["poll_id"] -= 1
    assert owner.read_diagnostics["reference"][KEY] is None
    block["poll_id"] += 1
    owner._reference_raw["4:59"] += 1
    assert owner.read_diagnostics["reference"][KEY] is None
    del owner._reference_raw["4:60"]
    assert owner.read_diagnostics["reference"][KEY] is None


@pytest.mark.parametrize(
    ("before", "after", "delta"),
    [
        ((1600, 100), (700, 100), -900),
        ((7199, 0), (0, 1), 1),
        ((0, 0), (0, 0), 0),
        ((7200, 1), (10, 2), None),
        ((100, 1), (0, 0xFFFF), None),
    ],
)
async def test_gap_uses_adjacent_complete_blocks_only(
    reference,  # noqa: F811
    before,
    after,
    delta,
):
    _, owner, unit = reference
    unit.words[4, 59], unit.words[4, 60] = before
    await owner.async_refresh()
    initial = owner.read_diagnostics["reference"]
    assert initial["current_read_gap"] is initial["last_completed_read_gap"] is None
    unit.fail_at, unit.reply = (4, 59), ModbusError("synthetic read failure")
    await owner.async_refresh()
    failed = owner.read_diagnostics["reference"]
    assert failed[KEY] is None
    gap = failed["current_read_gap"]
    assert gap["before"]["words"] == list(before)
    assert gap["before"]["poll_id"] == 1
    assert (
        gap["before"]["request_end_utc"]
        == initial["last_complete_poll_reads"][-1]["request_end_utc"]
    )
    assert gap["first_failure"]["address"] == 59
    assert gap["failed_cycles"] == 1
    gap["before"]["words"].clear()
    unit.fail_at = None
    unit.words[4, 59], unit.words[4, 60] = after
    await owner.async_refresh()
    recovered = owner.read_diagnostics["reference"]
    assert recovered["current_read_gap"] is None
    result = recovered["last_completed_read_gap"]
    assert result["before"]["words"] == list(before)
    assert result["after"]["words"] == list(after)
    assert result["after"]["poll_id"] == 3
    assert result["counter_delta_seconds"] == delta
    assert result["sample_interval_ns"] == (
        result["after"]["request_end_monotonic_ns"]
        - result["before"]["request_end_monotonic_ns"]
    )
    unit.words[4, 59], unit.words[4, 60] = 50, 2
    await owner.async_refresh()
    unit.fail_at = (3, 0)
    await owner.async_refresh()
    next_gap = owner.read_diagnostics["reference"]
    assert next_gap["current_read_gap"]["before"]["words"] == [50, 2]
    assert next_gap["last_completed_read_gap"] == result
    assert unit.calls == [(4, 81, 1), *EXPECTED * 4, EXPECTED[0]]


async def test_initial_failure_has_no_invented_counter(reference):  # noqa: F811
    _, owner, unit = reference
    unit.fail_at, unit.reply = (3, 0), ModbusError("synthetic read failure")
    await owner.async_refresh()
    unit.fail_at = None
    await owner.async_refresh()
    gap = owner.read_diagnostics["reference"]["last_completed_read_gap"]
    assert (
        gap["before"]
        is gap["sample_interval_ns"]
        is gap["counter_delta_seconds"]
        is None
    )
    assert gap["after"]["poll_id"] == 2
