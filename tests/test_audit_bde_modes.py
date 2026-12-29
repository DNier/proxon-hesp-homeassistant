"""Offline mode comparison on synthetic export envelopes."""

import json
import struct
import sys

import pytest

from tests.test_audit_bde_boost import _export
from tests.test_bde_transaction import FILLER, frame, reply
from tools.audit_bde_modes import DIRECT, FLAGS, audit, main


def mode(value):
    return frame("118000", 0x020A, value.to_bytes(2, "little"))


def signals(a, b, flags, c=0):
    return (
        frame("118007", 0x0191, a.to_bytes(2, "little"))
        + frame("118000", 0x03B6, b.to_bytes(4, "little"))
        + frame("118000", 0x01F8, flags.to_bytes(4, "little"))
        + frame("118000", 0x022C, c.to_bytes(2, "little"))
    )


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
def test_mode_switch_brackets_direct_reply_but_not_node_30_or_other_boards(
    tmp_path, source
):
    answer = reply(0x0191, 2)
    rows = [
        (0, mode(3)),
        (500, reply(0x0191, 3) + signals(1, 3, 0x800)),
        (4000, mode(3)),
        (4400, frame("224000", 0x0191, bytes(4)) + frame("118001", 0x020A, bytes(2))),
        (4600, answer[:9]),
        (4700, answer[9:] + signals(0, 0, 0)),
        (9000, mode(2)),
        (12000, signals(0, 0, 0)),
        (14000, mode(2)),
        (18500, mode(3)),
    ]
    report = audit([_export(tmp_path / "test", rows, source)], source)
    data = report["observed"]
    assert data["regular_modes"] == {"comfort": 3, "eco_winter": 2}
    assert data["direct_modes"] == {"comfort": 1, "eco_winter": 1}
    assert data["bde_inventory"] == {DIRECT: 2}
    assert data["mode_transitions"] == {
        "comfort->eco_winter": 1,
        "eco_winter->comfort": 1,
    }
    assert data["direct_between_modes"] == {
        "comfort/comfort/comfort": 1,
        "comfort/eco_winter/eco_winter": 1,
    }
    assert len(data["stable_samples"]) == 8
    assert data["stable_changes"] == {}
    if source == "passive":
        assert report["distinct_utc"] == data
    else:
        assert not any(report["distinct_utc"].values())


def test_identical_event_exports_without_utc_count_as_one_window(tmp_path):
    rows = [(0, mode(3)), (1000, signals(0, 0, 0)), (5000, mode(3))]
    paths = [_export(tmp_path / name, rows, "event") for name in ("a", "b")]
    report = audit(paths, "event")
    assert report["captures"] == 2
    assert report["distinct_windows"] == 1
    assert report["observed"]["regular_modes"] == {"comfort": 4}
    assert not any(report["distinct_utc"].values())


def test_changes_with_unchanged_mode_and_utc_overlap_without_stitching(tmp_path):
    rows = [
        (0, mode(3)),
        (1000, signals(0, 1, 0)),
        (2000, reply(0x0191, 3)),
        (5000, mode(3)),
        (6000, signals(1, 3, 0x840, 1)),
        (10000, mode(3)),
        (11000, signals(1, 3, 0x800, 1)),
        (15000, mode(3)),
    ]
    paths = [
        _export(tmp_path / "a", rows),
        _export(tmp_path / "b", [(-500, FILLER), *rows]),
        _export(tmp_path / "c", [(ms + 60000, raw) for ms, raw in rows]),
    ]
    report = audit(paths)
    expected = {
        "118007/0x0191/2 comfort 0->1",
        "118000/0x03B6/4 comfort 1->3",
        f"{FLAGS} bit11 comfort 0->1",
        "118000/0x022C/2 comfort 0->1",
    }
    assert report["observed"]["stable_changes"] == dict.fromkeys(expected, 3)
    assert report["distinct_utc"]["stable_changes"] == dict.fromkeys(expected, 2)
    assert report["distinct_utc"]["bde_inventory"] == {DIRECT: 2}
    assert report["distinct_utc"]["stable_samples"][f"{FLAGS} bit11 comfort 1"] == 4


def test_unmapped_values_are_not_reinterpreted_as_known_states(tmp_path):
    rows = [
        (0, mode(3)),
        (1000, signals(0, 0, 0)),
        (2000, signals(2, 4, 0xFFFFFFFF, 2)),
        (3000, signals(3, 3, 0x800, 1)),
        (5000, mode(3)),
        (6000, reply(0x0191, 5)),
        (7000, signals(0, 0, 0)),
        (10000, mode(3)),
        (12000, mode(6)),
        (15000, mode(4)),
    ]
    data = audit([_export(tmp_path / "unknown", rows)])["observed"]
    assert data["regular_modes"] == {"comfort": 3, "unknown": 1, "stove": 1}
    assert data["direct_modes"] == {"unknown": 1}
    assert data["unknown_candidates"] == {
        "118007/0x0191/2": 1,
        "118000/0x03B6/4": 1,
        f"{FLAGS} bit11": 1,
        "118000/0x022C/2": 1,
    }
    assert sum(data["stable_samples"].values()) == 8
    assert not data["stable_changes"] and not data["mode_transitions"]


@pytest.mark.parametrize(
    "obstacle", ["direct_conflict", "same_time", "missing", "valid", "gap"]
)
def test_discard_unsupported_comparisons(tmp_path, obstacle):
    rows = [(0, mode(3)), (250, signals(0, 0, 0)), (1000, mode(3))]
    rows.append(
        (
            1500,
            {
                "direct_conflict": reply(0x0191, 2),
                "same_time": signals(0, 0, 0),
                "missing": mode(3),
                "valid": FILLER,
                "gap": FILLER,
            }[obstacle],
        )
    )
    rows.extend(
        [
            (7000 if obstacle == "gap" else 1500, signals(1, 1, 0x800, 1)),
            (7500 if obstacle == "gap" else 2000, mode(3)),
        ]
    )
    report = audit([_export(tmp_path / "uncertain", rows)])
    data = report["observed"]
    assert len(data["stable_changes"]) == (4 if obstacle == "valid" else 0)
    if obstacle == "direct_conflict":
        assert data["direct_between_modes"] == {"comfort/eco_winter/comfort": 1}


def test_wrong_lengths_and_receive_breaks_do_not_produce_mode_transitions(tmp_path):
    bad = reply(0x0191, 2)
    rows = [
        (0, mode(2)),
        (500, bad[:-1] + bytes([bad[-1] ^ 1])),
        (1000, mode(3)),
        (2100, frame("118000", 0x020A, bytes(4))),
        (3000, mode(4)),
        (3200, frame("124000", 0x0191, b"\x03")),
        (3500, mode(1)),
        (4000, frame("118007", 0x0191, bytes(4))),
        (4500, mode(0)),
        (11001, mode(1)),
        (12000, FILLER),
        (17502, mode(4)),
        (17502, mode(0)),
    ]
    report = audit(
        [
            _export(tmp_path / "broken", rows),
            _export(tmp_path / "another", [(18000, mode(1))]),
            _export(tmp_path / "empty", []),
        ]
    )
    assert report["captures"] == 2 and report["empty"] == 1
    assert report["framing_breaks"] == report["receive_gaps"] == 1
    assert report["mode_timing_breaks"] == 2
    data = report["observed"]
    assert data["bde_inventory"] == {"124000/0x0191/1": 1}
    assert data["direct_modes"] == {}
    assert data["unexpected_length"] == {
        "124000/0x0191/1": 1,
        "118000/0x020A/4": 1,
        "118007/0x0191/4": 1,
    }
    assert not data["mode_transitions"]


def test_private_payloads_dates_and_paths_are_not_printed(
    tmp_path, monkeypatch, capsys
):
    private = b"private-data"
    path = _export(
        tmp_path / "my-home.json",
        [(0, mode(2)), (2000, frame("124000", 0x0123, private)), (5000, mode(3))],
    )
    monkeypatch.setattr(sys, "argv", ["audit_bde_modes", str(path)])
    main()
    out = capsys.readouterr().out
    assert json.loads(out)["observed"]["bde_inventory"] == {"124000/0x0123/12": 1}
    for secret in [private.hex(), "private", "2026", path.name]:
        assert secret not in out
    _export(path, [(2500, mode(2)), (0, mode(3))])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    result = capsys.readouterr()
    assert not result.out and path.name not in result.err


def test_ambiguous_utc_excluded_and_incomplete_windows_never_join(tmp_path):
    path = _export(
        tmp_path / "ambiguous",
        [(0, mode(3)), (0.25, reply(0x0191, 3)), (6500, mode(2))],
    )
    report = audit(
        [
            path,
            _export(
                tmp_path / "partial", [(7000, mode(4)), (7100, reply(0x0191, 3)[:8])]
            ),
            _export(tmp_path / "rest", [(7200, reply(0x0191, 3)[8:]), (7300, mode(0))]),
        ]
    )
    assert report["observed"]["mode_transitions"] == {"comfort->eco_winter": 1}
    assert report["observed"]["direct_modes"] == {"comfort": 1}
    assert not report["distinct_utc"]["mode_transitions"]
    assert not report["distinct_utc"]["direct_modes"]


def _context(level=3, target=21.0):
    return frame("118000", 0x00E1, level.to_bytes(2, "little")) + frame(
        "118000", 0x0227, struct.pack("<f", target)
    )


def _rounds(*states):
    rows = []
    for i, state in enumerate(states):
        rows.append((5000 * i, mode(3)))
        rows.append((5000 * i + 1000, state + _context()))
    return [*rows, (5000 * len(states), mode(3))]


A = signals(0, 0, 0)
B = signals(0, 0, 0, 1)


def _switch(*after):
    rows = _rounds(B, B, *after)
    for i in range(4, len(rows), 2):
        rows[i] = (rows[i][0], mode(2))
    return rows


@pytest.mark.parametrize(
    ("after", "trace"),
    [
        ([A] * 6, "0,0,0,0,0,0"),
        ([B] * 6, "1,1,1,1,1,1"),
        ([B, B, B, A, A, A], "1,1,1,0,0,0"),
        ([A, A, B, B, A, B], "0,0,1,1,0,1"),
    ],
)
def test_mode_switch_profiles_distinguish_delayed_and_transient_changes(
    tmp_path, after, trace
):
    rows = _switch(*after)
    # Warmer request in the new mode. Keep the candidate sequence, never
    # interpret it as a change with a fixed setpoint or disclose the target.
    for i in range(5, len(rows), 2):
        rows[i] = (rows[i][0], after[(i - 5) // 2] + _context(target=22.5))
    report = audit(
        [
            _export(tmp_path / "whole", rows),
            _export(tmp_path / "extended", [*rows, (41000, FILLER)]),
        ]
    )
    key = f"comfort->eco_winter 118000/0x022C/2 1,1 / {trace}"
    assert report["observed"]["transition_profiles"][key] == 2
    assert report["distinct_utc"]["transition_profiles"][key] == 1
    assert len(report["distinct_utc"]["transition_profiles"]) == 4
    assert "22.5" not in json.dumps(report)


@pytest.mark.parametrize(
    "obstacle",
    [
        "short",
        "split",
        "turn",
        "last",
        "gap",
        "duplicate",
        "stale",
        "direct",
        "corrupt",
    ],
)
def test_mode_switch_profiles_require_continuous_complete_rounds(tmp_path, obstacle):
    rows = _switch(B, B, B, A, A, A)
    if obstacle == "short":
        rows.pop()
    elif obstacle == "split":
        rows = rows[:9]
    elif obstacle == "turn":
        rows[10] = (25000, mode(3))
    elif obstacle == "last":
        rows[-1] = (40000, mode(4))
    elif obstacle == "gap":
        rows = [(ms + (7000 if ms >= 10000 else 0), data) for ms, data in rows]
    elif obstacle == "duplicate":
        rows[3] = (6000, B + B + _context())
    elif obstacle == "stale":
        rows[5] = (12500.001, B + _context())
    elif obstacle == "direct":
        rows.insert(4, (7500, reply(0x191, 2)))
    else:
        rows.insert(4, (7500, b"\xff"))
    paths = [_export(tmp_path / "first", rows)]
    if obstacle == "split":
        paths.append(_export(tmp_path / "second", _switch(B, B, B, A, A, A)[8:]))
    assert not audit(paths)["observed"]["transition_profiles"]


@pytest.mark.parametrize(
    ("other", "changes"),
    [
        (B, "118000/0x022C/2 0->1->0"),
        (signals(1, 1, 0), "118007/0x0191/2 0->1->0 + 118000/0x03B6/4 0->1->0"),
        (signals(0, 3, 0x800), f"118000/0x03B6/4 0->3->0 + {FLAGS} bit11 0->1->0"),
    ],
)
def test_two_rounds_each_and_joint_changes_deduplicated_by_both_edges(
    tmp_path, other, changes
):
    rows = _rounds(A, A, A, other, other, other, A, A, A)
    paths = [
        _export(tmp_path / "long", rows),
        _export(tmp_path / "overlap", rows[2:-2]),
        _export(tmp_path / "later", [(ms + 60000, raw) for ms, raw in rows]),
    ]
    report = audit(paths)
    observations = report["observed"]
    key = f"comfort {changes}"
    assert observations["complete_rounds"] == {"comfort": 25}
    assert observations["repeated_returns"] == {key: 3}
    assert sum(observations["repeated_changes"].values()) == 6
    assert report["distinct_utc"]["repeated_returns"] == {key: 2}
    assert sum(report["distinct_utc"]["repeated_changes"].values()) == 4
    # Guard inputs must never leak as candidate labels.
    assert "21.0" not in json.dumps(report)


def test_two_reversals_with_shared_middle_plateau(tmp_path):
    rows = _rounds(A, A, B, B, A, A, B, B)
    report = audit([_export(tmp_path / "twice", rows, "event")], "event")
    assert report["observed"]["repeated_returns"] == {
        "comfort 118000/0x022C/2 0->1->0": 1,
        "comfort 118000/0x022C/2 1->0->1": 1,
    }
    assert report["observed"]["repeated_changes"] == {
        "comfort 118000/0x022C/2 0->1": 2,
        "comfort 118000/0x022C/2 1->0": 1,
    }
    assert not any(report["distinct_utc"].values())


@pytest.mark.parametrize(
    "replacement",
    [
        A,  # context missing
        A + _context() + A,  # duplicate observations in the same round
        A + _context(2),
        A + _context(5),
        A + _context(target=20.5),
        A + _context(target=float("nan")),
        signals(0, 0, 0x40) + _context(),
        signals(0, 0, 0xFFFFFFFF) + _context(),
        signals(2, 0, 0) + _context(),
        A + _context() + reply(0x191, 2),
        A + _context() + reply(0x191, 4),
        A + _context() + frame("118000", 0x0227, bytes(2)),
        A + _context() + b"\xff",
    ],
)
def test_context_breaks_cannot_bridge_two_settled_states(tmp_path, replacement):
    rows = _rounds(A, A, A, B, B, A, A)
    rows[5] = (11000, replacement)
    observed = audit([_export(tmp_path / "break", rows)])["observed"]
    assert not observed["repeated_returns"]
    assert observed["repeated_changes"] == {"comfort 118000/0x022C/2 1->0": 1}


@pytest.mark.parametrize(
    "obstacle", ["date", "mode", "gap", "late_field", "incomplete", "split", "spike"]
)
def test_reversal_requires_uninterrupted_rounds_in_one_window(tmp_path, obstacle):
    rows = _rounds(A, A, B, B, A, A)
    if obstacle == "mode":
        rows[6] = (15000, mode(2))
    elif obstacle == "gap":
        rows = [((ms + 7000 if ms >= 15000 else ms), raw) for ms, raw in rows]
    elif obstacle == "late_field":
        rows[7] = (19000, rows[7][1])
    elif obstacle == "incomplete":
        rows.pop()
    elif obstacle == "spike":
        rows = _rounds(A, A, B, A, A)
    elif obstacle == "date":
        # A second receipt during the same millisecond prevents UTC attribution.
        rows.insert(6, (11000.25, FILLER))
    paths = [_export(tmp_path / "part", rows)]
    if obstacle == "split":
        paths = [
            _export(tmp_path / "first", rows[:9]),
            _export(tmp_path / "last", rows[4:]),
        ]
    report = audit(paths)
    assert bool(report["observed"]["repeated_returns"]) == (obstacle == "date")
    assert not report["distinct_utc"]["repeated_returns"]
