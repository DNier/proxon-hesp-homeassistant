"""Synthetic 020A/006C intervals, never a gateway or recorded payload."""

import json
import sys

import pytest

from tests.test_audit_bde_boost import _export
from tests.test_bde_transaction import COMFORT, ECO3, FILLER, frame, reply
from tools.audit_bde_modes import audit, audit_windows, main
from tools.audit_p2_clock import _chunks

WORDS = bytes.fromhex("2525656545252525")
CHANGE = "comfort->eco_winter 2+6 reference_change"


def _rows(before=COMFORT, after=ECO3, words=WORDS, step=5000):
    rows = []
    for i, word in enumerate(words):
        state = before if i < 2 else after
        rpm, target, mode, stage, boost, level, drive = (
            raw for _, raw in state.telemetry()
        )
        status = frame("224000", 0x6C, bytes([word, 0, 0, 0]))
        for dt, raw in (
            (0, mode),
            (200, status),
            (310, stage),
            (405, boost),
            (500, level),
            (810, drive),
            (3600, rpm),
            (4700, target),
        ):
            rows.append((step * i + dt, raw))
    rows.append((step * len(words), mode))
    return rows


def _report(tmp_path, rows):
    return audit([_export(tmp_path / "test", rows)], include_status=True)[
        "distinct_utc"
    ]


@pytest.mark.parametrize(
    ("before", "after", "name"),
    [
        (COMFORT, ECO3, CHANGE),
        (ECO3, COMFORT, "eco_winter->comfort 2+6 reference_change"),
    ],
)
def test_reference_windows_count_each_dated_sequence_once(
    tmp_path, before, after, name
):
    path = _export(tmp_path / "trace", _rows(before, after))
    paths = [path, path]
    original = audit(paths)
    stats = audit(paths, include_status=True)
    for bucket in ("observed", "distinct_utc"):
        assert original[bucket] == {
            k: v for k, v in stats[bucket].items() if not k.startswith("status_")
        }
    assert stats["distinct_windows"] == 1
    for group in (
        "status_order",
        "status_spacing",
        "status_timed",
        "status_context",
        "status_context_timed",
    ):
        assert stats["observed"][group][name] == 2
        assert stats["distinct_utc"][group][name] == 1
        assert stats["distinct_utc"][group][name.replace("2+6", "2+4")] == 1


@pytest.mark.parametrize(
    ("words", "pattern"),
    [(WORDS, "reference_change"), (bytes([37]) * 8, "baseline"), (bytes(8), "other")],
)
def test_controls_can_disprove_specificity(tmp_path, words, pattern):
    stats = _report(tmp_path, _rows(COMFORT, COMFORT, words))
    assert stats["status_context_timed"][f"comfort->comfort 2+6 {pattern}"] == 1
    assert not stats["status_direct_order"]


@pytest.mark.parametrize(
    ("at", "side"),
    [
        (None, "absent"),
        (11000, "before"),
        (25100, "before"),
        (25250, "after"),
        (39000, "after"),
    ],
)
def test_first_matching_direct_after_new_mode_in_stream_order(tmp_path, at, side):
    rows = _rows() + [(1000, reply(0x191, 3))]
    if at is not None:
        rows.extend([(at, reply(0x191, 2)), (39900, reply(0x191, 2))])
    assert _report(tmp_path, sorted(rows))["status_direct_order"] == {
        f"{CHANGE} {side}": 1
    }


@pytest.mark.parametrize(
    "defect",
    ["missing", "duplicate", "route", "width", "crc", "gap", "mode", "framing"],
)
def test_incomplete_windows_are_never_joined(tmp_path, defect):
    rows = _rows()
    ms, raw = rows[25]
    if defect == "duplicate":
        rows.insert(25, (ms, raw))
    elif defect == "gap":
        rows[25:] = [(t + 6501, data) for t, data in rows[25:]]
    elif defect == "mode":
        rows[24] = (ms - 200, COMFORT.telemetry()[2][1])
    else:
        rows[25] = (
            ms,
            {
                "missing": FILLER,
                "route": frame("118000", 0x6C, raw[8:-2]),
                "width": frame("224000", 0x6C, raw[8:-3]),
                "crc": raw[:-1] + bytes([raw[-1] ^ 1]),
                "framing": b"\xff" + raw,
            }[defect],
        )
    assert CHANGE not in _report(tmp_path, rows)["status_order"]
    parts = [
        _export(tmp_path / str(i), part)
        for i, part in enumerate([rows[:25], rows[25:]])
    ]
    assert CHANGE not in audit(parts, include_status=True)["observed"]["status_order"]


@pytest.mark.parametrize(
    "defect",
    [
        "rpm",
        "boost",
        "level",
        "stage",
        "drive",
        "target",
        "duplicate",
        "reordered",
        "direct",
    ],
)
def test_operating_context_is_independent_of_status_order(tmp_path, defect):
    rows = _rows()
    if defect == "direct":
        rows.insert(30, (16000, reply(0x191, 3)))
    elif defect == "duplicate":
        rows.insert(26, rows[26])
    elif defect == "reordered":
        rows[26:28] = [(15310, rows[27][1]), (15405, rows[26][1])]
    else:
        i = 26 + ("stage", "boost", "level", "drive", "rpm", "target").index(defect)
        ms, raw = rows[i]
        rows[i] = (
            ms,
            frame(
                raw[:3].hex(),
                int.from_bytes(raw[3:7], "little"),
                raw[8:-3] + bytes([raw[-3] ^ 128]),
            ),
        )
    stats = _report(tmp_path, rows)
    assert stats["status_timed"][CHANGE] == 1
    assert CHANGE not in stats["status_context"]
    assert not stats["status_direct_order"]


@pytest.mark.parametrize(
    ("index", "spacing", "timed"),
    [(24, False, False), (25, True, False), (26, True, True)],
)
def test_split_frame_preserves_only_order_for_its_group(
    tmp_path, index, spacing, timed
):
    rows = _rows()
    ms, raw = rows[index]
    t, prev = rows[index - 1]
    rows[index - 1 : index + 1] = [(t, prev + raw[:7]), (ms, raw[7:])]
    stats = _report(tmp_path, rows)
    assert stats["status_context"][CHANGE] == 1
    assert (CHANGE in stats["status_spacing"]) is spacing
    assert (CHANGE in stats["status_timed"]) is timed
    assert CHANGE not in stats["status_context_timed"]


def test_submillisecond_read_identity_and_timing(tmp_path):
    rows = _rows()
    rows.insert(26, (15200.001, FILLER))
    assert _report(tmp_path, rows)["status_context_timed"][CHANGE] == 1
    rows[25] = (15000.001, rows[25][1])
    stats = _report(tmp_path, rows)
    assert stats["status_context"][CHANGE] == 1
    assert CHANGE not in stats["status_timed"]


def test_clock_limit_and_unordered_context(tmp_path):
    assert _report(tmp_path, _rows(step=6500))["status_context_timed"][CHANGE] == 1
    stats = _report(tmp_path, _rows(step=6500.001))
    assert stats["status_context"][CHANGE] == 1
    assert CHANGE not in stats["status_spacing"]
    rows = _rows()
    chunks = _chunks(_export(tmp_path / "utc", rows), "passive")
    for i, (ms, _) in enumerate(rows):
        chunks[i]["elapsed_ms"] = ms
        if i % 8 == 2:
            chunks[i]["received_utc"] = chunks[i + 6]["received_utc"]
    stats = audit_windows([chunks], include_status=True)["distinct_utc"]
    assert stats["status_timed"][CHANGE] == 1
    assert CHANGE not in stats["status_context_timed"]


def test_bundled_context_cannot_be_qualified_by_equal_intervals(tmp_path):
    rows = _rows()
    for i in reversed(range(0, 64, 8)):
        rows[i + 2 : i + 9] = [
            (rows[i + 8][0], b"".join(raw for _, raw in rows[i + 2 : i + 9]))
        ]
    stats = _report(tmp_path, rows)
    assert stats["status_timed"][CHANGE] == 1
    assert stats["status_context"][CHANGE] == 1
    assert CHANGE not in stats["status_context_timed"]


def test_status_is_opt_in_and_does_not_disclose_payloads(tmp_path, monkeypatch, capsys):
    path = _export(tmp_path / "private", _rows(), "event")
    monkeypatch.setattr(
        sys, "argv", ["audit", "--include-status", "--source", "event", str(path)]
    )
    main()
    text = capsys.readouterr().out
    stats = json.loads(text)
    assert stats["observed"]["status_context_timed"][CHANGE] == 1
    assert not stats["distinct_utc"]["status_context_timed"]
    assert all(
        value not in text for value in (str(path), "65000000", "21.0", "1a100080")
    )
