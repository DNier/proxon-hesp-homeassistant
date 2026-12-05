"""Adversarial offline journal parsing, using the real register receipt schema."""

import copy
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.proxon_hesp.t300_evidence import T300EvidenceRecorder
from tools import t300_journal as reader
from tools.t300_journal import Journal, JournalError, load_journal


@pytest.fixture
def journal_rows():
    recorder = T300EvidenceRecorder()

    def summary(kind, state, cursor):
        return {
            "kind": kind,
            **state,
            "unit_id": 20,
            "profile": "t300_v38_modbus",
            "source": "existing_ha_t300_owner",
            "candidate_groups": [],
            "candidate_results": {},
            "journal_file": f"t300-{state['capture_id']}.jsonl",
            "journal_last_sequence": cursor,
            "journal_error": None,
            "stop_reason": None if state["active"] else state["status"],
        }

    header = summary("session_start", recorder.start(60), 0)
    for index, value in enumerate((1440, 1460)):
        utc, mono = datetime.now(UTC), time.monotonic_ns()
        assert recorder.record(
            function=4,
            address=13 + index,
            words=[value],
            poll_id=index + 1,
            request_start_utc=utc,
            request_end_utc=datetime.now(UTC),
            request_start_monotonic_ns=mono,
            request_end_monotonic_ns=time.monotonic_ns(),
        )
    receipts = [{"kind": "receipt", **row} for row in recorder.export()["records"]]
    footer = summary("session_stop", recorder.stop(), receipts[-1]["sequence"])
    return [header, *receipts, footer]


def write_rows(tmp_path, rows):
    path = tmp_path / "copied-journal.jsonl"
    path.write_bytes(b"".join(json.dumps(row).encode() + b"\n" for row in rows))
    return path


def codes(journal):
    return {item["code"] for item in journal.issues}


def test_real_receipt_schema_roundtrips_and_source_bytes_are_preserved(
    tmp_path, journal_rows
):
    path = write_rows(tmp_path, journal_rows)
    original = path.read_bytes()
    journal = load_journal(path)
    assert isinstance(journal, Journal)
    assert journal.header == journal_rows[0]
    assert journal.receipts == journal_rows[1:3]
    assert journal.footer == journal_rows[-1]
    assert journal.issues == []
    assert journal.coverage_blocked is False
    assert journal.source_sha256 == hashlib.sha256(original).hexdigest()
    assert journal.source_size_bytes == len(original)
    assert path.read_bytes() == original
    assert journal.header["wire_frames_available"] is False
    assert journal.header["format"] == "raw_register_words"


@pytest.mark.parametrize("tail", [b'{"kind":"receipt",', b"\xe2\x82", b"{}"])
def test_partial_tail_is_hashed_but_never_admitted(tmp_path, journal_rows, tail):
    path = write_rows(tmp_path, journal_rows[:-1])
    with path.open("ab") as output:
        output.write(tail)
    original = path.read_bytes()
    journal = load_journal(path)
    assert len(journal.receipts) == 2
    assert journal.footer is None
    assert {"incomplete_last_line", "missing_footer"} <= codes(journal)
    assert journal.coverage_blocked
    assert all(item["blocks_coverage"] for item in journal.issues)
    assert journal.source_sha256 == hashlib.sha256(original).hexdigest()
    assert journal.source_size_bytes == len(original)


def test_complete_json_without_final_lf_is_still_an_uncommitted_tail(
    tmp_path, journal_rows
):
    path = write_rows(tmp_path, journal_rows)
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    journal = load_journal(path)
    assert journal.footer is None
    assert "incomplete_last_line" in codes(journal)
    assert journal.coverage_blocked


@pytest.mark.parametrize(
    "attack",
    [
        lambda raw: raw.replace(
            b'"format_version": 1', b'"format_version": 1, "format_version": 1', 1
        ),
        lambda raw: raw.replace(
            b'"candidate_results": {}', b'"candidate_results": {"x":0,"x":1}', 1
        ),
        lambda raw: raw.replace(
            b'"elapsed_seconds": ', b'"elapsed_seconds": NaN, "unused": ', 1
        ),
        lambda raw: raw.replace(
            b'"elapsed_seconds": ', b'"elapsed_seconds": 1e9999, "unused": ', 1
        ),
        lambda raw: b"\xff\n" + raw,
    ],
)
def test_duplicate_keys_nonfinite_json_and_invalid_utf8_fail_closed(
    tmp_path, journal_rows, attack
):
    path = write_rows(tmp_path, journal_rows)
    path.write_bytes(attack(path.read_bytes()))
    with pytest.raises(JournalError, match="invalid_json"):
        load_journal(path)


@pytest.mark.parametrize(
    "index,key,value",
    [
        (0, "status", []),
        (0, "status", {}),
        (0, "elapsed_seconds", 10**400),
        (0, "elapsed_seconds", True),
        (0, "unit_id", True),
        (0, "format_version", True),
        (0, "address_basis", False),
        (0, "capture_id", "not-a-uuid"),
        (0, "wire_frames_available", True),
        (0, "source", "other_receiver"),
        (0, "profile", "other_profile"),
        (0, "kind", []),
        (0, "kind", {}),
        (0, "candidate_groups", [[]]),
        (0, "candidate_results", []),
        (1, "kind", True),
        (1, "function", 6),
        (1, "count", 2),
        (1, "address", True),
        (1, "words", [True]),
        (1, "words", [65536]),
        (1, "words", []),
        (1, "backend_validated_response", 1),
        (1, "duration_ns", True),
        (1, "request_start_utc", "2020-01-01T00:00:00"),
        (1, "request_start_monotonic_ns", "100"),
        (3, "status", []),
        (3, "record_count", True),
    ],
)
def test_adversarial_types_and_unsupported_schema_always_raise_journal_error(
    tmp_path, journal_rows, index, key, value
):
    journal_rows[index][key] = value
    path = write_rows(tmp_path, journal_rows)
    with pytest.raises(JournalError):
        load_journal(path)


def test_foreign_capture_and_unknown_wire_claims_are_rejected(tmp_path, journal_rows):
    altered = copy.deepcopy(journal_rows)
    altered[1]["capture_id"] = "12345678123442348234123456789abc"
    with pytest.raises(JournalError, match="capture_id_mismatch"):
        load_journal(write_rows(tmp_path, altered))
    altered = copy.deepcopy(journal_rows)
    altered[-1]["capture_id"] = "12345678123442348234123456789abc"
    altered[-1]["journal_file"] = f"t300-{altered[-1]['capture_id']}.jsonl"
    with pytest.raises(JournalError, match="capture_id_mismatch"):
        load_journal(write_rows(tmp_path, altered))
    journal_rows[1]["crc_valid"] = True
    with pytest.raises(JournalError, match="unsupported_receipt_fields"):
        load_journal(write_rows(tmp_path, journal_rows))


@pytest.mark.parametrize("second", [1, 0])
def test_duplicate_or_decreasing_sequences_are_fatal(tmp_path, journal_rows, second):
    if second == 0:
        journal_rows[1]["sequence"] = 2
        journal_rows[2]["sequence"] = 1
    else:
        journal_rows[2]["sequence"] = 1
    with pytest.raises(JournalError, match="nonincreasing_sequence"):
        load_journal(write_rows(tmp_path, journal_rows))


@pytest.mark.parametrize("missing", [1, 2])
def test_missing_receipts_and_footer_counts_block_coverage(
    tmp_path, journal_rows, missing
):
    del journal_rows[missing]
    journal = load_journal(write_rows(tmp_path, journal_rows))
    assert "footer_counter_mismatch" in codes(journal)
    assert {"sequence_gap", "missing_tail_sequences"} & codes(journal)
    assert journal.coverage_blocked


@pytest.mark.parametrize(
    "index,key,value,expected",
    [
        (0, "error_records", 1, "noninitial_header_counters"),
        (0, "truncated", True, "noninitial_header_state"),
        (1, "backend_validated_response", False, "backend_validation_flag_mismatch"),
        (1, "clock_discontinuity", True, "clock_discontinuity_flag_mismatch"),
        (1, "overlaps_previous_request", True, "request_overlap_flag_mismatch"),
        (1, "started_before_capture", True, "capture_boundary_flag_mismatch"),
        (3, "record_count", 3, "footer_counter_mismatch"),
        (3, "journal_last_sequence", 0, "journal_cursor_mismatch"),
        (3, "stopped_utc", None, "stop_timestamp_pair_mismatch"),
        (3, "elapsed_seconds", 59.0, "session_duration_mismatch"),
    ],
)
def test_parseable_contradictions_are_explicit_coverage_blockers(
    tmp_path, journal_rows, index, key, value, expected
):
    journal_rows[index][key] = value
    journal = load_journal(write_rows(tmp_path, journal_rows))
    assert expected in codes(journal)
    assert journal.coverage_blocked


def test_timestamp_math_and_between_request_clock_jump_are_checked(
    tmp_path, journal_rows
):
    journal_rows[1]["duration_ns"] += 1
    journal_rows[1]["utc_minus_monotonic_duration_ns"] += 1
    for key in ("request_start_utc", "request_end_utc"):
        stamp = datetime.fromisoformat(journal_rows[2][key]) + timedelta(seconds=5)
        journal_rows[2][key] = stamp.isoformat()
    journal = load_journal(write_rows(tmp_path, journal_rows))
    assert {
        "request_duration_mismatch",
        "request_clock_delta_mismatch",
        "between_request_clock_discontinuity",
    } <= codes(journal)
    assert journal.coverage_blocked


def test_append_during_read_is_a_bounded_hashed_prefix(
    tmp_path, journal_rows, monkeypatch
):
    path = write_rows(tmp_path, journal_rows)
    original = path.read_bytes()
    fstat = reader.os.fstat
    calls = 0

    def grow_after_stat(fd):
        nonlocal calls
        result = fstat(fd)
        calls += 1
        if calls == 1:
            with path.open("ab") as output:
                output.write(b'{"kind":"not-part-of-snapshot"}\n')
        return result

    monkeypatch.setattr(reader.os, "fstat", grow_after_stat)
    journal = load_journal(path)
    assert "source_changed_during_read" in codes(journal)
    assert journal.source_size_bytes == len(original)
    assert journal.source_sha256 == hashlib.sha256(original).hexdigest()
    assert len(journal.receipts) == 2


def test_opposing_clock_steps_at_session_edges_do_not_cancel_out(
    tmp_path, journal_rows
):
    for row in journal_rows[1:3]:
        for key in ("request_start_utc", "request_end_utc"):
            row[key] = (
                datetime.fromisoformat(row[key]) + timedelta(seconds=5)
            ).isoformat()
    journal = load_journal(write_rows(tmp_path, journal_rows))
    assert {
        "capture_start_clock_discontinuity",
        "capture_stop_clock_discontinuity",
    } <= codes(journal)
    assert journal.coverage_blocked


def test_issue_budget_and_recorded_limit_flags_are_checked(
    tmp_path, journal_rows, monkeypatch
):
    journal_rows[-1]["status"] = "entry_limit"
    journal_rows[-1]["stop_reason"] = "manual"
    journal = load_journal(write_rows(tmp_path, journal_rows))
    assert {"stop_reason_mismatch", "truncation_flag_mismatch"} <= codes(journal)
    monkeypatch.setattr(reader, "MAX_ISSUES", 1)
    with pytest.raises(JournalError, match="issue_limit"):
        load_journal(write_rows(tmp_path, journal_rows))


def test_hard_source_line_receipt_and_line_count_limits(
    tmp_path, journal_rows, monkeypatch
):
    path = tmp_path / "large.jsonl"
    with path.open("wb") as output:
        output.truncate(reader.MAX_SOURCE_BYTES + 1)
    with pytest.raises(JournalError, match="source_size_limit"):
        load_journal(path)
    path.write_bytes(b"x" * (reader.MAX_LINE_BYTES + 1) + b"\n")
    with pytest.raises(JournalError, match="line_size_limit"):
        load_journal(path)
    path = write_rows(tmp_path, journal_rows)
    monkeypatch.setattr(reader, "MAX_LINES", 2)
    with pytest.raises(JournalError, match="line_count_limit"):
        load_journal(path)
    monkeypatch.setattr(reader, "MAX_LINES", 100)
    monkeypatch.setattr(reader, "MAX_RECEIPTS", 1)
    journal_rows[0]["max_entries"] = journal_rows[-1]["max_entries"] = 1
    with pytest.raises(JournalError, match="receipt_count_limit"):
        load_journal(write_rows(tmp_path, journal_rows))


def test_extra_sessions_or_rows_after_footer_are_fatal(tmp_path, journal_rows):
    journal_rows.append(copy.deepcopy(journal_rows[1]))
    with pytest.raises(JournalError, match="data_after_footer"):
        load_journal(write_rows(tmp_path, journal_rows))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires POSIX FIFO")
def test_nonregular_input_is_rejected_without_waiting_for_a_writer(tmp_path):
    path = tmp_path / "pipe"
    os.mkfifo(path)
    with pytest.raises(JournalError, match="not_regular_file"):
        load_journal(path)


def test_reader_runs_without_site_packages_or_home_assistant(tmp_path, journal_rows):
    path = write_rows(tmp_path, journal_rows)
    source = Path(reader.__file__).resolve()
    script = (
        "import importlib.util,sys; "
        "s=importlib.util.spec_from_file_location('offline_journal',sys.argv[1]); "
        "m=importlib.util.module_from_spec(s);sys.modules[s.name]=m;"
        "s.loader.exec_module(m); "
        "j=m.load_journal(sys.argv[2]); "
        "assert not any(k.startswith('homeassistant') for k in sys.modules); "
        "assert len(j.receipts)==2 and not j.coverage_blocked"
    )
    run = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script, str(source), str(path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert run.returncode == 0, run.stderr
