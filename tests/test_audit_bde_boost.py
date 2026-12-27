"""Synthetic HA reception only. No gateway, files beyond tmp_path or writer."""

import json
import sys
from datetime import UTC, datetime, timedelta

import pytest

from tests.test_bde_transaction import FILLER, frame, reply
from tools.audit_bde_boost import audit, main


def _flag(value):
    return frame("118000", 0x01F8, value.to_bytes(4, "little"))


OFF, ON = _flag(0x800), _flag(0x840)
PRESET = reply(0x0195, 30)


def _export(path, rows, source="passive"):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    chunks = []
    for ms, raw in rows:
        stamp = (
            {"received_utc": (start + timedelta(milliseconds=ms)).isoformat()}
            if source == "passive"
            else {"elapsed_ms": ms}
        )
        chunks.append({**stamp, "hex": raw.hex()})
    record = {"chunks": chunks}
    if source == "passive":
        data = {"event_capture": {"passive_capture": record}}
    else:
        data = {"event_capture" if source == "event" else "capture": record}
    path.write_text(json.dumps({"data": data}))
    return path


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
def test_split_and_bundled_reports_bracket_two_runs_separately(tmp_path, source):
    rows = [
        (0, OFF + PRESET[:9]),
        (230, PRESET[9:]),
        (1000, ON[:9]),
        (1500, ON[9:]),
        (2500, ON + FILLER),
        (3500, OFF),
        (4500, ON),
        (5500, OFF),
    ]
    report = audit([_export(tmp_path / "capture", rows, source)], source)
    assert report["starts"] == report["stops"] == report["complete_runs"] == 2
    assert report["on_reports"] == report["off_reports"] == 3
    assert report["starts_with_30min_candidate"] == report["bde_30min"] == 1
    has_utc = int(source == "passive")
    assert report["distinct_utc"] == {
        "bde_30min": has_utc,
        "starts": 2 * has_utc,
        "starts_with_30min_candidate": has_utc,
        "complete_runs_with_30min_candidate": has_utc,
    }
    assert report["runs"] == [
        {
            "preset_30min_candidate": False,
            "min_seconds": 0,
            "max_seconds": 2,
            "count": 1,
        },
        {
            "preset_30min_candidate": True,
            "min_seconds": 1,
            "max_seconds": 3.5,
            "count": 1,
        },
    ]


def test_separate_0195_routes_types_lengths_and_no_derived_minutes(tmp_path):
    other = frame("224000", 0x0195, b"\x1e\x00\x00\x00")
    query = frame("104000", 0x0195, b"\x01\x00")
    wrong = frame("124000", 0x0195, b"\x1e\x00")
    manual_four = frame("118000", 0x00E1, b"\x04\x00")
    other_flags = frame("224000", 0x01F8, b"\x40\x00\x00\x00")
    rows = [
        (0, OFF + manual_four + other_flags),
        (1000, other + query + wrong + reply(0x0195, 120)),
        (2000, ON + PRESET),
        (3000, OFF),
        (4000, ON),
    ]
    report = audit([_export(tmp_path / "private", rows)])
    assert report["0195_by_route_dp_bytes"] == {
        "104000/0x0195/2": 1,
        "124000/0x0195/1": 2,
        "124000/0x0195/2": 1,
        "224000/0x0195/4": 1,
    }
    assert report["bde_30min"] == 1 and report["bde_unmapped"] == 2
    assert report["starts"] == 2 and report["stops"] == 1
    assert report["starts_with_30min_candidate"] == 0


@pytest.mark.parametrize(
    "break_kind", ["bad_crc", "bad_framing", "time", "missing_flag", "same_time"]
)
def test_do_not_bridge_faults_even_if_first_and_last_are_off(tmp_path, break_kind):
    rows = [(0, OFF), (500, PRESET), (1000, ON)]
    if break_kind == "bad_crc":
        rows.append((1500, PRESET[:-1] + bytes([PRESET[-1] ^ 1])))
    elif break_kind == "bad_framing":
        rows.append((1500, b"\xff"))
    elif break_kind == "time":
        rows.append((7501, ON))
    elif break_kind == "missing_flag":
        rows.extend((ms, FILLER) for ms in range(2000, 8000, 1000))
    else:
        rows.append((1000, ON))
    rows.append((rows[-1][0] + 1000, OFF))
    report = audit([_export(tmp_path / "partial", rows)])
    assert report["starts"] == report["bde_30min"] == 1
    assert report["complete_runs"] == 0 and report["runs"] == []
    assert (
        report["receive_gaps"] + report["flag_timing_breaks"] + report["framing_breaks"]
        == 1
    )


def test_no_stitching_between_windows_or_after_long_silence(tmp_path):
    paths = [
        _export(tmp_path / "one", [(0, OFF), (1000, PRESET), (2000, ON)]),
        _export(tmp_path / "two", [(3000, ON), (4000, OFF), (5000, PRESET[:8])]),
        _export(
            tmp_path / "three",
            [(6000, PRESET[8:]), (6100, PRESET[:8]), (12601, PRESET[8:])],
        ),
        _export(tmp_path / "empty", []),
    ]
    report = audit(paths)
    assert report["captures"] == 3 and report["empty"] == 1
    assert report["starts"] == report["stops"] == report["bde_30min"] == 1
    assert report["complete_runs"] == 0


@pytest.mark.parametrize(("age", "valid"), [(29999, True), (30000, False)])
def test_preset_candidate_expires_at_same_time_as_display(tmp_path, age, valid):
    rows = [(0, OFF), (1000, PRESET)]
    rows.extend((ms, OFF) for ms in range(5000, 30001, 5000))
    rows.extend([(1000 + age, ON), (35000, OFF)])
    report = audit([_export(tmp_path / "boundary", rows)])
    assert report["complete_runs"] == 1
    assert report["runs"][0]["preset_30min_candidate"] is valid


@pytest.mark.parametrize("conflict", [True, False])
def test_stale_or_superseded_preset_does_not_transfer(tmp_path, conflict):
    rows = [(0, OFF), (500, PRESET)]
    if conflict:
        rows.append((1000, reply(0x0195, 31)))
    else:
        rows.extend((i * 1000, OFF) for i in range(1, 31))
    rows.append((rows[-1][0] + 1000, ON))
    report = audit([_export(tmp_path / "stale", rows)])
    assert report["starts"] == 1 and report["starts_with_30min_candidate"] == 0


def test_cli_aggregates_without_paths_timestamps_or_payloads(
    tmp_path, monkeypatch, capsys
):
    path = _export(
        tmp_path / "private-name.json", [(0, OFF), (500, PRESET), (1000, ON)]
    )
    monkeypatch.setattr(sys, "argv", ["audit_bde_boost", str(path)])
    main()
    out = capsys.readouterr().out
    assert json.loads(out)["starts"] == 1
    assert path.name not in out and "2026" not in out and PRESET.hex() not in out
    _export(path, [(1000, OFF), (0, ON)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    result = capsys.readouterr()
    assert not result.out and path.name not in result.err


def test_half_hour_observed_between_5s_flags_aggregates_overlapping_exports(tmp_path):
    rows = [(0, OFF), (1000, PRESET)]
    rows.extend(
        (ms, ON if ms % 5000 == 0 else FILLER) for ms in range(2000, 1805000, 1000)
    )
    rows.append((1805000, OFF))
    path = _export(tmp_path / "long-window", rows)
    report = audit([path, path])
    assert report["complete_runs"] == report["starts_with_30min_candidate"] == 2
    assert report["distinct_utc"]["complete_runs_with_30min_candidate"] == 1
    assert report["runs"] == [
        {
            "preset_30min_candidate": True,
            "min_seconds": 1795,
            "max_seconds": 1805,
            "count": 2,
        }
    ]


def test_silent_intervals_and_exact_utc_deduplication_across_overlapping_windows(
    tmp_path,
):
    rows = [(0, OFF), (1200, PRESET), (5087, ON), (10687, ON), (17187, OFF)]
    paths = [
        _export(tmp_path / "short", rows),
        _export(tmp_path / "long", [(-500, FILLER), *rows]),
        _export(tmp_path / "later", [(ms + 60000, raw) for ms, raw in rows]),
    ]
    report = audit(paths)
    assert report["receive_gaps"] == report["flag_timing_breaks"] == 0
    assert report["complete_runs"] == report["starts_with_30min_candidate"] == 3
    assert report["distinct_utc"] == {
        "bde_30min": 2,
        "starts": 2,
        "starts_with_30min_candidate": 2,
        "complete_runs_with_30min_candidate": 2,
    }
    assert report["runs"] == [
        {
            "preset_30min_candidate": True,
            "min_seconds": 5.6,
            "max_seconds": 17.187,
            "count": 3,
        }
    ]


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
@pytest.mark.parametrize("reread", [False, True])
def test_new_code_requires_fresh_off_reply_before_next_start(tmp_path, source, reread):
    unknown = reply(0x0195, 120)
    rows = [
        (0, OFF),
        (100, PRESET),
        (1000, ON),
        (2000, PRESET),
        (3000, unknown[:6]),
        (3200, unknown[6:]),
        (4000, OFF),
    ]
    if reread:
        rows.append((4500, unknown))
    rows.append((5000, ON))
    path = _export(tmp_path / "private", rows, source)
    report = audit([path, path], source)
    assert report["starts_with_30min_candidate"] == 2  # Only the first in each.
    obs = report["preset_observations"]
    totals = {"count": 2, "distinct_utc": int(source == "passive")}
    assert {"phase": "on", "code": "unconfirmed_120", **totals} in obs["replies"]
    assert {"phase": "on", "code": "observed_30", **totals} in obs["replies"]
    next_before = "unconfirmed_120" if reread else "missing"
    assert {"before": next_before, **totals} in obs["starts"]
    run = {"before": "observed_30", "last_during": "unconfirmed_120", **totals}
    assert obs["complete_runs"] == [run]
    assert obs["next_starts"] == [{**run, "next_before": next_before}]


@pytest.mark.parametrize("raw", [b"", b"\x1e\x00", b"secret"])
def test_wrong_length_invalidates_candidate_without_dumping_bytes(tmp_path, raw):
    invalid = frame("124000", 0x0195, raw)
    rows = [
        (0, OFF),
        (100, PRESET),
        (200, invalid),
        (1000, ON),
        (1100, PRESET),
        (1200, invalid),
        (2000, OFF),
        (3000, ON),
    ]
    report = audit([_export(tmp_path / "private", rows)])
    assert report["starts_with_30min_candidate"] == 0
    obs = report["preset_observations"]
    assert obs["next_starts"] == [
        {
            "before": "invalid_length",
            "last_during": "invalid_length",
            "next_before": "missing",
            "count": 1,
            "distinct_utc": 1,
        }
    ]
    out = json.dumps(report)
    assert invalid.hex() not in out
    if raw:
        assert raw.hex() not in out


@pytest.mark.parametrize("fault", ["gap", "unparsed", "flag", "length", "overlap"])
def test_no_pairing_across_interruption_after_stop(tmp_path, fault):
    rows = [(0, OFF), (100, PRESET), (1000, ON), (1500, PRESET), (2000, OFF)]
    if fault == "gap":
        rows.append((9000, OFF))
    elif fault == "unparsed":
        rows.append((2500, b"\xff" + OFF))
    elif fault == "flag":
        rows.extend([(5000, FILLER), (9000, OFF)])
    elif fault == "length":
        rows.append((2500, frame("118000", 0x01F8, b"\x40") + OFF))
    else:
        rows.append((2000, OFF))
    paths = [_export(tmp_path / "left", rows)]
    at = rows[-1][0]
    rows.extend([(at + 500, PRESET), (at + 1000, ON)])
    paths.append(_export(tmp_path / "right", rows))
    report = audit(paths)
    assert report["invalid_flag_lengths"] == (2 if fault == "length" else 0)
    obs = report["preset_observations"]
    assert obs["complete_runs"][0]["distinct_utc"] == 1
    assert obs["next_starts"] == []


def test_partial_run_stale_reply_and_same_time_as_edge(tmp_path):
    unknown = reply(0x0195, 0)
    rows = [
        (0, unknown),
        (1000, ON),
        (2000, PRESET),
        (3000, OFF),
        (4000, unknown + ON),
        (4500, unknown + OFF),
        (5000, unknown),
        *((ms, OFF) for ms in range(10000, 35000, 5000)),
        (35000, ON),
    ]
    report = audit([_export(tmp_path / "partial", rows)])
    obs = report["preset_observations"]
    assert {
        "code": "unconfirmed_0",
        "phase": "unassigned",
        "count": 1,
        "distinct_utc": 1,
    } in obs["replies"]
    assert obs["next_starts"] == [
        {
            "before": "ambiguous",
            "last_during": "ambiguous",
            "next_before": "missing",
            "count": 1,
            "distinct_utc": 1,
        }
    ]
