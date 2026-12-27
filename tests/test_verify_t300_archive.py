"""Verify synthetic journals emitted by the actual bounded T300 recorder."""

import json
import subprocess
import sys

import pytest
from modbus_connection import ModbusError

from custom_components.proxon_hesp.const import (
    T300_READ_ESPHOME_CLOCK,
    T300_READ_ESPHOME_COMBINED,
    T300_READ_ESPHOME_D04,
    T300_READ_ESPHOME_TARGET,
)
from tests.test_t300_acquisition import acquisition_owner as acquisition_owner
from tests.test_t300_reference_evidence import journal, write_rows
from tools.verify_t300_archive import main, verify


@pytest.mark.parametrize(
    "strategy",
    [
        None,
        T300_READ_ESPHOME_D04,
        T300_READ_ESPHOME_TARGET,
        T300_READ_ESPHOME_COMBINED,
        T300_READ_ESPHOME_CLOCK,  # Archived 0.18.1 metadata, no clock action.
    ],
)
async def test_all_block_variants_keep_seven_receipts_and_no_private_fields(
    hass, tmp_path, strategy
):
    capture, path = await journal(hass, tmp_path, control_strategy=strategy)
    original = path.read_bytes()
    report = verify(path)
    assert report["ready"] and report["status"] == "complete"
    assert report["readable"] and not report["warnings"]
    assert report["plan"] == "blocks"
    assert report["receipts"] == 7 and report["returned_words"] == 22
    assert report["complete_polls"] == 1 and report["partial_polls"] == 0
    assert not report["reasons"] and not report["integrity_issues"]
    text = json.dumps(report)
    assert capture.summary()["capture_id"] not in text
    assert capture.summary()["started_utc"] not in text
    assert str(tmp_path) not in text
    assert path.read_bytes() == original


async def test_live_snapshot_is_incomplete_until_real_footer(
    acquisition_owner, tmp_path
):
    _, owner, _ = acquisition_owner
    status = await owner.acquisition.start(3600, ["clock"])
    path = tmp_path / "proxon_hesp" / status["journal_file"]
    assert "no_receipts" in verify(path)["reasons"]
    await owner._async_update_data()
    data = path.read_bytes()
    snapshot = verify(path)
    assert not snapshot["ready"] and not snapshot["footer_present"]
    assert snapshot["status"] == "open_or_interrupted"
    assert "missing_footer" in snapshot["reasons"]
    assert path.read_bytes() == data
    assert owner.acquisition.recording
    await owner._async_update_data()
    await owner.acquisition.stop()
    report = verify(path)
    assert report["ready"] and report["plan"] == "single_registers"
    assert report["receipts"] == 2 * 17 + 14
    assert report["complete_polls"] == 2 and report["partial_polls"] == 0


async def test_failure_receipt_is_not_corruption(acquisition_owner, tmp_path):
    _, owner, unit = acquisition_owner
    unit.words[3, 25] = ModbusError("private message")
    status = await owner.acquisition.start(3600, ["legionella_config"])
    await owner._async_update_data()
    await owner.acquisition.stop()
    report = verify(tmp_path / "proxon_hesp" / status["journal_file"])
    assert report["ready"] and report["status"] == "complete_with_errors"
    assert report["readable"] and report["warnings"] == ["recorded_errors"]
    assert not report["integrity_issues"]
    assert report["error_receipts"] == report["missing_responses"] == 1
    assert report["receipts"] == 18 and report["returned_words"] == 17
    assert "private message" not in json.dumps(report)


async def test_failed_first_block_preserves_one_error_not_a_full_poll(hass, tmp_path):
    _, path = await journal(hass, tmp_path, failed=True)
    report = verify(path)
    assert not report["ready"] and report["status"] == "partial"
    assert report["readable"] and report["warnings"] == ["recorded_errors"]
    assert report["footer_present"] and not report["integrity_issues"]
    assert report["error_receipts"] == report["partial_polls"] == 1
    assert report["returned_words"] == report["complete_polls"] == 0
    assert {"incomplete_poll", "interrupted_stop"} <= set(report["reasons"])


@pytest.mark.parametrize("reason", ["entry_unload", "start_cancelled", "PrivateReason"])
async def test_aborted_even_with_complete_poll(acquisition_owner, tmp_path, reason):
    _, owner, _ = acquisition_owner
    status = await owner.acquisition.start(60, [])
    await owner._async_update_data()
    await owner.acquisition.stop(reason)
    report = verify(tmp_path / "proxon_hesp" / status["journal_file"])
    assert report["complete_polls"] == 1
    assert not report["ready"] and "interrupted_stop" in report["reasons"]
    assert reason not in json.dumps(report)


async def test_real_recorder_limit_ends_a_partial_poll(acquisition_owner, tmp_path):
    _, owner, _ = acquisition_owner
    owner.acquisition.recorder.max_entries = 4
    status = await owner.acquisition.start(60, [])
    await owner._async_update_data()
    report = verify(tmp_path / "proxon_hesp" / status["journal_file"])
    assert report["readable"] and not report["ready"]
    assert report["receipts"] == 4 and report["partial_polls"] == 1
    assert {"incomplete_poll", "entry_limit", "acquisition_incomplete"} <= set(
        report["reasons"]
    )


async def test_two_complete_polls_do_not_mask_a_missing_poll(
    acquisition_owner, tmp_path, capsys
):
    _, owner, _ = acquisition_owner
    status = await owner.acquisition.start(60, [])
    await owner._async_update_data()
    await owner._async_update_data()
    await owner.acquisition.stop()
    source = tmp_path / "proxon_hesp" / status["journal_file"]
    assert main([str(source)]) == 0
    assert json.loads(capsys.readouterr().out)["complete_polls"] == 2
    rows = [json.loads(row) for row in source.read_text().splitlines()]
    for row in rows[18:-1]:
        row["poll_id"] += 1
    report = verify(write_rows(tmp_path / "gap.jsonl", rows))
    assert report["readable"] and not report["ready"]
    assert report["poll_gaps"] == 1
    assert report["reasons"] == ["poll_gap"]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda rows: rows.pop(3), "sequence_gap"),
        (lambda rows: rows[-1].update(record_count=2), "footer_counter_mismatch"),
        (lambda rows: rows[2].update(sequence=1), "nonincreasing_sequence"),
        (lambda rows: rows[1].update(function=6), "invalid_integer"),
        (lambda rows: rows[1].update(count=3), "unsupported_reference_request"),
        (lambda rows: rows[1].update(words=[True] * 4), "invalid_integer"),
        (lambda rows: rows[0].update(format_version=2), "unsupported_summary_format"),
        (lambda rows: rows[1].update(capture_id="PrivateId"), "capture_id_mismatch"),
        (lambda rows: rows.append(rows[1]), "data_after_footer"),
        (lambda rows: rows[-1].update(ignored_while_inactive=1), "ignored_receipts"),
    ],
)
async def test_invalid_or_partial_input_is_not_repaired(hass, tmp_path, change, code):
    _, source = await journal(hass, tmp_path)
    rows = [json.loads(row) for row in source.read_text().splitlines()]
    change(rows)
    path = write_rows(tmp_path / "PrivateLocation.jsonl", rows)
    original = path.read_bytes()
    report = verify(path)
    assert not report["ready"] and code in report["reasons"]
    assert "Private" not in json.dumps(report)
    assert path.read_bytes() == original


async def test_uncommitted_last_line_is_never_an_end(hass, tmp_path, capsys):
    _, path = await journal(hass, tmp_path)
    copy = tmp_path / "PrivateLocation.jsonl"
    copy.write_bytes(path.read_bytes().rstrip(b"\n"))
    assert main([str(copy)]) == 1
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert not report["ready"] and not report["footer_present"]
    assert {"incomplete_last_line", "missing_footer"} <= set(report["reasons"])
    assert "Private" not in output.out + output.err


@pytest.mark.parametrize("data", [None, b'{"a":1,"a":"PrivateValue"}\n', b"\xff\n"])
def test_offline_module_cli_sanitizes_invalid_files(tmp_path, data):
    path = tmp_path / "PrivateFilename.jsonl"
    if data is not None:
        path.write_bytes(data)
    result = subprocess.run(
        [sys.executable, "-B", "-S", "-m", "tools.verify_t300_archive", str(path)],
        check=False,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 2
    assert not result.stderr and "Private" not in result.stdout
    report = json.loads(result.stdout)
    assert not report["ready"] and not report["readable"]
    assert report["status"] == ("unreadable" if data is None else "invalid")
