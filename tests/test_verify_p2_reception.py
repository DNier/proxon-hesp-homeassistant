"""Check saved action responses independently of the live observation fixture."""

import json

import pytest

from tools.verify_p2_reception import main


def _row(count, status="matched", direction="turn_on"):
    return {
        "status": status,
        "mismatch_field": None,
        "action": direction if count else None,
        "consecutive_closed_slots": count,
    }


@pytest.fixture
def response():
    return {
        "connected": True,
        "interrupted_by_control": False,
        "interrupted_by_clock": False,
        "timing": {"candidates_with_fast_processing": 12},
        "readiness": {
            "boost_sequence": {
                "seconds": 45,
                "from_delivery": {"turn_on": 5, "turn_off": 0},
                "from_empty": {"turn_on": 4, "turn_off": 0},
                "at_end": {
                    "from_delivery": _row(5),
                    "from_empty": _row(4),
                    "four_closed_for": "turn_on",
                },
            },
            "lead": {
                "requests": 9,
                "pairs": 9,
                "fast_candidates": 5,
                "within_budget": 8,
                "fast_within_budget": 4,
                "no_empty_sample": 1,
                "invalid_order": 0,
                "late_at_check": 0,
                "late_at_dispatch": 0,
                "late_at_delivery": 0,
            },
        },
        "recent": {"series": "private", "boost": _row(10)},
    }


@pytest.fixture
def check(tmp_path, capsys):
    source = tmp_path / "private.json"

    def run(data, code):
        body = data if isinstance(data, str) else json.dumps(data)
        source.write_text(body)
        assert main([str(source)]) == code
        assert source.read_text() == body
        output = capsys.readouterr()
        assert "private" not in output.out and not output.err
        return output.out.strip()

    return run


def test_closed_runs_can_have_different_lengths(response, check):
    result = json.loads(check(response, 0))
    assert result["observation"] == "switch_on_baseline_observed"
    assert result["peaks_delivery_empty"]["turn_on"] == [5, 4]
    assert result["missed_pairs"]["no_empty_sample"] == 1
    assert result["recent"]["consecutive_closed_slots"] == 10


@pytest.mark.parametrize("direction", ["turn_on", "turn_off"])
@pytest.mark.parametrize(
    ("peak", "opposite", "tail", "fits"),
    [
        (4, 1, 4, False),
        (5, 1, 5, False),
        (3, 1, 3, True),
        (2, 2, 2, True),
        (7, 0, 7, True),
        (8, 0, 8, False),
        (4, 0, 2, True),  # Four matches, one missed slot, two matches.
        (4, 0, 3, False),
        (5, 0, 4, False),
    ],
)
def test_closed_runs_fit_the_observation(
    response, check, direction, peak, opposite, tail, fits
):
    readiness = response["readiness"]
    sequence = readiness["boost_sequence"]
    other = "turn_off" if direction == "turn_on" else "turn_on"
    end = sequence["at_end"]
    for key in ("from_delivery", "from_empty"):
        sequence[key] = {direction: peak, other: opposite}
        end[key] = _row(tail, direction=direction)
    end["four_closed_for"] = direction if tail >= 4 else None
    response["recent"]["boost"] = _row(tail, direction=direction)
    count = peak + opposite + (tail if tail < peak else 0)
    readiness["lead"].update(
        fast_candidates=count,
        fast_within_budget=count,
        within_budget=9,
        no_empty_sample=0,
    )
    if not fits:
        assert check(response, 1) == "incomplete timing_counts"
    elif tail < 4:
        assert (
            json.loads(check(response, 1))["observation"] == "no_closed_sequence_at_end"
        )
    elif direction == "turn_off":
        assert (
            json.loads(check(response, 1))["observation"] == "switch_off_baseline_only"
        )
    else:
        assert (
            json.loads(check(response, 0))["observation"]
            == "switch_on_baseline_observed"
        )


@pytest.mark.parametrize(
    ("peak", "tail", "paired", "fits"),
    [
        (4, 2, 6, True),
        (4, 2, 5, False),
        (4, 3, 7, False),
    ],
)
def test_distinct_empty_runs_inside_a_continuous_delivery_run(
    response, check, peak, tail, paired, fits
):
    readiness = response["readiness"]
    sequence = readiness["boost_sequence"]
    sequence["from_delivery"]["turn_on"] = 7
    sequence["from_empty"]["turn_on"] = peak
    end = sequence["at_end"]
    end["from_delivery"] = _row(7)
    end["from_empty"] = _row(tail)
    end["four_closed_for"] = None
    readiness["lead"].update(
        fast_candidates=7,
        fast_within_budget=paired,
        within_budget=2 + paired,
        no_empty_sample=7 - paired,
    )
    if fits:
        assert (
            json.loads(check(response, 1))["observation"] == "no_closed_sequence_at_end"
        )
    else:
        assert check(response, 1) == "incomplete timing_counts"


@pytest.mark.parametrize(
    "current",
    [
        _row(0, "stale"),
        _row(5, "awaiting_close"),
        _row(3),
        _row(4, direction="turn_off"),
        {**_row(0, "mismatch"), "mismatch_field": "rpm"},
    ],
)
def test_later_sample_can_withdraw_the_observation(response, check, current):
    response["recent"]["boost"] = current
    result = json.loads(check(response, 1))
    assert result["observation"] == "recent_does_not_confirm"
    assert result["recent"] == current


@pytest.mark.parametrize(
    ("path", "value", "reason"),
    [
        ("connected", 1, "disconnected"),
        ("interrupted_by_clock", True, "clock_interruption"),
        ("interrupted_by_control", True, "control_interruption"),
        ("recent", None, "missing_recent"),
        ("recent.boost.status", "private", "status"),
        ("recent.boost.mismatch_field", "private", "field"),
        ("recent.boost.consecutive_closed_slots", 13, "recent_count"),
        ("readiness.boost_sequence.seconds", 15, "duration"),
        ("readiness.boost_sequence.from_empty.turn_off", True, "counter"),
        ("readiness.boost_sequence.from_delivery.turn_on", 4, "peak_below_end"),
        ("readiness.boost_sequence.from_empty.turn_on", 6, "peak_order"),
        ("readiness.boost_sequence.at_end.four_closed_for", None, "end_marker"),
        ("readiness.boost_sequence.at_end.from_empty", _row(6), "end_counts"),
        (
            "readiness.boost_sequence.at_end.from_empty",
            _row(4, direction="turn_off"),
            "end_counts",
        ),
        (
            "readiness.boost_sequence.at_end.from_empty.status",
            "awaiting_close",
            "end_status",
        ),
        ("readiness.boost_sequence.at_end.from_delivery.action", None, "direction"),
        (
            "readiness.boost_sequence.at_end.from_delivery.status",
            "stale",
            "closed_slots",
        ),
        ("readiness.lead.fast_within_budget", 3, "timing_counts"),
        ("readiness.lead.late_at_dispatch", 1, "timing_counts"),
        ("readiness.lead.pairs", 9.0, "counter"),
        ("timing.candidates_with_fast_processing", 4, "timing_counts"),
    ],
)
def test_contradictory_evidence(response, check, path, value, reason):
    *keys, field = path.split(".")
    obj = response
    for key in keys:
        obj = obj[key]
    obj[field] = value
    assert check(response, 1) == f"incomplete {reason}"


def test_both_end_rows_must_have_closed(response, check):
    end = response["readiness"]["boost_sequence"]["at_end"]
    for key in ("from_delivery", "from_empty"):
        end[key]["status"] = "awaiting_close"
    assert check(response, 1) == "incomplete end_marker"
    end["four_closed_for"] = None
    result = json.loads(check(response, 1))
    assert result["observation"] == "no_closed_sequence_at_end"


@pytest.mark.parametrize(
    "body",
    [
        "",
        "private",
        "null",
        "[]",
        '{"connected":true,"connected":true}',
        '{"connected":true, "private":{"value":1, "value":1}}',
        pytest.param("x" * (2**20 + 1), id="oversized"),
    ],
)
def test_invalid_input_is_private(check, body):
    assert check(body, 2) == "invalid_response"


def test_duplicate_marker_cannot_replace_a_contradictory_value(response, check):
    source = json.dumps(response).replace(
        '"four_closed_for":', '"four_closed_for": null, "four_closed_for":'
    )
    assert check(source, 2) == "invalid_response"
