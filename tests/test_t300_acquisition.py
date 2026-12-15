"""Candidate acquisition uses the current read owner and preserves base data."""

import asyncio
import json
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from modbus_connection import ModbusError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.const import DOMAIN, PROFILE, PROFILE_T300
from custom_components.proxon_hesp.t300_services import async_register_t300_services
from tests.test_t300 import FakeUnit


@pytest.fixture
async def acquisition_owner(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    await hass.config.async_set_time_zone("Europe/Berlin")
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="synthetic-t300",
        data={"profile": PROFILE_T300, "unit_id": 21},
    )
    entry.add_to_hass(hass)
    unit = FakeUnit()
    clock = [17, 25, 5, 1, 1, 27, 1]  # 2027-01-01 Friday, synthetic.
    unit.words.update({(3, 200 + index): [word] for index, word in enumerate(clock)})
    unit.words[3, 25] = [0]
    owner = t300.T300Coordinator(hass, entry, unit)
    entry.runtime_data = owner
    yield entry, owner, unit
    await owner.acquisition.stop("test_cleanup")


async def test_default_poll_does_not_record_or_add_candidate_requests(
    acquisition_owner,
):
    _, owner, unit = acquisition_owner
    await owner._async_update_data()
    assert len(unit.calls) == 17
    assert owner.last_poll["success"] is True
    assert owner.acquisition.summary()["status"] == "idle"
    assert owner.acquisition.summary()["journal_file"] is None


async def test_candidate_receipts_are_journaled_and_sparse(acquisition_owner, tmp_path):
    _, owner, unit = acquisition_owner
    acquisition = owner.acquisition
    await acquisition.start(86400, ["legionella_config", "clock"])
    data = await owner._async_update_data()
    assert data["target_temperature"] == 49.5
    assert len(data) == 17
    assert len(unit.calls) == 17 + 1 + 14
    assert acquisition.results["legionella_config"]["raw_words"] == [0]
    assert acquisition.results["clock"]["error"] is None
    assert len(acquisition.results["clock"]["raw_words"]) == 14
    assert acquisition.summary()["unit_id"] == 21
    await owner._async_update_data()
    assert len(unit.calls) == 17 + 1 + 14 + 17
    await acquisition.stop()
    path = tmp_path / "proxon_hesp" / acquisition.summary()["journal_file"]
    journal = [json.loads(row) for row in path.read_text().splitlines()]
    assert journal[0]["kind"] == "session_start"
    assert journal[-1]["kind"] == "session_stop"
    receipts = [row for row in journal if row["kind"] == "receipt"]
    assert len(receipts) == len(unit.calls)
    assert {row["poll_id"] for row in receipts} == {1, 2}
    assert {row["function"] for row in receipts} == {3, 4}
    assert all(row["count"] == 1 for row in receipts)
    assert journal[-1]["wire_frames_available"] is False


async def test_failed_candidate_never_invalidates_base_values(acquisition_owner):
    _, owner, unit = acquisition_owner
    unit.words[3, 25] = ModbusError("synthetic candidate unavailable")
    await owner.acquisition.start(3600, ["legionella_config"])
    values = await owner._async_update_data()
    assert len(values) == 17
    assert owner.last_poll["success"] is True
    assert (
        owner.acquisition.results["legionella_config"]["error"]
        == "candidate_read_failed"
    )
    receipts = owner.acquisition.recorder.export()["records"]
    assert receipts[-1]["words"] is None
    assert receipts[-1]["error"] == "ModbusError"


async def test_clock_calendar_change_between_passes_is_not_accepted(acquisition_owner):
    _, owner, unit = acquisition_owner
    original = unit.read_holding_registers
    reads = 0

    async def read(address, count):
        nonlocal reads
        words = await original(address, count)
        if address == 203:
            reads += 1
            if reads == 2:
                return [8]  # Same weekday/hour/minute, but a different date.
        return words

    unit.read_holding_registers = read
    await owner.acquisition.start(3600, ["clock"])
    await owner._async_update_data()
    assert owner.acquisition.results["clock"]["error"] == "clock_changed_during_read"
    assert owner.last_poll["success"] is True


async def test_backend_value_error_is_only_a_stable_code(acquisition_owner):
    _, owner, unit = acquisition_owner
    unit.words[3, 200] = ValueError("private endpoint details must not be copied")
    await owner.acquisition.start(3600, ["clock"])
    await owner._async_update_data()
    assert owner.acquisition.results["clock"]["error"] == "candidate_read_failed"
    exported = json.dumps(owner.acquisition.recorder.export())
    assert "private endpoint" not in exported
    assert "ValueError" in exported


async def test_stop_during_candidate_spacing_sends_no_later_candidate(
    acquisition_owner,
):
    _, owner, unit = acquisition_owner
    await owner.acquisition.start(3600, ["legionella_config"])
    original_sleep = asyncio.sleep

    async def spacing(seconds):
        if len(unit.calls) == 17:
            owner.acquisition.recorder.stop()
        await original_sleep(0)

    with patch.object(t300.asyncio, "sleep", side_effect=spacing):
        await owner._async_update_data()
    assert len(unit.calls) == 17


async def test_two_polls_are_serialized_and_closing_blocks_reads(acquisition_owner):
    _, owner, unit = acquisition_owner
    await asyncio.gather(owner._async_update_data(), owner._async_update_data())
    assert unit.max_active == 1
    assert len(unit.calls) == 34
    owner.closing = True
    with pytest.raises(asyncio.CancelledError, match="entry_unloading"):
        await owner._async_update_data()
    assert len(unit.calls) == 34


@pytest.fixture
async def acquisition_services(hass, acquisition_owner):
    entry, owner, unit = acquisition_owner
    async_register_t300_services(hass)
    # Only the state and runtime are needed: no production setup/connection.
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    try:
        await owner.async_refresh()
        yield entry, owner, unit
    finally:
        entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)


async def test_services_start_export_and_stop_without_extra_bus_reads(
    hass, acquisition_services
):
    entry, owner, unit = acquisition_services
    calls = len(unit.calls)
    response = await hass.services.async_call(
        DOMAIN,
        "start_t300_acquisition",
        {"config_entry_id": entry.entry_id, "duration_seconds": 3600},
        blocking=True,
        return_response=True,
    )
    assert response["status"] == "recording"
    assert len(unit.calls) == calls
    await owner._async_update_data()
    response = await hass.services.async_call(
        DOMAIN,
        "read_t300_acquisition",
        {"config_entry_id": entry.entry_id, "limit": 2},
        blocking=True,
        return_response=True,
    )
    assert len(response["records"]) == 2
    assert response["has_more"] is True
    assert len(unit.calls) == calls + 17
    await hass.services.async_call(
        DOMAIN,
        "stop_t300_acquisition",
        {"config_entry_id": entry.entry_id},
        blocking=True,
    )
    assert not owner.acquisition.recording


@pytest.mark.parametrize(
    "params,key",
    [
        ({"capture_id": "different-session"}, "t300_capture_mismatch"),
        ({"after_sequence": 100}, "t300_invalid_cursor"),
    ],
)
async def test_export_rejects_mismatched_cursors(
    hass, acquisition_services, params, key
):
    entry, _, unit = acquisition_services
    calls = len(unit.calls)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "read_t300_acquisition",
            {"config_entry_id": entry.entry_id, **params},
            blocking=True,
            return_response=True,
        )
    assert err.value.translation_key == key
    assert len(unit.calls) == calls


async def test_queued_start_rechecks_failed_poll_and_runtime(
    hass, acquisition_services
):
    entry, owner, _ = acquisition_services
    await owner.operation_lock.acquire()
    task = asyncio.create_task(
        hass.services.async_call(
            DOMAIN,
            "start_t300_acquisition",
            {"config_entry_id": entry.entry_id},
            blocking=True,
        )
    )
    await asyncio.sleep(0)
    owner.last_update_success = False
    owner.operation_lock.release()
    with pytest.raises(ServiceValidationError) as err:
        await task
    assert err.value.translation_key == "t300_no_recent_data"
    assert owner.acquisition.summary()["capture_id"] is None


async def test_hesp_entry_cannot_use_t300_acquisition(hass):
    async_register_t300_services(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={"profile": PROFILE})
    entry.add_to_hass(hass)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "start_t300_acquisition",
            {"config_entry_id": entry.entry_id},
            blocking=True,
        )
    assert err.value.translation_key == "t300_entry_required"


NEW_GROUPS = (
    "d_settings",
    "pv_settings",
    "fan_settings",
    "thermal_settings",
    "defrost_pressure_settings",
    "interface_settings",
    "serial_settings",
    "unassigned_heat_e",
    "alternate_target",
    "heater_counter",
)


@pytest.mark.parametrize("group", NEW_GROUPS)
async def test_explicit_new_source_group_records_only_selected_single_reads(
    acquisition_owner, tmp_path, group
):
    from custom_components.proxon_hesp.t300_acquisition import CANDIDATES
    from tools.t300_journal import load_journal

    _entry, owner, unit = acquisition_owner
    reads = CANDIDATES[group][1]
    for function, address in reads:
        unit.words[function, address] = [1234]
    await owner.acquisition.start(3600, [group])
    values = await owner._async_update_data()
    assert len(values) == 17
    assert unit.calls[17:] == [(function, address, 1) for function, address in reads]
    assert set(owner.acquisition.results) == {group}
    result = owner.acquisition.results[group]
    assert result["raw_words"] == [1234] * len(reads)
    assert result["interpretation"] == "unconfirmed_candidate"
    await owner.acquisition.stop()
    journal = load_journal(
        tmp_path / "proxon_hesp" / owner.acquisition.summary()["journal_file"]
    )
    assert journal.issues == []
    assert len(journal.receipts) == 17 + len(reads)
    assert {receipt["function"] for receipt in journal.receipts} <= {3, 4}
    assert all(receipt["count"] == 1 for receipt in journal.receipts)


async def test_independent_settings_continue_after_error_without_repeating_a_field(
    acquisition_owner,
):
    from custom_components.proxon_hesp.t300_acquisition import CANDIDATES

    _entry, owner, unit = acquisition_owner
    reads = CANDIDATES["d_settings"][1]
    for index, identity in enumerate(reads):
        unit.words[identity] = [100 + index]
    unit.words[3, 6] = ModbusError("synthetic unsupported source field")
    unit.words[3, 9] = [0xFFFF]
    await owner.acquisition.start(3600, ["d_settings"])
    values = await owner._async_update_data()
    assert values["software"] == "0038"
    assert len(unit.calls) == 23
    assert unit.calls[17:] == [(function, address, 1) for function, address in reads]
    result = owner.acquisition.results["d_settings"]
    assert result["error"] == "candidate_read_failed"
    assert result["raw_words"] == [100]  # Prefix only; no false positional mapping.
    receipts = owner.acquisition.recorder.export()["records"][17:]
    assert receipts[1]["words"] is None
    assert receipts[1]["error"] == "ModbusError"
    assert receipts[2]["words"] == [0xFFFF]
    assert receipts[-1]["words"] == [105]
    assert owner.last_poll["success"]


async def test_static_source_fields_are_not_repeated_in_the_next_core_poll(
    acquisition_owner,
):
    from custom_components.proxon_hesp.t300_acquisition import CANDIDATES

    _entry, owner, unit = acquisition_owner
    for identity in CANDIDATES["serial_settings"][1]:
        unit.words[identity] = [1]
    await owner.acquisition.start(3600, ["serial_settings"])
    await owner._async_update_data()
    assert len(unit.calls) == 20
    await owner._async_update_data()
    assert len(unit.calls) == 37
    assert not any(function == 6 for function, _address, _count in unit.calls)


async def test_capture_limit_mid_settings_group_preserves_unattempted_fields(
    acquisition_owner,
):
    from custom_components.proxon_hesp.t300_acquisition import CANDIDATES
    from tools.t300_coverage import analyze_coverage

    _entry, owner, unit = acquisition_owner
    reads = CANDIDATES["d_settings"][1]
    for identity in reads:
        unit.words[identity] = [1]
    owner.acquisition.recorder.max_entries = 20
    await owner.acquisition.start(3600, ["d_settings"])
    await owner._async_update_data()
    snapshot = owner.acquisition.recorder.export()
    assert snapshot["status"] == "entry_limit"
    assert len(unit.calls) == 20
    assert len(snapshot["records"]) == 20
    report = analyze_coverage(snapshot["records"], selected_groups=["d_settings"])
    missing = {
        (row["function"], row["address"])
        for row in report["selected_but_not_attempted"]
    }
    assert missing == set(reads[3:])
    assert (
        owner.acquisition.results["d_settings"]["error"]
        == "capture_ended_during_candidate"
    )
