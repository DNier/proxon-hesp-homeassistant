"""Synthetic P2 level evidence only. No live receiver."""

import json
import sys

import pytest

from tests.test_audit_bde_boost import OFF, ON, _export
from tests.test_audit_bde_modes import mode
from tests.test_bde_transaction import FILLER, frame
from tools.audit_bde_eco import STATUS, STORED, audit, audit_windows, main


def request(level):
    return frame("118000", 0x00E1, level.to_bytes(2, "little"))


def reply(point, level):
    return frame("124000", point, level.to_bytes(2, "little"))


def status(word):
    return frame("224000", 0x0208, word.to_bytes(4, "little"))


LEVEL3 = status(0x8000101A)
LEVEL4 = status(0x80001022)
ECO = mode(2)
COMFORT = mode(3)


def test_additional_eco_demands_are_wire_observations_only():
    rows = [
        mode(1) + OFF + request(2),
        request(1),
        OFF + request(1),
        request(4),
        OFF + request(4),
        request(1),
        mode(1) + OFF + request(1),
        request(1),  # same value cannot distinguish a repeat from re-selection
        OFF + request(1),
        COMFORT + OFF + request(3) + request(3),
    ]
    chunks = [dict(elapsed_ms=i * 1000, hex=row.hex()) for i, row in enumerate(rows)]
    result = audit_windows(iter([chunks, chunks]))
    assert result["distinct_windows"] == 1
    assert result["observed"]["extra_requests"] == {
        f"eco_summer boost=off from={before} to={after}": 2
        for before, after in ((2, 1), (1, 4), (4, 1), (1, 1))
    }
    assert not result["distinct_utc"]["extra_requests"]
    assert not result["observed"]["selection_vs_request"]


@pytest.mark.parametrize(
    "interruption",
    [
        reply(0x191, 3),
        reply(0x191, 99),
        frame("124000", 0x19A, b"\x01"),
        frame("124000", 0x19A, b"\xff"),
    ],
)
def test_direct_veto_cannot_be_undone_by_another_direct_reply(tmp_path, interruption):
    direct = reply(0x191, 2) + frame("124000", 0x19A, b"\x00")
    rows = [
        (0, ECO + OFF + request(3) + LEVEL3),
        (300, interruption + direct + request(3) + reply(0x196, 3)),
        (500, ECO + OFF + LEVEL3 + request(2) + direct + reply(0x196, 2)),
    ]
    data = audit([_export(tmp_path / "veto", rows)])["distinct_utc"]
    assert not data["extra_requests"]
    assert data["direct_context"] == {
        "0196=2 eco_winter boost=off request=2 controller=3": 1
    }


def test_fractional_utc_overruns_do_not_extend_context(tmp_path):
    rows = [
        (0, ECO + OFF + request(3) + status(0x8200931A)),
        (6000.1, reply(0x192, 3)),
        (6500.1, reply(0x19D, 3) + request(3)),
    ]
    data = audit([_export(tmp_path / "late", rows)])["observed"]
    assert not data["direct_vs_previous"]
    assert not data["extra_requests"]


@pytest.mark.parametrize("source", ["passive", "event", "capture"])
def test_direct_comparison_respects_receipt_order_on_boost_edges(tmp_path, source):
    rows = [
        (0, COMFORT + OFF + LEVEL3 + request(3)),
        (1000, ON + request(4)),
        (1500, reply(0x019D, 4) + reply(0x0192, 3)),
        (1800, reply(0x0196, 3) + LEVEL4),
        (5000, COMFORT + OFF + request(3)),
        (5200, reply(0x0192, 4) + reply(0x019D, 3)),
        (5500, LEVEL3),
    ]
    report = audit([_export(tmp_path / "test", rows, source)], source)
    data = report["observed"]
    assert data["direct_vs_previous"] == {
        "0192 3/3": 1,
        "0192 4/4": 1,
        "019D 4/4": 1,
        "019D 3/3": 1,
        "0196 3/4": 1,
    }
    assert data["selection_vs_request"] == {"comfort 3/4": 1}
    assert data["request_changes"] == {
        "comfort boost=on request=4 controller=3 from=3": 1,
        "comfort boost=off request=3 controller=4 from=4": 1,
    }
    assert data["controller_changes"] == {
        "comfort boost=on request=4 controller=4 from=3": 1,
        "comfort boost=off request=3 controller=3 from=4": 1,
    }
    assert data["direct_context"]["0192=3 comfort boost=on request=4 controller=3"] == 1
    assert (
        data["direct_context"]["0192=4 comfort boost=off request=3 controller=4"] == 1
    )
    if source == "passive":
        assert report["distinct_utc"] == data
    else:
        assert not any(report["distinct_utc"].values())


@pytest.mark.parametrize("word", [0x8000101A, 0x8200931A, 0x9200131A])
def test_direct_eco_one_confirms_request_independently_of_controller(tmp_path, word):
    rows = [
        (0, ECO + OFF + status(word) + request(3)),
        (1000, request(1)),
        (1500, reply(0x0196, 1) + reply(0x0192, 3)),
        (5000, ECO + OFF + status(word)),
        (5400, request(3) + reply(0x0196, 3)),
    ]
    paths = [
        _export(tmp_path / "a", rows),
        _export(tmp_path / "b", [(-500, FILLER), *rows]),
    ]
    report = audit([*paths, paths[0]])
    assert report["distinct_windows"] == 2 and report["captures"] == 3
    data = report["distinct_utc"]
    pair = "eco_winter boost=off request=1 controller=3"
    assert report["observed"]["at_request"][pair] == 3
    assert data["at_request"][pair] == data["at_controller"][pair] == 1
    assert data["request_changes"][f"{pair} from=3"] == 1
    assert data["controller_changes"] == {}
    assert data["direct_vs_previous"] == {"0192 3/3": 1, "0196 3/3": 1, "0196 1/1": 1}
    assert data["selection_vs_request"] == {"eco_winter 3/3": 1, "eco_winter 1/1": 1}
    assert data["values"][f"{STORED} 1"] == 1
    assert data["values"][f"{STATUS} 3"] == 2


def test_mixed_eco_and_comfort_selections_no_fill_forward(tmp_path):
    two = reply(0x0196, 2)
    rows = [
        (0, COMFORT + ON + LEVEL4 + request(4)),
        (300, two[:5]),
        (550, two[5:] + ECO + reply(0x0196, 3)),
        (900, request(3) + two + request(2)),
        (1500, two + reply(0x019D, 3)),
        (1800, frame("224000", 0x0196, bytes(4)) + frame("104000", 0x0196, b"\1\0")),
        (2000, frame("124000", 0x0196, bytes(4))),
    ]
    result = audit([_export(tmp_path / "test", rows)])
    # Two distinct panel replies arrive in the same 550 ms receive block.
    assert result["observed"]["inventory"][STORED] == 4
    report = result["distinct_utc"]
    assert report["selection_vs_request"] == {
        "comfort 2/4": 1,
        "eco_winter 2/3": 1,
        "eco_winter 2/2": 1,
    }
    assert report["direct_vs_previous"]["019D 3/2"] == 1
    assert report["inventory"] == {
        STORED: 3,
        "224000/0x0196/4": 1,
        "104000/0x0196/2": 1,
        "124000/0x0196/4": 1,
        "124000/0x019D/2": 1,
    }
    assert report["unexpected_length"] == {"124000/0x0196/4": 1}
    assert not report["request_changes"]


@pytest.mark.parametrize("word", [0x8000001A, 0x80009312, 0x9000931A, 0xFFFFFFFF])
def test_unqualified_status_replaces_old_controller_but_not_independent_request(
    tmp_path, word
):
    rows = [
        (0, ECO + OFF + LEVEL3 + request(3)),
        (1000, status(word)),
        (1500, request(2) + reply(0x0192, 3) + reply(0x019D, 2)),
        (2000, LEVEL3),
    ]
    report = audit([_export(tmp_path / "test", rows)])["observed"]
    assert report["direct_vs_previous"] == {"019D 2/2": 1}
    assert not report["request_changes"] and not report["direct_context"]
    assert report["values"][f"{STATUS} unknown"] == 1
    assert report["at_controller"] == {"eco_winter boost=off request=2 controller=3": 1}


def test_p2_specific_requires_recent_preceding_eco_winter_mode(tmp_path):
    specific = status(0x8200931A)
    readback = reply(0x0192, 3)
    rows = [
        (0, specific + ECO + readback),
        (500, specific),
        (6000, readback),
        (6001, readback + specific),
        (6500, COMFORT + specific + readback),
    ]
    report = audit([_export(tmp_path / "test", rows)])["observed"]
    assert report["direct_vs_previous"] == {"0192 3/3": 1}
    assert report["values"][f"{STATUS} unknown"] == 3


@pytest.mark.parametrize("fault", ["gap", "crc", "stale", "mode", "incomplete"])
def test_missing_or_invalid_receipts_never_bridge_mismatches(tmp_path, fault):
    start = COMFORT + OFF + LEVEL3 + request(3)
    end = reply(0x0192, 3) + reply(0x019D, 3) + request(4)
    if fault == "incomplete":
        paths = [
            _export(tmp_path / "one", [(0, start)]),
            _export(tmp_path / "two", [(1000, end)]),
        ]
    elif fault == "gap":
        paths = [_export(tmp_path / "test", [(0, start), (6501, end)])]
    else:
        separator = {
            "stale": FILLER,
            "mode": mode(6),
            "crc": FILLER[:-1] + bytes([FILLER[-1] ^ 1]),
        }[fault]
        rows = [(0, start), (500, separator), (6501 if fault == "stale" else 600, end)]
        paths = [_export(tmp_path / "test", rows)]
    report = audit(paths)
    assert report["receive_gaps"] == int(fault == "gap")
    assert report["framing_breaks"] == int(fault == "crc")
    data = report["observed"]
    assert not data["direct_vs_previous"] and not data["direct_context"]
    assert not data["request_changes"] and not data["controller_changes"]


def test_private_data_and_ambiguous_utc_not_exposed(tmp_path, monkeypatch, capsys):
    path = _export(
        tmp_path / "private-home.json",
        [
            (0, ECO + OFF + LEVEL3 + request(3)),
            (0.25, reply(0x0192, 3)),
            (700, frame("224000", 0x0196, b"example-data")),
        ],
    )
    monkeypatch.setattr(sys, "argv", ["audit_bde_eco", str(path)])
    main()
    out = capsys.readouterr().out
    report = json.loads(out)
    assert not report["distinct_utc"]["direct_vs_previous"]
    assert report["observed"]["direct_vs_previous"] == {"0192 3/3": 1}
    for secret in [path.name, LEVEL3.hex(), "2026", b"example-data".hex()]:
        assert secret not in out
    _export(path, [(500, LEVEL3), (0, request(4))])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    result = capsys.readouterr()
    assert not result.out and path.name not in result.err
