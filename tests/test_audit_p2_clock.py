"""Synthetic P2 calendars and HA captures only."""

import json
import sys
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.proxon_hesp.hesp.calendar import calendar_payload
from custom_components.proxon_hesp.hesp.checksum import checksum
from tools.audit_p2_clock import audit, main

SATURDAY = datetime(2011, 1, 1, 23, 59, tzinfo=UTC)


def _frame(payload, header="2240002e03000008"):
    body = bytes.fromhex(header) + payload
    return body + checksum(body).to_bytes(2, "little")


def _calendar(minutes=0):
    return _frame(calendar_payload(SATURDAY + timedelta(minutes=minutes)))


def _export(path, rows, source="passive"):
    chunks = []
    for seconds, frame in rows:
        timestamp = (
            {"received_utc": (SATURDAY + timedelta(seconds=seconds)).isoformat()}
            if source == "passive"
            else {"elapsed_ms": round(seconds * 1000)}
        )
        chunks.append({**timestamp, "hex": frame.hex()})
    capture = {"chunks": chunks}
    if source == "passive":
        data = {"event_capture": {"passive_capture": capture}}
    else:
        data = {source: capture}
    path.write_text(json.dumps({"data": data}))
    return path


def test_calendar_frame_completion_time_midnight_and_inclusive_percentiles(tmp_path):
    frame = _calendar()
    rows = [
        (0, frame[:8]),
        (0.25, frame[8:]),
        (1.25, frame),
        (3.25, _calendar(1)),
        (6.25, _calendar(1)),
    ]
    report = audit([_export(tmp_path / "clock.json", rows)])
    assert report["valid_calendar_interval_seconds"] == {
        "count": 3,
        "p50": 2,
        "p95": 2.9,
        "max": 3,
        "at_least_300s": 0,
    }
    assert report["valid_calendars"] == 4
    assert report["consistent_pairs"] == 3
    assert report["captures_with_consistent_pair"] == 1
    assert report["weekday_errors"] == report["inconsistent_pairs"] == 0


def test_count_only_validated_responses_break_pair_on_invalid_calendar(tmp_path):
    payload = int.from_bytes(calendar_payload(SATURDAY), "little")
    sunday_instead = _frame((payload & ~(7 << 11)).to_bytes(4, "little"))
    impossible_day = _frame((payload & ~(31 << 25)).to_bytes(4, "little"))
    corrupt = bytearray(_calendar())
    corrupt[-1] ^= 1
    wrong_source = _frame(calendar_payload(SATURDAY), "1180002e03000008")
    rows = [
        (0, bytes(corrupt) + wrong_source + _calendar()),
        (2, sunday_instead),
        (5, _calendar() + _calendar()),
        (10, _calendar(10)),
        (12, impossible_day + _frame(b"\xff" * 4)),
        (15, _calendar(10)),
    ]
    report = audit([_export(tmp_path / "invalid.json", rows)])
    assert report["valid_calendars"] == 5
    assert report["weekday_errors"] == 1
    assert report["other_invalid_calendars"] == 2
    assert report["consistent_pairs"] == report["captures_with_consistent_pair"] == 0
    assert report["inconsistent_pairs"] == report["same_timestamp_pairs"] == 1
    assert report["valid_calendar_interval_seconds"]["count"] == 4


@pytest.mark.parametrize(
    ("source", "field"), [("event", "event_capture"), ("capture", "capture")]
)
def test_gap_in_clock_is_separate_from_gap_in_all_traffic(tmp_path, source, field):
    frame = _calendar(10)
    rows = [
        (0, _calendar()),
        (180, b"\x00"),
        (300, _calendar(5) + frame[:10]),
        (600, frame[10:] + frame),
    ]
    report = audit([_export(tmp_path / "long.json", rows, field)], source=source)
    assert report["captures_at_least_300s"] == 1
    assert report["receive_interval_seconds"]["at_least_300s"] == 1
    assert report["valid_calendar_interval_seconds"]["at_least_300s"] == 2
    assert report["valid_calendars"] == 3
    assert report["consistent_pairs"] == report["inconsistent_pairs"] == 0


def test_no_stitching_captures_or_extrapolating_missing_endpoints(tmp_path):
    frame = _calendar()
    paths = [
        _export(tmp_path / "first", [(0, frame + frame[:8])]),
        _export(tmp_path / "next", [(301, frame[8:])]),
        _export(tmp_path / "last", [(600, frame), (601, frame)]),
        _export(tmp_path / "empty", []),
    ]
    report = audit(paths)
    assert report["captures"] == 3
    assert report["captures_without_valid_calendar"] == report["empty"] == 1
    assert report["captures_at_least_300s"] == 0
    assert report["valid_calendars"] == 3
    assert report["valid_calendar_interval_seconds"] == {
        "count": 1,
        "p50": 1,
        "p95": 1,
        "max": 1,
        "at_least_300s": 0,
    }


def test_cli_outputs_aggregates_and_redacts_parse_errors(tmp_path, monkeypatch, capsys):
    path = _export(tmp_path / "private-name.json", [(2, _calendar())])
    monkeypatch.setattr(sys, "argv", ["audit_p2_clock", str(path)])
    main()
    output = capsys.readouterr().out
    assert json.loads(output)["valid_calendar_interval_seconds"]["p50"] is None
    assert path.name not in output and "2011" not in output
    assert _calendar().hex() not in output
    _export(path, [(2, _calendar()), (1, _calendar())])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out and path.name not in captured.err
