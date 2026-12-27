"""Verify closed snapshots against the recorder's own session and read plan."""

import asyncio
import json
from datetime import datetime, timedelta

import pytest
from modbus_connection import ModbusError

from custom_components.proxon_hesp.t300_acquisition import CANDIDATES
from tests.test_t300_acquisition import acquisition_owner as acquisition_owner
from tests.test_t300_reference_evidence import journal, record, write_rows
from tools.t300_cycles import READ_PLAN
from tools.verify_t300_archive import verify


def _rows(path):
    return [json.loads(row) for row in path.read_text().splitlines()]


def _damaged(tmp_path, rows, reason):
    copy = write_rows(tmp_path / "synthetic-copy.jsonl", rows)
    saved = copy.read_bytes()
    report = verify(copy)
    assert copy.read_bytes() == saved
    assert report["readable"] and not report["ready"]
    assert reason in report["reasons"]


@pytest.mark.parametrize(
    "damage", ["changed_count", "missing_predecessor", "entry_limit", "byte_limit"]
)
async def test_footer_cannot_rewrite_capture_lineage_or_hide_a_limit(
    hass, tmp_path, damage
):
    _, path = await journal(hass, tmp_path)
    rows = _rows(path)
    start, stop = rows[0], rows[-1]
    if damage == "changed_count":
        stop["replacements"] += 1
    elif damage == "missing_predecessor":
        start["replacements"] = stop["replacements"] = 1
    elif damage == "entry_limit":
        start["max_entries"] = stop["max_entries"] = stop["record_count"]
    else:
        start["max_bytes"] = stop["max_bytes"] = stop["stored_json_bytes"]
    reason = "replacement_mismatch" if "limit" not in damage else "unreported_limit"
    _damaged(tmp_path, rows, reason)


async def test_initial_header_cannot_come_after_the_first_receipt(hass, tmp_path):
    _, path = await journal(hass, tmp_path)
    rows = _rows(path)
    rows[0]["elapsed_seconds"] = 59
    _damaged(tmp_path, rows, "header_time_mismatch")


async def test_new_and_replacement_sessions_keep_their_own_boundaries(
    acquisition_owner, tmp_path
):
    _, owner, _ = acquisition_owner
    paths = []
    for replacement in (False, True, True):
        state = await owner.acquisition.start(3600, [], replace=replacement)
        paths.append(tmp_path / "proxon_hesp" / state["journal_file"])
        await owner._async_update_data()
        await owner.acquisition.stop()
    assert all(verify(path)["ready"] for path in paths)
    rows = _rows(paths[1])
    for row in (rows[0], rows[-1]):
        row["replaced_capture"]["records"] += 1
    _damaged(tmp_path, rows, "replacement_mismatch")
    rows = _rows(paths[2])
    for row in (rows[0], rows[-1]):
        row.update(replacements=0, replaced_capture=None)
    _damaged(tmp_path, rows, "replacement_mismatch")


async def _single(owner, tmp_path, groups):
    state = await owner.acquisition.start(3600, groups)
    await owner._async_update_data()
    await owner.acquisition.stop()
    return tmp_path / "proxon_hesp" / state["journal_file"]


@pytest.mark.parametrize("damage", ["missing", "words", "ended", "stale"])
async def test_closing_summary_must_match_last_candidate_attempt(
    acquisition_owner, tmp_path, damage
):
    _, owner, _ = acquisition_owner
    rows = _rows(await _single(owner, tmp_path, ["clock"]))
    results = rows[-1]["candidate_results"]
    if damage == "missing":
        results.clear()
    elif damage == "words":
        results["clock"]["raw_words"][0] += 1
    elif damage == "ended":
        results["clock"]["error"] = "capture_ended_during_candidate"
    else:
        results["clock"]["observed_at_utc"] = "2001-01-01T00:00:00Z"
    _damaged(tmp_path, rows, "candidate_summary_mismatch")


@pytest.mark.parametrize("key", ["clock", "legionella_elapsed"])
async def test_missing_second_pass_cannot_hide_behind_distinct_addresses(
    acquisition_owner, tmp_path, key
):
    _, owner, _ = acquisition_owner
    acq = owner.acquisition
    state = await acq.start(3600, [key])
    _, plan = CANDIDATES[key]
    first_pass = plan[: len(plan) // 2]
    # Emit a true single-pass capture with consistent byte and row counts.
    # These groups normally require a second pass in the same poll.
    for function, address, *_ in [*READ_PLAN, *first_pass]:
        assert record(acq.recorder, function, address, 1, words=[1])
    acq.candidate_result(key, [1] * len(first_pass), None)
    await acq.stop()
    report = verify(tmp_path / "proxon_hesp" / state["journal_file"])
    assert not report["ready"] and "incomplete_candidate" in report["reasons"]


async def test_failed_independent_candidate_keeps_success_prefix_and_later_receipts(
    acquisition_owner, tmp_path
):
    _, owner, unit = acquisition_owner
    for pair in CANDIDATES["d_settings"][1]:
        unit.words[pair] = [12]
    unit.words[3, 6] = ModbusError("synthetic")
    path = await _single(owner, tmp_path, ["d_settings"])
    report = verify(path)
    assert report["ready"] and report["status"] == "complete_with_errors"
    assert report["receipts"] == 23 and report["error_receipts"] == 1


@pytest.mark.parametrize(
    "groups", [[], ["legionella_config", "clock"], ["clock", "legionella_config"]]
)
async def test_legacy_d04_precedes_sparse_candidates_without_replacing_their_result(
    acquisition_owner, tmp_path, monkeypatch, groups
):
    _, owner, unit = acquisition_owner

    async def d04():
        await owner._read_word(3, 25, stage="d04_control")

    monkeypatch.setattr(owner, "_read_controls", d04)
    state = await owner.acquisition.start(3600, groups)
    await owner._async_update_data()
    unit.words[3, 25] = [1]
    await owner._async_update_data()
    await owner.acquisition.stop()
    path = tmp_path / "proxon_hesp" / state["journal_file"]
    report = verify(path)
    assert report["ready"] and report["complete_polls"] == 2
    assert report["receipts"] == 36 + (15 if groups else 0)
    if groups:
        rows = _rows(path)
        rows[-1]["candidate_results"]["legionella_config"]["raw_words"] = [1]
        _damaged(tmp_path, rows, "candidate_summary_mismatch")


@pytest.mark.parametrize("groups", [[], ["legionella_config"], ["clock"]])
async def test_legacy_control_missing_from_later_poll_is_not_a_complete_copy(
    acquisition_owner, tmp_path, monkeypatch, groups
):
    _, owner, _ = acquisition_owner

    async def d04():
        await owner._read_word(3, 25, stage="d04_control")

    state = await owner.acquisition.start(3600, groups)
    with monkeypatch.context() as first_poll:
        first_poll.setattr(owner, "_read_controls", d04)
        await owner._async_update_data()
    # Keep both core polls and the recorder's true sequence, counters and
    # candidate summaries. Only the second control observation is missing.
    if groups == ["clock"]:
        owner.acquisition._next_due.clear()
    await owner._async_update_data()
    await owner.acquisition.stop()
    report = verify(tmp_path / "proxon_hesp" / state["journal_file"])
    assert report["complete_polls"] == 2
    assert report["readable"] and not report["ready"]
    assert report["reasons"] == ["incomplete_d04_control"]


async def test_optional_h25_alone_need_not_repeat_in_the_next_poll(
    acquisition_owner, tmp_path
):
    _, owner, _ = acquisition_owner
    state = await owner.acquisition.start(3600, ["legionella_config"])
    await owner._async_update_data()
    await owner._async_update_data()
    await owner.acquisition.stop()
    report = verify(tmp_path / "proxon_hesp" / state["journal_file"])
    assert report["ready"] and report["complete_polls"] == 2
    assert report["receipts"] == 2 * len(READ_PLAN) + 1


async def test_unselected_candidate_cannot_be_substituted_for_a_legacy_control(
    acquisition_owner, tmp_path
):
    _, owner, _ = acquisition_owner
    rows = _rows(await _single(owner, tmp_path, ["legionella_config"]))
    for row in (rows[0], rows[-1]):
        row.update(candidate_groups=[], candidate_results={})
    rows[-2]["address"] = 26
    _damaged(tmp_path, rows, "unexpected_register")


async def test_complete_prior_clock_sample_does_not_hide_a_failed_last_attempt(
    acquisition_owner, tmp_path
):
    _, owner, unit = acquisition_owner
    state = await owner.acquisition.start(3600, ["clock"])
    await owner._async_update_data()
    earlier = owner.acquisition.summary()["candidate_results"]
    owner.acquisition._next_due.clear()
    unit.words[3, 205] = ModbusError("synthetic")
    await owner._async_update_data()
    await owner.acquisition.stop()
    path = tmp_path / "proxon_hesp" / state["journal_file"]
    report = verify(path)
    assert report["ready"] and report["status"] == "complete_with_errors"
    rows = _rows(path)
    rows[-1]["candidate_results"] = earlier
    _damaged(tmp_path, rows, "candidate_summary_mismatch")


async def test_cancelled_final_request_is_not_a_completed_session(
    acquisition_owner, tmp_path
):
    _, owner, unit = acquisition_owner
    unit.words[3, 39] = asyncio.CancelledError()
    state = await owner.acquisition.start(3600, [])
    with pytest.raises(asyncio.CancelledError):
        await owner._async_update_data()
    await owner.acquisition.stop()
    report = verify(tmp_path / "proxon_hesp" / state["journal_file"])
    assert report["receipts"] == 17 and report["error_receipts"] == 1
    assert not report["ready"] and "cancelled_request" in report["reasons"]


async def test_quiet_tail_without_missing_sequences_warns_but_preserves_archive(
    acquisition_owner, tmp_path
):
    _, owner, _ = acquisition_owner
    rows = _rows(await _single(owner, tmp_path, []))
    stop = rows[-1]
    stop["stopped_monotonic_ns"] += 300_000_000_000
    stop["elapsed_seconds"] += 300
    stop["stopped_utc"] = (
        datetime.fromisoformat(stop["stopped_utc"]) + timedelta(seconds=300)
    ).isoformat()
    report = verify(write_rows(tmp_path / "quiet.jsonl", rows))
    assert report["ready"] and report["poll_gaps"] == 0
    assert report["warnings"] == ["long_poll_interval"]
