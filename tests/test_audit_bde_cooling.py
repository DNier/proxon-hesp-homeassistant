"""Offline 022A report context. No commands or durable permission inference."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.test_audit_bde_boost import _export
from tests.test_audit_bde_modes import _context, mode, signals
from tests.test_bde_transaction import FILLER, NEXT, TRIGGER, frame, reply
from tools.audit_bde_modes import audit, audit_windows


def direct(n):
    return frame("124000", 0x022A, n.to_bytes(2, "little"))


def report(n):
    return frame("118000", 0x022C, n.to_bytes(2, "little"))


def sample(level=3, value=1):
    return [
        (0, mode(level)),
        (100, report(value)),
        (2000, direct(value)),
        (5000, mode(level)),
        (5100, report(value)),
    ]


@pytest.mark.parametrize("source", ["event", "capture", "passive"])
def test_mode_specific_brackets_do_not_join_or_double_count(tmp_path, source):
    rows = sample() + [
        (7500, direct(0)),
        (10000, mode(3) + report(0)),
        (12500, direct(0)),
        (15000, mode(2) + report(0)),
        (17000, direct(0)),
        (20000, mode(2) + report(0)),
    ]
    exports = [
        _export(tmp_path / name, part, source)
        for name, part in (
            ("full", rows),
            ("overlap", rows[3:]),
            ("left", rows[:3]),
            ("right", rows[3:5]),
        )
    ]
    out = audit(exports, source)
    assert out["observed"]["cooling_between_reports"] == {
        "comfort 1/1/1": 1,
        "comfort 1/0/0": 2,
        "eco_winter 0/0/0": 2,
    }
    distinct = out["distinct_utc"]["cooling_between_reports"]
    if source == "passive":
        assert distinct == {
            "comfort 1/1/1": 1,
            "comfort 1/0/0": 1,
            "eco_winter 0/0/0": 1,
        }
        assert out["distinct_utc"]["direct_cooling"] == {"1": 1, "0": 3}
    else:
        assert distinct == {}


def test_only_exact_words_and_routes_no_private_payloads(tmp_path):
    other = frame("118000", 0x022A, bytes.fromhex("0000a841"))
    bad = direct(1)
    rows = [
        (0, mode(3) + report(0)),
        (
            200,
            other
            + frame("224000", 0x022A, bytes(2))
            + frame("124000", 0x022C, bytes(2)),
        ),
        (2000, direct(0)),
        (2500, other + reply(0x191, 3)),
        (5000, mode(3) + report(0)),
        (5500, direct(0x100)),
        (6000, frame("124000", 0x022A, b"private")),
        (6500, bad[:-1] + bytes([bad[-1] ^ 1])),
        (7000, frame("118007", 0x022A, bytes(2))),
    ]
    summary = audit([_export(tmp_path / "secret.json", rows)])
    data = summary["observed"]
    assert data["direct_cooling"] == {"0": 1, "unknown": 1}
    assert data["cooling_between_reports"] == {"comfort 0/0/0": 1}
    assert data["unexpected_length"] == {"124000/0x022A/7": 1}
    for secret in ("secret", "0000a841", b"private".hex(), "2026", "256"):
        assert secret not in json.dumps(summary)


@pytest.mark.parametrize("index", range(5))
def test_no_split_receipt_is_used_in_a_bracket(tmp_path, index):
    rows = sample()
    ms, data = rows[index]
    rows[index : index + 1] = [(ms, data[:4]), (ms + 10, data[4:])]
    observed = audit([_export(tmp_path / "split", rows)])["observed"]
    assert observed["direct_cooling"] == {"1": 1}
    assert not observed["cooling_between_reports"]


@pytest.mark.parametrize(
    "obstacle",
    [
        reply(0x191, 2),
        reply(0x191, 8),
        direct(1),
        report(0),
        direct(0xFFFF),
        mode(2),
        frame("124000", 0x022A, bytes(4)),
        b"\xff",
    ],
)
def test_conflicting_context_cannot_supply_a_comparison(tmp_path, obstacle):
    rows = sample()
    rows.insert(3, (3000, obstacle))
    assert not audit([_export(tmp_path / "bad", rows)])["observed"][
        "cooling_between_reports"
    ]


@pytest.mark.parametrize(
    ("times", "match"),
    [
        ((0, 0, 2000, 5000, 5000), True),
        ((0, 100, 100, 5000, 5100), False),
        ((0, 100, 5000, 5000, 5100), False),
        ((0, 500, 2000, 3500, 4000), True),
        ((0, 500, 2000, 6500, 7000), True),
        ((0, 500.001, 2000, 5000, 5100), False),
        ((0, 100, 2000, 5000, 5500.001), False),
        ((0, 100, 2000, 3499, 3600), False),
        ((0, 100, 2000, 3500, 3599), False),
        ((0, 100, 2000, 6500.001, 6600), False),
        ((0, 100, 2000, 6500, 6600.001), False),
    ],
)
def test_pair_and_cycle_bounds_include_sub_millisecond_overruns(tmp_path, times, match):
    rows = [(ms, data) for ms, (_, data) in zip(times, sample(), strict=True)]
    observed = audit([_export(tmp_path / "time", rows)])["observed"]
    assert bool(observed["cooling_between_reports"]) == match


def test_direct_observations_preserve_complete_round_and_target_analysis(tmp_path):
    first = mode(3) + signals(1, 1, 0, 1) + _context()
    rows = [(0, first), (5000, first), (10000, mode(3))]
    base = audit([_export(tmp_path / "original", rows)], include_targets=True)
    rows.insert(1, (2000, FILLER + direct(1)))
    updated = audit([_export(tmp_path / "new", rows)], include_targets=True)
    assert updated["observed"]["cooling_between_reports"] == {"comfort 1/1/1": 1}
    for field in ("repeated_targets", "complete_rounds", "stable_samples"):
        assert updated["observed"][field] == base["observed"][field]


def test_ambiguous_millisecond_cannot_mask_subms_overrun(tmp_path):
    rows = sample()
    rows[1] = (500.001, report(1))
    rows.insert(3, (2000.25, FILLER))
    summary = audit([_export(tmp_path / "ambiguous", rows)])
    assert summary["observed"]["direct_cooling"] == {"1": 1}
    assert not summary["distinct_utc"]["direct_cooling"]
    assert not summary["observed"]["cooling_between_reports"]


def test_wrong_length_022a_does_not_break_other_mode_analysis(tmp_path):
    rows = [(0, mode(3)), (2500, frame("124000", 0x022A, bytes(4))), (5000, mode(2))]
    summary = audit([_export(tmp_path / "wrong-length", rows)])["observed"]
    assert summary["mode_transitions"] == {"comfort->eco_winter": 1}
    assert not summary["direct_cooling"]
    assert summary["unexpected_length"] == {"124000/0x022A/4": 1}


@pytest.mark.parametrize("source", ["event", "passive", "capture"])
@pytest.mark.parametrize(
    ("tail", "closed"),
    [
        ([(2055, NEXT)], True),
        ([(2298, NEXT)], False),
        (
            [(2055, frame("108000", 0x02D9, b"\x01\0")), (2074, TRIGGER), (2159, NEXT)],
            False,
        ),
        ([(2055, NEXT[:4]), (2056, NEXT[4:])], False),
        ([(2055, NEXT + FILLER)], False),
        ([], False),
    ],
)
def test_closed_direct_answers_are_a_subset_of_observations(
    tmp_path, source, tail, closed
):
    rows = sample()[:2] + [(1975, TRIGGER), (2000, direct(1))] + tail + sample()[3:]
    full = _export(tmp_path / "full", rows, source)
    partial = _export(tmp_path / "left", rows[:4], source)
    other = _export(tmp_path / "right", rows[3:], source)
    summary = audit([full, partial, other, full], source)
    data = summary["observed"]
    assert data["direct_cooling"] == {"1": 4}
    assert data["cooling_between_reports"] == {"comfort 1/1/1": 2}
    assert data["direct_cooling_closed"] == ({"1": 2} if closed else {})
    assert data["cooling_with_reply_window"] == ({"comfort 1/1/1": 2} if closed else {})
    distinct = summary["distinct_utc"]["cooling_with_reply_window"]
    assert distinct == ({"comfort 1/1/1": 1} if closed and source == "passive" else {})


def test_late_utc_close_cannot_round_into_an_accepted_window(tmp_path):
    rows = (
        sample()[:2]
        + [
            (1975, TRIGGER),
            (2000, direct(1)),
            (2075.001, NEXT),
        ]
        + sample()[3:]
    )
    data = audit([_export(tmp_path / "late", rows)])["observed"]
    assert data["cooling_between_reports"] == {"comfort 1/1/1": 1}
    assert not data["direct_cooling_closed"]
    assert not data["cooling_with_reply_window"]


@pytest.mark.parametrize(
    ("start", "end", "inside"),
    [
        (99.999, 180, False),
        (100, 180, True),
        (4920, 5000, True),
        (4920, 5000.001, False),
    ],
)
def test_ordered_elapsed_slots_cannot_hide_utc_overlap(start, end, inside):
    origin = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        (0, 0, mode(3)),
        (100, 100, report(1)),
        (1975, start, TRIGGER),
        (2000, start + 25, direct(1)),
        (2055, end, NEXT),
        (5000, 5000, mode(3)),
        (5100, 5100, report(1)),
    ]
    chunks = [
        {
            "elapsed_ms": ms,
            "received_utc": (origin + timedelta(milliseconds=utc)).isoformat(),
            "hex": raw.hex(),
        }
        for ms, utc, raw in rows
    ]
    result = audit_windows([chunks])
    for data in (result["observed"], result["distinct_utc"]):
        assert data["direct_cooling_closed"] == {"1": 1}
        assert data["cooling_between_reports"] == {"comfort 1/1/1": 1}
        assert data["cooling_with_reply_window"] == (
            {"comfort 1/1/1": 1} if inside else {}
        )
