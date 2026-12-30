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


def test_35_minute_readback_does_not_count_as_30_or_as_unmapped(tmp_path):
    rows = [(0, OFF), (500, reply(0x0195, 35)), (1000, ON), (2000, OFF)]
    report = audit([_export(tmp_path / "verified", rows)])
    assert report["bde_35min"] == 1
    assert report["bde_30min"] == report["bde_unmapped"] == 0
    assert report["preset_observations"]["starts"][0]["before"] == "observed_35"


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


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
def test_off_and_preset_in_one_delivery_cannot_qualify_the_following_start(
    tmp_path, source
):
    rows = [(0, OFF + PRESET), (5000, ON), (10000, OFF + PRESET), (15000, ON)]
    report = audit([_export(tmp_path / "panel", rows, source)], source)
    assert report["starts_with_30min_candidate"] == 0
    assert report["preset_observations"]["next_starts"] == [
        {
            "before": "ambiguous",
            "last_during": "missing",
            "next_before": "ambiguous",
            "count": 1,
            "distinct_utc": int(source == "passive"),
        }
    ]


@pytest.mark.parametrize(("age", "valid"), [(29999, True), (30000, False)])
def test_preset_candidate_expires_at_same_time_as_display(tmp_path, age, valid):
    rows = [(0, OFF), (1000, PRESET)]
    rows.extend((ms, OFF) for ms in range(5000, 30001, 5000))
    rows.extend([(1000 + age, ON), (35000, OFF)])
    report = audit([_export(tmp_path / "boundary", rows)])
    assert report["complete_runs"] == 1
    assert report["runs"][0]["preset_30min_candidate"] is valid


@pytest.mark.parametrize(
    ("gap", "valid"), [(6499.999, True), (6500, True), (6500.001, False)]
)
@pytest.mark.parametrize("with_filler", [True, False], ids=["flag-gap", "receive-gap"])
def test_utc_rotation_boundary_is_independent_of_window_start(
    tmp_path, gap, valid, with_filler
):
    # Establish the OFF phase before the receipt under test.
    rows = [(-100, OFF), (0, OFF + PRESET)]
    if with_filler:
        rows.append((4000, FILLER))
    rows.extend([(gap, ON), (11000, OFF)])
    paths = [
        _export(tmp_path / "short", rows),
        _export(tmp_path / "long", [(-500.999, FILLER), *rows]),
    ]
    report = audit(paths)
    assert report["starts"] == report["complete_runs"] == (2 if valid else 0)
    assert report["distinct_utc"]["complete_runs_with_30min_candidate"] == int(valid)
    assert report["flag_timing_breaks"] == 2 * (not valid and with_filler)
    assert report["receive_gaps"] == 2 * (not valid and not with_filler)


@pytest.mark.parametrize("source", ["event", "capture"])
@pytest.mark.parametrize(("gap", "valid"), [(6500, True), (6501, False)])
def test_elapsed_only_boundary_uses_original_milliseconds(tmp_path, source, gap, valid):
    rows = [(0, OFF), (1000, PRESET), (gap, ON), (11000, OFF)]
    report = audit([_export(tmp_path / "elapsed", rows, source)], source)
    assert (
        report["starts_with_30min_candidate"] == report["complete_runs"] == int(valid)
    )
    assert report["flag_timing_breaks"] == int(not valid)
    assert set(report["distinct_utc"].values()) == {0}


@pytest.mark.parametrize(("age", "valid"), [(29999.999, True), (30000, False)])
def test_preset_age_and_run_bounds_keep_exact_utc(tmp_path, age, valid):
    rows = [(0, OFF), (1000.001, PRESET)]
    rows.extend((ms, OFF) for ms in range(5000, 30001, 5000))
    rows.extend([(1000.001 + age, ON), (33000.002, ON), (35000.003, OFF)])
    report = audit([_export(tmp_path / "precise", rows)])
    assert report["runs"] == [
        {
            "preset_30min_candidate": valid,
            "min_seconds": 2.000002 if valid else 2.000001,
            "max_seconds": 5.000003,
            "count": 1,
        }
    ]


def test_split_reply_and_flag_in_same_millisecond_use_completing_chunk(tmp_path):
    rows = [(0, OFF), (990, PRESET[:8]), (1000, PRESET[8:] + ON[:8])]
    rows.extend([(1000.001, ON[8:]), (6000, OFF)])
    path = _export(tmp_path / "precise", rows)
    report = audit([path, path])
    assert report["starts_with_30min_candidate"] == 2
    assert set(report["distinct_utc"].values()) == {1}
    assert report["preset_observations"]["starts"] == [
        {"before": "observed_30", "count": 2, "distinct_utc": 1}
    ]


def _snapshot(path, rows):
    path = _export(path, [(utc, raw) for utc, _, raw in rows])
    data = json.loads(path.read_text())
    chunks = data["data"]["event_capture"]["passive_capture"]["chunks"]
    for chunk, (_, elapsed, _) in zip(chunks, rows, strict=True):
        chunk["elapsed_ms"] = elapsed
    path.write_text(json.dumps(data))
    return path


@pytest.mark.parametrize(
    ("utc_gap", "elapsed_gap", "valid"),
    [(6500, 6500, True), (6500.001, 6500, False), (6500, 6501, False)],
)
@pytest.mark.parametrize("with_filler", [True, False])
def test_passive_snapshot_checks_both_clocks(
    tmp_path, utc_gap, elapsed_gap, valid, with_filler
):
    rows = [(0, 0, OFF + PRESET)]
    if with_filler:
        rows.append((3000, 3000, FILLER))
    rows.extend([(utc_gap, elapsed_gap, ON), (11000, 11000, OFF)])
    report = audit([_snapshot(tmp_path / "snapshot", rows)])
    assert report["complete_runs"] == int(valid)
    assert report["flag_timing_breaks"] == int(not valid and with_filler)
    assert report["receive_gaps"] == int(not valid and not with_filler)


@pytest.mark.parametrize(
    ("utc_age", "elapsed_age", "valid"),
    [(29999.999, 29999, True), (30000, 29999, False), (29999.999, 30000, False)],
)
def test_snapshot_preset_must_be_fresh_on_both_clocks(
    tmp_path, utc_age, elapsed_age, valid
):
    rows = [(0, 0, OFF), (1000, 1000, PRESET)]
    rows.extend((ms, ms, OFF) for ms in range(5000, 30001, 5000))
    rows.extend([(1000 + utc_age, 1000 + elapsed_age, ON), (35000, 35000, OFF)])
    report = audit([_snapshot(tmp_path / "snapshot", rows)])
    assert report["complete_runs"] == 1
    assert report["runs"][0]["preset_30min_candidate"] is valid


def test_forward_elapsed_time_cannot_hide_a_utc_reversal(tmp_path):
    rows = [(0, 0, OFF), (1000, 1000, PRESET), (999.999, 1001, ON)]
    with pytest.raises(ValueError, match="Unordered UTC"):
        audit([_snapshot(tmp_path / "backward", rows)])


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
    assert report["preset_observations"]["duration_comparisons"] == [
        {
            "basis": "observed_preset",
            "minutes": 30,
            "result": "compatible",
            "during": "none",
            "count": 2,
            "distinct_utc": 1,
        }
    ]
    assert report["runs"] == [
        {
            "preset_30min_candidate": True,
            "min_seconds": 1795,
            "max_seconds": 1805,
            "count": 2,
        }
    ]


@pytest.mark.parametrize(
    ("delta_us", "delta_ms", "relation"),
    [
        (-1, -1, "shorter"),
        (-1, 0, "clock_disagreement"),
        (0, -1, "clock_disagreement"),
        (0, 0, "compatible"),
        (10_000_000, 10_000, "compatible"),
        (10_000_001, 10_000, "clock_disagreement"),
        (10_000_001, 10_001, "longer"),
    ],
)
def test_preset_comparison_uses_both_clocks_at_each_boundary(
    tmp_path, delta_us, delta_ms, relation
):
    rows = [(0, 0, OFF), (1000, 1000, PRESET)]
    # Spread the change over the run so all flag intervals remain valid.
    for k in range(1, 360):
        ms = k * 5000
        rows.append(
            (
                ms + (delta_us * (k - 1) // 358) / 1000,
                ms + delta_ms * (k - 1) // 358,
                ON,
            )
        )
    # At the lower bound first OFF minus previous OFF is exactly 1800 s.
    # At the upper bound last ON minus first ON is exactly 1800 s.
    rows.append((1_800_000 + delta_us / 1000, 1_800_000 + delta_ms, OFF))
    report = audit([_snapshot(tmp_path / "clock", rows)])
    (item,) = report["preset_observations"]["duration_comparisons"]
    assert item["basis"] == "observed_preset" and item["result"] == relation


@pytest.mark.parametrize("source", ["event", "capture", "passive"])
@pytest.mark.parametrize(
    ("samples", "basis", "result", "during"),
    [
        ([(500, PRESET)], "observed_preset", "shorter", "none"),
        ([(500, PRESET + FILLER)], "unknown", "unknown", "none"),
        ([(300, PRESET[:6]), (500, PRESET[6:])], "unknown", "unknown", "none"),
        ([(500, reply(0x0195, 120))], "unknown", "unknown", "none"),
        ([(1100, PRESET)], "unknown", "unknown", "no_reference"),
        (
            [(500, PRESET), (1100, reply(0x195, 120)), (1300, PRESET)],
            "observed_preset",
            "shorter",
            "uncertain",
        ),
        (
            [(500, PRESET), (1100, PRESET[:4]), (1200, PRESET[4:]), (1300, PRESET)],
            "observed_preset",
            "shorter",
            "uncertain",
        ),
        (
            [(500, PRESET), (1100, ON[:4]), (1200, ON[4:])],
            "observed_preset",
            "unknown",
            "none",
        ),
        (
            [
                (500, PRESET),
                (1100, PRESET),
                (1200, reply(0x19A, 0)),
                (1300, reply(0x195, 120)),
            ],
            "observed_preset",
            "shorter",
            "matching",
        ),
    ],
)
def test_duration_comparison_separates_observations_from_confirmed_start(
    tmp_path, source, samples, basis, result, during
):
    rows = sorted([(0, OFF), (1000, ON), (2000, OFF), *samples])
    report = audit([_export(tmp_path / "private", rows, source)], source)
    assert report["preset_observations"]["duration_comparisons"] == [
        {
            "basis": basis,
            "minutes": 30 if basis == "observed_preset" else None,
            "result": result,
            "during": during,
            "count": 1,
            "distinct_utc": int(source == "passive"),
        },
    ]


@pytest.mark.parametrize("split_frame", [OFF, reply(0x019A, 0)])
@pytest.mark.parametrize("fresh_off", [False, True])
def test_preset_requires_a_complete_off_after_a_split_signal(
    tmp_path, split_frame, fresh_off
):
    rows = [(0, OFF), (10, split_frame[:8]), (20, split_frame[8:])]
    if fresh_off:
        rows.append((100, OFF))
    rows.extend([(1000, PRESET), (4900, OFF), (9800, ON), (14700, OFF)])
    report = audit([_export(tmp_path / "split", rows)])
    (item,) = report["preset_observations"]["duration_comparisons"]
    assert item["basis"] == ("observed_preset" if fresh_off else "unknown")
    assert item["result"] == ("shorter" if fresh_off else "unknown")


def test_missing_inner_utc_cannot_bridge_two_long_flag_intervals(tmp_path):
    rows = [
        (0, 0, OFF),
        (1000, 1000, PRESET),
        (5000, 5000, ON),
        (10000, 10000, ON),
        (21000, 15000, ON),
        (26000, 20000, OFF),
        (31000, 25000, ON),
        (36000, 30000, OFF),
    ]
    path = _snapshot(tmp_path / "clock", rows)
    data = json.loads(path.read_text())
    del data["data"]["event_capture"]["passive_capture"]["chunks"][3]["received_utc"]
    path.write_text(json.dumps(data))
    report = audit([path])
    assert report["complete_runs"] == 1
    assert report["duration_by_utc"]["results"] == {"unknown": 1}


def test_same_run_with_and_without_preset_counts_only_once(tmp_path):
    observed = [(0, OFF), (100, PRESET), (5000, OFF), (10000, ON), (15000, OFF)]
    full = _export(tmp_path / "long", observed)
    short = _export(tmp_path / "short", observed[2:])
    later = _export(tmp_path / "later", [(ms + 60000, raw) for ms, raw in observed])
    for paths in ([short, full, full, later], [later, short, short, full]):
        report = audit(paths)
        assert report["complete_runs"] == 4
        assert report["duration_by_utc"] == {
            "unique_runs": 2,
            "results": {"mixed_context": 1, "shorter": 1},
            "windows_without_utc": 0,
        }


def test_without_utc_never_invents_distinct_laps(tmp_path):
    rows = [(0, OFF), (100, PRESET), (1000, ON), (2000, OFF)]
    path = _export(tmp_path / "elapsed", rows, "capture")
    assert audit([path, path], "capture")["duration_by_utc"] == {
        "unique_runs": 0,
        "results": {},
        "windows_without_utc": 2,
    }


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


@pytest.mark.parametrize("clock", ["utc", "elapsed", "both"])
@pytest.mark.parametrize("relation", ["different_codes", "direct_edge"])
def test_same_receipt_does_not_assign_a_preset_to_either_run(tmp_path, clock, relation):
    rows = [(0, 0, OFF)]
    for start, state in ((0, True), (5000, False), (10000, True)):
        first, second = (
            (reply(0x195, 120), PRESET)
            if relation == "different_codes"
            else (PRESET, reply(0x19A, int(state)))
        )
        when = start + 1000
        rows.extend(
            [
                (when, when, first),
                (when + (clock == "elapsed"), when + (clock == "utc"), second),
                (start + 5000, start + 5000, ON if state else OFF),
            ]
        )
    report = audit([_snapshot(tmp_path / "overlap", rows)])
    assert report["starts_with_30min_candidate"] == 0
    (pair,) = report["preset_observations"]["next_starts"]
    for key in ("before", "last_during", "next_before"):
        assert pair[key] == "ambiguous"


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


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
@pytest.mark.parametrize(
    ("before", "between", "label"),
    [
        (b"", PRESET, "missing"),
        (PRESET, reply(0x0195, 120), "observed_30"),
        (reply(0x0195, 120), PRESET, "unconfirmed_120"),
        (PRESET, frame("124000", 0x0195, b"\x1e\x00"), "observed_30"),
    ],
)
def test_leading_direct_on_closes_the_preset_window(
    tmp_path, source, before, between, label
):
    direct = reply(0x019A, 1)
    rows = [
        (0, OFF),
        (100, before or FILLER),
        (1000, direct[:8]),
        (2000, direct[8:] + between),
        (3000, direct),
        (5000, ON),
        (6000, reply(0x0195, 31)),
        (7000, reply(0x019A, 0)),
        (10000, OFF),
        (15000, ON),
    ]
    path = _export(tmp_path / "panel", rows, source)
    report = audit([path, path], source)
    assert report["starts"] == 4 and report["complete_runs"] == 2
    assert report["starts_with_30min_candidate"] == 2 * (label == "observed_30")
    totals = {"count": 2, "distinct_utc": int(source == "passive")}
    obs = report["preset_observations"]
    assert sum(r["count"] for r in obs["replies"] if r["phase"] == "unassigned") == 2
    run = {"before": label, "last_during": "unconfirmed_31", **totals}
    assert obs["complete_runs"] == [run]
    assert obs["next_starts"] == [{**run, "next_before": "missing"}]


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
@pytest.mark.parametrize("bundled", [False, True])
def test_leading_direct_off_preserves_last_running_preset(tmp_path, source, bundled):
    rows = [
        (0, OFF),
        (1000, PRESET),
        (5000, ON),
        (6000, reply(0x0195, 31)),
    ]
    stop = reply(0x019A, 0)
    if bundled:
        rows.append((7000, stop + PRESET))
    else:
        rows.extend([(7000, stop), (8000, PRESET)])
    rows.extend([(10000, OFF), (15000, ON)])
    path = _export(tmp_path / "panel", rows, source)
    obs = audit([path], source)["preset_observations"]
    totals = {"count": 1, "distinct_utc": int(source == "passive")}
    assert {"phase": "unassigned", "code": "observed_30", **totals} in obs["replies"]
    run = {"before": "observed_30", "last_during": "unconfirmed_31", **totals}
    assert obs["complete_runs"] == [run]
    assert obs["next_starts"] == [{**run, "next_before": "missing"}]


@pytest.mark.parametrize(
    "ambiguous",
    [
        reply(0x019A, 2),
        frame("124000", 0x019A, b"\x01\0"),
        reply(0x019A, 1) + reply(0x019A, 0),
        reply(0x019A, 1) + OFF,
    ],
    ids=("unmapped", "wrong-length", "direct-reversal", "cyclic-reversal"),
)
def test_direct_uncertainty_breaks_link_to_previous_run(tmp_path, ambiguous):
    rows = [
        (0, OFF),
        (1000, ON),
        (2000, OFF),
        (2100, PRESET),
        (2200, ambiguous),
        (3000, OFF),
        (4000, ON),
        (5000, OFF),
    ]
    report = audit([_export(tmp_path / "panel", rows)])
    assert report["starts"] == report["complete_runs"] == 2
    assert report["starts_with_30min_candidate"] == 0
    assert report["preset_observations"]["next_starts"] == []


@pytest.mark.parametrize(
    "direct",
    [reply(0x019A, 0) + reply(0x019A, 1), reply(0x019A, 2), reply(0x019A, 0) + ON],
)
def test_direct_uncertainty_never_joins_two_runs(tmp_path, direct):
    rows = [(0, OFF), (1000, ON), (2000, direct), (3000, ON), (4000, OFF)]
    report = audit([_export(tmp_path / "panel", rows)])
    assert report["starts"] == 1
    assert report["complete_runs"] == 0
    assert report["preset_observations"]["complete_runs"] == []


def test_only_single_byte_bde_response_can_close_the_preset_window(tmp_path):
    echo = frame("104000", 0x019A, b"\x01")
    other = frame("224000", 0x019A, b"\x01")
    rows = [
        (0, OFF),
        (1000, echo + other + reply(0x019A, 0)),
        (2000, PRESET),
        (3000, ON),
        (4000, reply(0x019A, 1)),
        (5000, OFF),
        (6000, reply(0x019A, 1)),
        (7000, reply(0x019A, 0)),
    ]
    report = audit([_export(tmp_path / "panel", rows)])
    assert report["starts_with_30min_candidate"] == 1
    assert report["complete_runs"] == report["starts"] == report["stops"] == 1
