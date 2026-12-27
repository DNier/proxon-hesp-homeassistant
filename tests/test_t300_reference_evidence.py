"""Reference blocks retain strict receipts and legacy journal compatibility."""

import copy
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.proxon_hesp.const import (
    T300_BLOCK_STRATEGIES,
    T300_READ_ESPHOME_CLOCK,
    T300_READ_ESPHOME_COMBINED,
    T300_READ_ESPHOME_D04,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_ESPHOME_TARGET,
)
from custom_components.proxon_hesp.t300_acquisition import T300Acquisition
from custom_components.proxon_hesp.t300_evidence import T300EvidenceRecorder
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tools.analyze_t300_acquisition import build_report
from tools.t300_cycles import analyze_reference_receipts
from tools.t300_journal import (
    REFERENCE_CONTROL_MODES,
    REFERENCE_READ_STRATEGY,
    JournalError,
    load_journal,
)
from tools.t300_journal import (
    REFERENCE_RANGES as READER_RANGES,
)


def record(recorder, function=3, address=0, count=4, *, words=None, error=None):
    start_utc, start_ns = datetime.now(UTC), time.monotonic_ns()
    return recorder.record(
        function=function,
        address=address,
        count=count,
        words=[100 + offset for offset in range(count)]
        if words is None and error is None
        else words,
        error=error,
        poll_id=1,
        request_start_utc=start_utc,
        request_end_utc=datetime.now(UTC),
        request_start_monotonic_ns=start_ns,
        request_end_monotonic_ns=time.monotonic_ns(),
    )


async def journal(hass, tmp_path, *, failed=False, control_strategy=None):
    hass.config.config_dir = str(tmp_path)
    # Recreate archived H201 metadata only in the offline test file.
    # Current runtime must reject this old profile as a writer.
    legacy = control_strategy == T300_READ_ESPHOME_CLOCK
    if legacy:
        with pytest.raises(ValueError, match="invalid_reference_control_mode"):
            T300EvidenceRecorder(control_strategy=control_strategy)
        control_strategy = T300_READ_ESPHOME_D04
    acquisition = T300Acquisition(
        hass,
        reference_read_only=control_strategy is None,
        control_strategy=control_strategy,
    )
    status = await acquisition.start(60, [])
    try:
        for function, address, count in REFERENCE_RANGES:
            assert record(
                acquisition.recorder,
                function,
                address,
                count,
                error="synthetic_read_error" if failed else None,
            )
            if failed:
                break
    finally:
        await acquisition.stop("reference_read_failure" if failed else "manual")
    path = tmp_path / "proxon_hesp" / status["journal_file"]
    if legacy:
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        for row in (rows[0], rows[-1]):
            row.update(read_strategy=T300_READ_ESPHOME_CLOCK, control_mode="h201")
        write_rows(path, rows)
    return acquisition, path


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def test_runtime_and_offline_reference_allowlists_are_identical():
    assert READER_RANGES == REFERENCE_RANGES
    assert {REFERENCE_READ_STRATEGY, *REFERENCE_CONTROL_MODES} == set(
        T300_BLOCK_STRATEGIES
    )


def test_legacy_defaults_and_records_do_not_gain_reference_fields():
    recorder = T300EvidenceRecorder()
    recorder.start(60)
    assert "read_strategy" not in recorder.status()
    assert record(recorder, 4, 13, 1, words=[1440])
    row = recorder.export()["records"][0]
    assert row["count"] == 1 and row["words"] == [1440]
    assert "read_strategy" not in row
    with pytest.raises(ValueError, match="invalid_count"):
        record(recorder)


@pytest.mark.parametrize("value", [1, "true", None, [], {}])
def test_reference_recorder_flag_is_an_exact_boolean(value):
    with pytest.raises(ValueError, match="invalid_reference_read_only"):
        T300EvidenceRecorder(reference_read_only=value)


@pytest.mark.parametrize(
    "identity",
    [(3, 0, 3), (3, 0, 5), (4, 13, 1), (4, 81, 1), (3, 39, 1), (4, 11, 125)],
)
def test_reference_flag_does_not_authorize_arbitrary_block_or_single_reads(identity):
    recorder = T300EvidenceRecorder(reference_read_only=True)
    recorder.start(60)
    with pytest.raises(ValueError, match="invalid_reference_request|invalid_count"):
        record(recorder, *identity)
    assert recorder.status()["record_count"] == 0
    assert recorder.status()["rejected_records"] == 1


@pytest.mark.parametrize(
    "words",
    [
        [],
        [1],
        [1, 2, 3],
        [1, 2, 3, 4, 5],
        [1, 2, 3, True],
        [1, 2, 3, 65536],
        (1, 2, 3, 4),
    ],
)
def test_reference_word_count_and_uint16_are_exact(words):
    recorder = T300EvidenceRecorder(reference_read_only=True)
    recorder.start(60)
    with pytest.raises(ValueError, match="invalid_register_words"):
        record(recorder, words=words)
    assert recorder.status()["record_count"] == 0


@pytest.mark.parametrize(
    ("strategy", "mode"),
    [
        (T300_READ_ESPHOME_REFERENCE, None),
        (T300_READ_ESPHOME_D04, "d04"),
        (T300_READ_ESPHOME_TARGET, "h0"),
        (T300_READ_ESPHOME_CLOCK, "h201"),
        (T300_READ_ESPHOME_COMBINED, "combined"),
    ],
)
async def test_seven_block_receipts_roundtrip_with_all_twenty_two_raw_words(
    hass, tmp_path, strategy, mode
):
    acquisition, path = await journal(
        hass, tmp_path, control_strategy=strategy if mode else None
    )
    original = path.read_bytes()
    parsed = load_journal(path)
    assert parsed.issues == [] and not parsed.coverage_blocked
    assert len(parsed.receipts) == 7
    assert sum(len(row["words"]) for row in parsed.receipts) == 22
    assert [row["sequence"] for row in parsed.receipts] == list(range(1, 8))
    assert [row["count"] for row in parsed.receipts] == [4, 2, 1, 6, 6, 1, 2]
    assert acquisition.summary()["rejected_records"] == 0
    report = build_report(path)
    for section in (
        parsed.header,
        parsed.footer,
        report["source"],
        report["observations"],
        report["register_coverage"],
    ):
        assert section["read_strategy"] == strategy
        if mode is None:
            assert "control_mode" not in section
        else:
            assert section["control_mode"] == mode
    assert report["register_coverage"]["request_count"] == 7
    assert report["register_coverage"]["returned_word_count"] == 22
    assert report["register_coverage"]["word_identities_received"] == 22
    observations = report["observations"]
    assert observations["counts"]["complete_reference_poll_count"] == 1
    assert observations["counts"]["transport_successful_reference_poll_count"] == 1
    assert observations["cycle_analysis_performed"] is False
    assert report["reference_window"]["observation_minimums_met"] is False
    assert "complete_core_poll_count" not in observations["counts"]
    assert path.read_bytes() == original


@pytest.mark.parametrize("control_strategy", [None, T300_READ_ESPHOME_CLOCK])
async def test_first_failed_block_is_one_error_receipt_without_fake_word_replies(
    hass, tmp_path, control_strategy
):
    acquisition, path = await journal(
        hass, tmp_path, failed=True, control_strategy=control_strategy
    )
    parsed = load_journal(path)
    assert parsed.issues == []
    assert len(parsed.receipts) == 1
    row = parsed.receipts[0]
    assert row["count"] == 4 and row["words"] is None
    assert row["backend_validated_response"] is False
    assert row["error"] == "synthetic_read_error"
    assert acquisition.summary()["record_count"] == 1
    report = build_report(path)
    counts = report["observations"]["counts"]
    assert counts["error_receipt_count"] == 1
    assert counts["incomplete_reference_poll_count"] == 1
    assert counts["complete_reference_poll_count"] == 0
    coverage = report["register_coverage"]
    assert coverage["request_count"] == 1 and coverage["returned_word_count"] == 0
    assert coverage["word_identities_received"] == 0
    assert sum(row["error"] for row in coverage["registers"]) == 4


async def test_reference_candidate_rejection_precedes_journal_creation(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    acquisition = T300Acquisition(hass, reference_read_only=True)
    with pytest.raises(ValueError, match="reference_candidates_disabled"):
        await acquisition.start(60, ["clock"])
    assert acquisition.summary()["capture_id"] is None
    assert not list(tmp_path.rglob("*.jsonl"))


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[1].update(count=3),
        lambda rows: rows[1].update(count=5),
        lambda rows: rows[1].update(address=1),
        lambda rows: rows[1].update(words=[1, 2]),
        lambda rows: rows[1].update(words=[1, 2, 3, 65536]),
        lambda rows: rows[1].update(words=[1, 2, 3, True]),
        lambda rows: rows[0].update(read_strategy="other_strategy"),
        lambda rows: rows[0].update(control_mode="d04"),
        lambda rows: rows[0].update(control_mode=None),
        lambda rows: rows[0].update(candidate_groups=["clock"]),
        lambda rows: rows[-1].pop("read_strategy"),
        lambda rows: rows[0].pop("read_strategy"),
    ],
)
async def test_forged_reference_shape_never_passes_offline_reader(
    hass, tmp_path, change
):
    _, path = await journal(hass, tmp_path)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    change(rows)
    edited = write_rows(tmp_path / "forged.jsonl", rows)
    with pytest.raises(JournalError):
        load_journal(edited)


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[0].pop("control_mode"),
        lambda rows: rows[0].pop("read_strategy"),
        lambda rows: rows[0].update(read_strategy=[]),
        lambda rows: rows[-1].update(control_mode=None),
        lambda rows: rows[-1].update(control_mode="h0"),
        lambda rows: rows[-1].update(
            read_strategy=T300_READ_ESPHOME_CLOCK, control_mode="h201"
        ),
        lambda rows: rows[0].update(candidate_groups=["clock"]),
        lambda rows: rows[1].update(function=3, address=201, count=1, words=[50]),
    ],
)
async def test_control_journal_requires_exact_profile_and_regular_blocks(
    hass, tmp_path, change
):
    _, path = await journal(hass, tmp_path, control_strategy=T300_READ_ESPHOME_D04)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    change(rows)
    with pytest.raises(JournalError):
        build_report(write_rows(tmp_path / "forged.jsonl", rows))


@pytest.mark.parametrize("control_strategy", [None, T300_READ_ESPHOME_TARGET])
async def test_reference_offline_cli_runs_without_home_assistant_packages(
    hass, tmp_path, control_strategy
):
    _, path = await journal(hass, tmp_path, control_strategy=control_strategy)
    original = path.read_bytes()
    script = Path(__file__).parents[1] / "tools/analyze_t300_acquisition.py"
    result = await hass.async_add_executor_job(
        lambda: subprocess.run(
            [sys.executable, "-S", str(script), str(path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    if control_strategy:
        assert report["source"]["control_mode"] == "h0"
    assert report["register_coverage"]["word_identities_received"] == 22
    assert path.read_bytes() == original


async def test_direct_reference_analyzer_rejects_mismatched_response_words(
    hass, tmp_path
):
    _, path = await journal(hass, tmp_path)
    rows = copy.deepcopy(load_journal(path).receipts)
    rows[0]["words"] = [1]
    with pytest.raises(ValueError, match="invalid_reference_words"):
        analyze_reference_receipts(rows)
