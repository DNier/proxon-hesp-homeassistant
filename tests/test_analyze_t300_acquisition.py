"""Exercise the offline CLI against journals written by the actual HA owner."""

import asyncio
import hashlib
import json
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import t300_evidence as evidence_module
from custom_components.proxon_hesp.t300 import READ_PLAN
from custom_components.proxon_hesp.t300_acquisition import T300Acquisition
from tools import analyze_t300_acquisition as cli


async def _journal(hass, tmp_path, *, stop=True):
    hass.config.config_dir = str(tmp_path)
    acquisition = T300Acquisition(hass)
    summary = await acquisition.start(60, [])
    for function, address, _key, interpretation in READ_PLAN:
        value = {
            "software": 38,
            "temperature": 1440,
            "target": 480,
            "percent": 0,
            "flag": 0,
        }[interpretation]
        started_utc, started_ns = datetime.now(UTC), time.monotonic_ns()
        acquisition.recorder.record(
            function=function,
            address=address,
            words=[value],
            poll_id=1,
            request_start_utc=started_utc,
            request_end_utc=datetime.now(UTC),
            request_start_monotonic_ns=started_ns,
            request_end_monotonic_ns=time.monotonic_ns(),
        )
    if stop:
        await acquisition.stop()
    else:
        await acquisition.flush()
    return acquisition, tmp_path / "proxon_hesp" / summary["journal_file"]


async def test_real_writer_journal_can_be_analyzed_without_site_packages(
    hass, tmp_path
):
    _acquisition, path = await _journal(hass, tmp_path)
    original = path.read_bytes()
    script = Path(__file__).parents[1] / "tools/analyze_t300_acquisition.py"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-S", str(script), str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["source"]["sha256"] == hashlib.sha256(original).hexdigest()
    assert report["source"]["size_bytes"] == len(original)
    assert report["journal"]["footer_present"] is True
    assert report["journal"]["issues"] == []
    assert report["reference_window"]["observation_minimums_met"] is False
    assert report["reference_window"]["natural_cycles_verified"] is None
    assert report["evidence_boundary"]["wire_frames_available"] is False
    assert path.read_bytes() == original


async def test_running_snapshot_and_torn_tail_remain_explicitly_incomplete(
    hass, tmp_path, capsys
):
    acquisition, path = await _journal(hass, tmp_path, stop=False)
    try:
        original = path.read_bytes()
        assert cli.main([str(path)]) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["journal"]["footer_present"] is False
        assert report["journal"]["coverage_blocked"] is True
        assert report["reference_window"]["observation_minimums_met"] is False
        assert path.read_bytes() == original
        snapshot = tmp_path / "partial-snapshot.jsonl"
        snapshot.write_bytes(original + b'{"kind":"receipt","capture_id":')
        assert cli.main([str(snapshot)]) == 0
        torn = json.loads(capsys.readouterr().out)
        assert torn["journal"]["coverage_blocked"] is True
        assert torn["journal"]["issues"]
    finally:
        await acquisition.stop()


async def test_output_is_private_exclusive_and_never_replaces_input(
    hass, tmp_path, capsys
):
    _acquisition, path = await _journal(hass, tmp_path)
    original = path.read_bytes()
    destination = tmp_path / "analysis.json"
    assert cli.main([str(path), "--output", str(destination)]) == 0
    first = destination.read_bytes()
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert json.loads(first)["source"]["sha256"] == hashlib.sha256(original).hexdigest()
    assert cli.main([str(path), "--output", str(destination)]) == 2
    assert destination.read_bytes() == first
    assert cli.main([str(path), "--output", str(path)]) == 2
    assert path.read_bytes() == original
    assert "FileExistsError" in capsys.readouterr().err


@pytest.mark.parametrize("blocked", [True, False])
@pytest.mark.parametrize("same_reference", [True, False])
def test_time_and_cycles_cannot_establish_natural_operation_or_device_mapping(
    monkeypatch, blocked, same_reference
):
    journal = SimpleNamespace(
        header={
            "capture_id": "a" * 32,
            "profile": "t300_v38_modbus",
            "unit_id": 20,
            "started_utc": "2026-01-01T00:00:00+00:00",
            "duration_seconds": 86400,
        },
        footer={
            "stopped_utc": "2026-01-02T00:00:00+00:00",
            "status": "duration_limit",
            "stop_reason": "duration_limit",
        },
        receipts=[],
        coverage_blocked=blocked,
        issues=[{"code": "missing_data"}] if blocked else [],
        source_sha256="b" * 64,
        source_size_bytes=100,
    )
    monkeypatch.setattr(cli, "load_journal", lambda _path: journal)
    monkeypatch.setattr(
        cli,
        "analyze_receipts",
        lambda *_args, **_kwargs: {
            "observed_core_span_seconds": 86401,
            "complete_cycle_count": 2,
            "reference_span_24h_and_two_cycles": same_reference,
        },
    )
    report = cli.build_report(Path("synthetic.jsonl"))
    window = report["reference_window"]
    assert window["observed_span_met"] is True
    assert window["reported_cycles_met"] is True
    assert window["observation_minimums_met"] is (same_reference and not blocked)
    assert window["natural_cycles_verified"] is None
    assert window["device_display_mapping_verified"] is None
    assert "complete" not in window["acceptance"]


def test_bad_input_reports_type_without_echoing_private_content(tmp_path, capsys):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"private":"not-for-terminal", "private":true}\n')
    assert cli.main([str(path)]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert json.loads(output.err)["error"] == "t300_analysis_failed"
    assert "not-for-terminal" not in output.err


async def test_synthetic_25h_actual_writer_reaches_observation_minimums_only(
    hass, tmp_path, monkeypatch
):
    """Virtual time and invented words; this is never physical T300 evidence."""
    origin_ns = 1_000_000_000
    origin_utc = datetime(2026, 1, 1, tzinfo=UTC)
    clock = SimpleNamespace(ns=origin_ns)
    monkeypatch.setattr(
        evidence_module, "time", SimpleNamespace(monotonic_ns=lambda: clock.ns)
    )
    monkeypatch.setattr(
        evidence_module,
        "_utc_now",
        lambda: origin_utc + timedelta(microseconds=(clock.ns - origin_ns) // 1000),
    )
    hass.config.config_dir = str(tmp_path)
    acquisition = T300Acquisition(hass)
    summary = await acquisition.start(90000, [])
    path = tmp_path / "proxon_hesp" / summary["journal_file"]
    try:
        for poll_id, seconds in enumerate(range(30, 90000, 30), 1):
            on = 3600 <= seconds < 5400 or 43200 <= seconds < 45000
            for index, (function, address, key, interpretation) in enumerate(READ_PLAN):
                started_ns = origin_ns + seconds * 1_000_000_000 + index * 1_000_000
                clock.ns = started_ns + 1_000_000
                value = {
                    "software": 38,
                    "temperature": 1440,
                    "target": 480,
                    "percent": 0,
                    "flag": int(on) if key in {"compressor_relay", "fan_relay"} else 0,
                }[interpretation]
                acquisition.recorder.record(
                    function=function,
                    address=address,
                    words=[value],
                    poll_id=poll_id,
                    request_start_utc=(
                        origin_utc
                        + timedelta(microseconds=(started_ns - origin_ns) // 1000)
                    ),
                    request_end_utc=(
                        origin_utc
                        + timedelta(microseconds=(clock.ns - origin_ns) // 1000)
                    ),
                    request_start_monotonic_ns=started_ns,
                    request_end_monotonic_ns=clock.ns,
                )
        clock.ns = origin_ns + 90000 * 1_000_000_000
        await acquisition.stop()
        with path.open("rb") as handle:
            original_digest = hashlib.file_digest(handle, "sha256").hexdigest()
        report = await asyncio.to_thread(cli.build_report, path)
        assert report["source"]["sha256"] == original_digest
        assert report["journal"]["issues"] == []
        observations = report["observations"]
        assert observations["observed_core_span_seconds"] > 86400
        assert observations["complete_cycle_count"] == 2
        assert observations["valid_core_poll_ratio"] == 1
        assert report["reference_window"]["observation_minimums_met"] is True
        assert report["reference_window"]["natural_cycles_verified"] is None
        assert report["reference_window"]["acceptance"] == (
            "requires_provenance_and_quality_review"
        )
    finally:
        await acquisition.stop()


@pytest.mark.parametrize("gap", ["nan", "inf", "-1", "0", "301"])
def test_unbounded_cycle_gap_is_not_accepted(gap):
    with pytest.raises(SystemExit) as error:
        cli.main(["unused.jsonl", "--max-gap-seconds", gap])
    assert error.value.code == 2
