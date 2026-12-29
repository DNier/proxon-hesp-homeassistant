"""Eco selection evidence must remain inside a single continuous observation."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_audit_bde_boost import OFF
from tests.test_audit_bde_eco import ECO, LEVEL3, reply, request
from tests.test_bde_transaction import FILLER
from tools.audit_bde_eco import STORED, audit_windows

START = ECO + OFF + LEVEL3 + request(3)
CHOICE = reply(0x196, 3)


def chunk(elapsed_ms, utc_us, frame):
    data = {"elapsed_ms": elapsed_ms, "hex": frame.hex()}
    if utc_us is not None:
        when = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(microseconds=utc_us)
        data["received_utc"] = when.isoformat()
    return data


@pytest.mark.parametrize("middle", [None, 6_500_001])
def test_split_choice_does_not_cross_a_utc_break(middle):
    rows = [
        chunk(0, 0, START + CHOICE[:5]),
        chunk(100, middle, CHOICE[5:] + request(3)),
        chunk(200, 6_600_000, START + CHOICE),
    ]
    report = audit_windows([rows])
    assert report["receive_gaps"] == (2 if middle is None else 1)
    assert report["observed"]["inventory"] == {STORED: 1}
    assert not report["observed"]["extra_requests"]
    assert report["distinct_utc"]["direct_context"] == {
        "0196=3 eco_winter boost=off request=3 controller=3": 1
    }


def test_utc_reversal_is_rejected_even_when_elapsed_increases():
    rows = [
        chunk(0, 0, START),
        chunk(200, 500_000, FILLER),
        chunk(500, 300_000, CHOICE),
    ]
    with pytest.raises(ValueError, match="Unordered UTC"):
        audit_windows([rows])


@pytest.mark.parametrize("ambiguous", ["start", "end"])
def test_same_millisecond_receipts_keep_their_own_freshness_limits(ambiguous):
    rows = [
        chunk(0, 0, START),
        chunk(1000, 1_000_000, FILLER),
        chunk(6499 if ambiguous == "start" else 6500, 6_500_000, CHOICE),
        chunk(6500, 6_500_001, CHOICE),
    ]
    if ambiguous == "start":
        rows.insert(1, chunk(0, 1, FILLER))
    report = audit_windows([rows])
    assert not report["receive_gaps"]
    assert report["observed"]["inventory"] == {STORED: 2}
    assert report["observed"]["selection_vs_request"] == {"eco_winter 3/3": 1}
    assert not report["distinct_utc"]["selection_vs_request"]
