"""Stable central target observations must stay within one mode and window."""

import json
import struct
import sys
from functools import partial

import pytest

from tests.test_audit_bde_boost import _export
from tests.test_audit_bde_modes import mode, signals
from tests.test_bde_transaction import frame, reply
from tools import audit_bde_modes

audit = partial(audit_bde_modes.audit, include_targets=True)


def target(value):
    return frame("118000", 0x0227, struct.pack("<f", value))


def rounds(*values, operating=3):
    rows = []
    for i, value in enumerate(values):
        rows.append((i * 5000, mode(operating)))
        rows.append((i * 5000 + 1000, target(value)))
    return [*rows, (len(values) * 5000, mode(operating))]


def test_temperature_output_is_opt_in(tmp_path, monkeypatch, capsys):
    rows = rounds(21, 21)
    rows.insert(2, (2000, reply(0x194, 20.5)))
    path = _export(tmp_path / "device", rows)
    monkeypatch.setattr(sys, "argv", ["audit", str(path)])
    audit_bde_modes.main()
    private = capsys.readouterr().out
    assert "21.0" not in private and "20.5" not in private
    assert "direct_targets" not in private
    monkeypatch.setattr(sys, "argv", ["audit", "--include-targets", str(path)])
    audit_bde_modes.main()
    detailed = json.loads(capsys.readouterr().out)
    assert detailed["observed"]["direct_targets"] == {"20.5": 1}
    assert detailed["observed"]["repeated_targets"] == {"comfort 21.0": 1}
    for group, values in json.loads(private)["observed"].items():
        assert detailed["observed"][group] == values


@pytest.mark.parametrize("gap", [6500, 6500.001, 6501, 7063.420, 7988.754])
def test_receive_pause_preserves_both_plateaus_but_breaks_comparison(tmp_path, gap):
    rows = rounds(21, 21, 20.5, 20.5)
    rows[5] = (6000 + gap, target(20.5))
    rows.insert(4, (7500, reply(0x194, 20.5)))
    data = audit([_export(tmp_path / "data", rows)])["observed"]
    assert data["repeated_targets"] == {"comfort 21.0": 1, "comfort 20.5": 1}
    assert data["direct_targets"] == {"20.5": 1}
    assert bool(data["settled_target_changes"]) == (gap == 6500)
    assert bool(data["direct_between_targets"]) == (gap == 6500)


@pytest.mark.parametrize("gap", [6500, 6500.001])
def test_mode_boundary_preserves_microsecond_precision(tmp_path, gap):
    rows = rounds(21, 21, 20.5, 20.5)
    rows[4] = (5000 + gap, mode(3))
    rows[5] = (12000, target(20.5))
    result = audit([_export(tmp_path / "data", rows)])
    assert result["mode_timing_breaks"] == (gap > 6500)
    assert bool(result["observed"]["settled_target_changes"]) == (gap == 6500)


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
def test_two_matching_rounds_each_side_and_no_cross_file_join(tmp_path, source):
    rows = rounds(21, 21, 24, 24, 21, 21, operating=4)
    exports = [
        _export(tmp_path / name, subset, source)
        for name, subset in (
            ("full", rows),
            ("overlap", rows[:9]),
            ("left", rows[:5]),
            ("right", rows[4:]),
        )
    ]
    result = audit(exports, source)
    observed = result["observed"]
    assert observed["settled_target_changes"] == {
        "stove 21.0->24.0": 2,
        "stove 24.0->21.0": 2,
    }
    assert observed["repeated_targets"] == {"stove 21.0": 5, "stove 24.0": 3}
    unique = result["distinct_utc"]
    if source == "passive":
        assert unique["repeated_targets"] == {"stove 21.0": 2, "stove 24.0": 1}
        assert unique["settled_target_changes"] == {
            "stove 21.0->24.0": 1,
            "stove 24.0->21.0": 1,
        }
    else:
        assert unique["repeated_targets"] == unique["settled_target_changes"] == {}


@pytest.mark.parametrize("stamp", [2000, 5500])
def test_direct_comparison_on_either_side_of_mode_frame(tmp_path, stamp):
    rows = rounds(21, 20.5, 20.5)
    answer = reply(0x194, 20.5)
    rows.extend(
        [
            (stamp, answer[:5]),
            (stamp + 50, answer[5:]),
            (7200, reply(0x194, 21.0)),  # contradictory with both reports
            (7300, reply(0x194, 17.5)),  # outside confirmed direct values
            (7400, frame("124000", 0x194, b"\x00\x01")),
            (7500, frame("224000", 0x194, struct.pack("<f", 21.0))),
        ]
    )
    report = audit([_export(tmp_path / "data", sorted(rows))])
    data = report["observed"]
    assert data["direct_targets"] == {"20.5": 1, "21.0": 1, "unknown": 2}
    assert data["direct_between_targets"] == {
        "comfort 21.0/20.5/20.5": 1,
        "comfort 20.5/21.0/20.5": 1,
        "comfort 20.5/unknown/20.5": 2,
    }
    assert data["repeated_targets"] == {"comfort 20.5": 1}
    assert not data["settled_target_changes"]
    assert "17.5" not in json.dumps(report)


@pytest.mark.parametrize(
    "obstacle",
    [
        "mode",
        "direct_mode",
        "unknown",
        "missing",
        "duplicate",
        "timing",
        "wrong_board",
        "malformed",
        "framing",
        "corrupt",
    ],
)
def test_no_bridge_across_uncertain_round(tmp_path, obstacle):
    rows = rounds(21, 21, 20.5, 20.5)
    if obstacle == "mode":
        rows[4] = (10000, mode(2))
    elif obstacle == "direct_mode":
        rows.insert(4, (7000, reply(0x191, 2)))
    elif obstacle == "unknown":
        rows[3] = (6000, target(float("nan")))
    elif obstacle == "missing":
        rows.pop(3)
    elif obstacle == "duplicate":
        rows.insert(4, (6200, target(21)))
    elif obstacle == "timing":
        rows[5] = (12501, target(20.5))
    elif obstacle == "wrong_board":
        rows[3] = (6000, frame("118007", 0x227, struct.pack("<f", 21.0)))
    elif obstacle == "malformed":
        rows[3] = (6000, frame("118000", 0x227, b"\x01\x02"))
    elif obstacle == "framing":
        rows.insert(4, (7000, b"\xff"))
    else:
        raw = target(21)
        rows[3] = (6000, raw[:-1] + bytes([raw[-1] ^ 1]))
    result = audit([_export(tmp_path / "data", rows)])
    assert not result["observed"]["settled_target_changes"]


def test_equal_arrival_time_does_not_establish_direct_order(tmp_path):
    rows = rounds(21, 21)
    rows.insert(2, (1000, reply(0x194, 21.0)))
    data = audit([_export(tmp_path / "data", rows)])["observed"]
    assert data["target_time_ambiguous"] == {"comfort": 1}
    assert not data["direct_between_targets"]


def test_target_readbacks_do_not_change_permission_rounds(tmp_path):
    rows = []
    for i in range(4):
        rows.extend(
            [
                (5000 * i, mode(3)),
                (
                    5000 * i + 1000,
                    signals(int(i >= 2), 0, 0)
                    + frame("118000", 0xE1, b"\x03\0")
                    + target(21),
                ),
                (5000 * i + 2000, reply(0x194, 21.0)),
            ]
        )
    rows.append((20000, mode(3)))
    data = audit([_export(tmp_path / "data", rows)])["observed"]
    assert data["complete_rounds"] == {"comfort": 4}
    assert len(data["repeated_changes"]) == 1
    assert data["direct_targets"] == {"21.0": 4}
    assert data["direct_between_targets"] == {"comfort 21.0/21.0/21.0": 3}
