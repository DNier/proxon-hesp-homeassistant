"""Offline cycles require complete, current, ordered register observations."""

import ast
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tools.t300_cycles import READ_PLAN, analyze_receipts

BASE = datetime(2026, 1, 1, tzinfo=UTC)
NS = 1_000_000_000


class Journal:
    def __init__(self):
        self.rows = []
        self.sequence = 0

    def receipt(self, poll_id, seconds, function, address, word, **changes):
        self.sequence += 1
        start = int(seconds * NS)
        row = {
            "kind": "receipt",
            "capture_id": "capture-a",
            "sequence": self.sequence,
            "poll_id": poll_id,
            "function": function,
            "address": address,
            "count": 1,
            "words": [word],
            "error": None,
            "backend_validated_response": True,
            "request_start_utc": (BASE + timedelta(seconds=seconds)).isoformat(),
            "request_end_utc": (BASE + timedelta(seconds=seconds + 0.01)).isoformat(),
            "request_start_monotonic_ns": start,
            "request_end_monotonic_ns": start + 10_000_000,
            "duration_ns": 10_000_000,
            "clock_discontinuity": False,
            "overlaps_previous_request": False,
            "started_before_capture": False,
            **changes,
        }
        self.rows.append(row)
        return row

    def poll(self, poll_id, seconds, on, *, overrides=None, candidates=()):
        overrides = overrides or {}
        rows = []
        for index, (function, address, key, kind) in enumerate(READ_PLAN):
            word = {
                "software": 38,
                "temperature": 1440,
                "target": 480,
                "percent": 35,
                "flag": 0,
            }[kind]
            if key == "compressor_relay":
                word = int(on)
            rows.append(
                self.receipt(
                    poll_id,
                    seconds + index * 0.02,
                    function,
                    address,
                    overrides.get(key, word),
                )
            )
        for index, (function, address, word) in enumerate(candidates, len(READ_PLAN)):
            rows.append(
                self.receipt(poll_id, seconds + index * 0.02, function, address, word)
            )
        return rows


def result(states, *, interval=30):
    journal = Journal()
    for index, on in enumerate(states):
        journal.poll(index + 1, index * interval, on)
    return journal, analyze_receipts(iter(journal.rows))


def test_read_plan_is_exactly_the_current_runtime_plan_without_importing_ha():
    tree = ast.parse(
        (
            Path(__file__).parents[1] / "custom_components/proxon_hesp/t300.py"
        ).read_text()
    )
    assignment = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "READ_PLAN" for t in node.targets)
    )
    assert ast.literal_eval(assignment.value) == READ_PLAN


def test_two_complete_cycles_have_actual_register_brackets_and_duration_bounds():
    journal, report = result([False, True, True, False, False, True, False])
    assert report["complete_cycle_count"] == 2
    assert report["counts"]["valid_core_poll_count"] == 7
    assert report["valid_core_poll_ratio"] == 1
    assert report["coverage_issues"] == {}
    assert len(report["continuous_windows"]) == 1
    assert report["continuous_windows"][0]["complete_cycle_count"] == 2
    cycle = report["cycles"][0]
    # Compressor is the tenth request, not the header or poll boundary.
    assert cycle["onset"]["earliest_monotonic_ns"] == 180_000_000
    assert cycle["onset"]["latest_monotonic_ns"] == 30 * NS + 190_000_000
    assert cycle["offset"]["earliest_monotonic_ns"] == 60 * NS + 180_000_000
    assert cycle["offset"]["latest_monotonic_ns"] == 90 * NS + 190_000_000
    assert cycle["duration_min_seconds"] == pytest.approx(29.99)
    assert cycle["duration_max_seconds"] == pytest.approx(90.01)
    assert cycle["onset"]["before"]["sequence"] == 10
    assert report["observed_core_span_seconds"] == pytest.approx(179.67)
    assert (
        report["observation_end_monotonic_ns"]
        == journal.rows[-1]["request_end_monotonic_ns"]
    )
    assert report["decoder_statistics"]["tank_bottom"] == {
        "count": 7,
        "min": 44.0,
        "max": 44.0,
        "invalid_count": 0,
        "sentinel_count": 0,
    }
    assert report["reported_flags"]["compressor_relay"]["transition_count"] == 4
    assert not report["reference_span_24h_and_two_cycles"]
    json.dumps(report, allow_nan=False)


def test_unknown_start_and_open_end_are_not_complete_cycles():
    _, report = result([True, True, False, False, True, True])
    assert report["complete_cycle_count"] == 0
    assert report["counts"]["incomplete_on_run_count"] == 2


def test_r4_r6_context_does_not_turn_compressor_runs_into_charge_cycles():
    journal = Journal()
    for index, on in enumerate([False, True, True, False, True, False]):
        journal.poll(
            index + 1,
            index * 30,
            on,
            overrides={
                "heat_rod_relay": int(index == 1),
                "defrost_relay": int(index in (2, 3)),
            },
        )
    report = analyze_receipts(journal.rows)
    assert report["complete_cycle_count"] == 2
    assert report["cycles"][0]["classification"] == (
        "reported_compressor_run_charge_cycle_unverified"
    )
    assert report["cycles"][0]["reported_core_poll_context"] == {
        "on_core_poll_count": 2,
        "heat_rod_on_core_poll_count": 1,
        "defrost_on_core_poll_count": 1,
    }
    assert report["cycles"][0]["ending_core_poll_context"]["defrost_relay"]


def test_continuous_24h_threshold_uses_observations_and_same_epoch_runs():
    # Stream individual polls; the analyzer need not retain the 49k receipts.
    def rows():
        for index in range(2882):
            journal = Journal()
            journal.sequence = index * 17
            yield from journal.poll(index + 1, index * 30, index in (1, 3))

    report = analyze_receipts(rows())
    assert report["longest_continuous_core_window_seconds"] > 86400
    assert report["complete_cycle_count"] == 2
    assert report["reference_span_24h_and_two_cycles"]
    assert report["continuous_24h_and_two_cycles"]


def test_beginning_and_end_core_fragments_cannot_supply_a_cycle_endpoint():
    journal, _ = result([False, True, False])
    rows = journal.rows[5:-2]
    report = analyze_receipts(rows)
    assert report["counts"]["start_fragment_count"] == 1
    assert report["counts"]["end_fragment_count"] == 1
    assert report["counts"]["valid_core_poll_count"] == 1
    assert report["complete_cycle_count"] == 0


def test_candidates_after_core_do_not_become_core_or_relay_observations():
    journal = Journal()
    for index, on in enumerate([False, True, False]):
        journal.poll(
            index + 1, index * 30, on, candidates=((3, 25, 1), (3, 200, 8), (3, 200, 8))
        )
    # An additional candidate failure does not invalidate the preceding core.
    journal.rows[19]["error"] = "ModbusTimeoutError"
    journal.rows[19]["words"] = None
    report = analyze_receipts(journal.rows)
    assert report["counts"]["core_receipt_count"] == 51
    assert report["counts"]["candidate_receipt_count"] == 9
    assert report["counts"]["valid_core_poll_count"] == 3
    assert report["complete_cycle_count"] == 1
    assert report["coverage_issues"] == {"candidate_read_error": 1}
    assert report["decoder_statistics"]["auxiliary_pump_relay"]["max"] is False


@pytest.mark.parametrize(
    "defect", ["sequence", "poll_id", "overlap", "utc", "clock_flag", "gap"]
)
def test_discontinuities_interrupt_the_cycle_proof(defect):
    journal, _ = result([False, True, False])
    if defect == "sequence":
        for row in journal.rows[17:]:
            row["sequence"] += 1
    elif defect == "poll_id":
        for row in journal.rows[17:]:
            row["poll_id"] += 1
    elif defect == "overlap":
        journal.rows[17]["overlaps_previous_request"] = True
    elif defect == "clock_flag":
        journal.rows[17]["clock_discontinuity"] = True
    elif defect == "utc":
        for row in journal.rows[17:]:
            for key in ("request_start_utc", "request_end_utc"):
                row[key] = (
                    datetime.fromisoformat(row[key]) + timedelta(hours=1)
                ).isoformat()
    else:
        for row in journal.rows[17:]:
            for key in ("request_start_monotonic_ns", "request_end_monotonic_ns"):
                row[key] += 100 * NS
            for key in ("request_start_utc", "request_end_utc"):
                row[key] = (
                    datetime.fromisoformat(row[key]) + timedelta(seconds=100)
                ).isoformat()
    report = analyze_receipts(journal.rows)
    assert report["complete_cycle_count"] == 0
    assert report["coverage_issues"]


@pytest.mark.parametrize(
    "key,word",
    [
        ("tank_bottom", 0xFFFF),
        ("target_temperature", 0xFFFE),
        ("compressor_relay", 2),
        ("fan_percent", 101),
        ("tank_middle", 499),
        ("software", 37),
    ],
)
def test_sentinels_firmware_and_implausible_values_never_forward_fill(key, word):
    journal = Journal()
    for index, on in enumerate([False, True, True, False]):
        journal.poll(
            index + 1, index * 30, on, overrides={key: word} if index == 2 else {}
        )
    report = analyze_receipts(journal.rows)
    assert report["complete_cycle_count"] == 0
    assert report["counts"]["valid_core_poll_count"] == 3
    assert report["valid_core_poll_ratio"] == 0.75
    assert report["decoder_statistics"][key]["invalid_count"] == 1


def test_failed_read_aborts_core_and_unsupported_software_alone_is_counted():
    journal = Journal()
    journal.poll(1, 0, False)
    journal.receipt(2, 30, 4, 81, 37)
    journal.poll(3, 60, True)
    journal.receipt(4, 90, 4, 81, 0, words=None, error="ModbusTimeoutError")
    journal.poll(5, 120, False)
    report = analyze_receipts(journal.rows)
    assert report["coverage_issues"]["unsupported_firmware"] == 1
    assert report["coverage_issues"]["core_read_error"] == 1
    assert report["counts"]["invalid_core_poll_count"] == 2
    assert report["complete_cycle_count"] == 0


@pytest.mark.parametrize(
    "mode", ["extra_core", "same_sequence", "wrong_order", "candidate_interleaved"]
)
def test_duplicate_or_misordered_requests_do_not_fake_complete_polls(mode):
    journal, _ = result([False, True, False])
    rows = journal.rows
    if mode == "extra_core":
        extra = deepcopy(rows[26])
        rows.insert(27, extra)
        for sequence, row in enumerate(rows, 1):
            row["sequence"] = sequence
    elif mode == "same_sequence":
        rows[26]["sequence"] = rows[25]["sequence"]
    elif mode == "wrong_order":
        rows[25]["function"], rows[26]["function"] = (
            rows[26]["function"],
            rows[25]["function"],
        )
        rows[25]["address"], rows[26]["address"] = (
            rows[26]["address"],
            rows[25]["address"],
        )
    else:
        rows[26]["function"] = 3
        rows[26]["address"] = 25
    report = analyze_receipts(rows)
    assert report["complete_cycle_count"] == 0
    assert report["counts"]["valid_core_poll_count"] == 2


def test_capture_or_monotonic_epoch_changes_cannot_join_cycles_or_duration():
    journal, _ = result([False, True, False])
    for row in journal.rows[34:]:
        row["capture_id"] = "capture-b"
        row["sequence"] -= 34
        row["poll_id"] = 1
        row["request_start_monotonic_ns"] -= 60 * NS
        row["request_end_monotonic_ns"] -= 60 * NS
    report = analyze_receipts(journal.rows)
    assert report["complete_cycle_count"] == 0
    assert report["integrity"]["capture_count"] == 2
    assert len(report["reference_windows"]) == 2
    assert report["observed_core_span_seconds"] == pytest.approx(29.67)


def test_24_hour_span_with_gap_preserves_two_independently_proven_cycles():
    journal = Journal()
    for index, on in enumerate([False, True, False, False, True, False]):
        journal.poll(index + 1, index * 30, on)
    journal.poll(7, 86430, False)
    report = analyze_receipts(journal.rows)
    assert report["complete_cycle_count"] == 2
    assert report["reference_span_24h_and_two_cycles"]
    assert not report["continuous_24h_and_two_cycles"]
    assert report["observed_core_span_seconds"] == pytest.approx(86429.67)
    assert report["max_inter_poll_gap_seconds"] == pytest.approx(86280.01)
    assert report["coverage_issues"]["inter_poll_gap"] == 1
    assert report["continuous_windows"][0]["complete_cycle_count"] == 2


def test_a_header_cannot_claim_24_hours_and_empty_receipts_remain_empty():
    with pytest.raises(ValueError, match="expected_receipt"):
        analyze_receipts([{"kind": "session_start", "elapsed_seconds": 86400}])
    report = analyze_receipts(iter(()))
    assert report["observed_core_span_seconds"] == 0
    assert report["complete_cycle_count"] == 0
    assert report["observation_start_monotonic_ns"] is None
    assert not report["reference_span_24h_and_two_cycles"]
    json.dumps(report, allow_nan=False)


def test_core_poll_spanning_more_than_gap_limit_is_not_a_valid_point():
    journal = Journal()
    rows = journal.poll(1, 0, False)
    for row in rows[1:]:
        for key in ("request_start_monotonic_ns", "request_end_monotonic_ns"):
            row[key] += 100 * NS
        for key in ("request_start_utc", "request_end_utc"):
            row[key] = (
                datetime.fromisoformat(row[key]) + timedelta(seconds=100)
            ).isoformat()
    report = analyze_receipts(rows)
    assert report["counts"]["invalid_core_poll_count"] == 1
    assert report["coverage_issues"]["core_poll_duration_exceeds_max_gap"] == 1


def test_shifted_relay_request_exceeds_gap_limit_despite_close_core_starts():
    journal, _ = result([False, True, False], interval=80)
    # One 20-second API operation shifts R2 inside the second <90-second poll.
    second = journal.rows[17:34]
    second[1]["request_end_monotonic_ns"] += 20 * NS
    second[1]["request_end_utc"] = (
        datetime.fromisoformat(second[1]["request_end_utc"]) + timedelta(seconds=20)
    ).isoformat()
    for row in second[2:]:
        for key in ("request_start_monotonic_ns", "request_end_monotonic_ns"):
            row[key] += 20 * NS
        for key in ("request_start_utc", "request_end_utc"):
            row[key] = (
                datetime.fromisoformat(row[key]) + timedelta(seconds=20)
            ).isoformat()
    report = analyze_receipts(journal.rows)
    assert report["counts"]["valid_core_poll_count"] == 3
    assert report["max_core_start_gap_seconds"] == 80
    assert report["max_register_observation_gap_seconds"] == pytest.approx(100.01)
    assert report["coverage_issues"]["inter_poll_gap"] == 1
    assert report["complete_cycle_count"] == 0
    # There is no bridged off->on transition over the >90-second R2 bracket.
    assert report["reported_flags"]["compressor_relay"]["transition_count"] == 1


def test_gap_limit_is_configurable_and_detail_lists_are_bounded():
    journal, _ = result([False, True, False], interval=100)
    assert analyze_receipts(journal.rows)["complete_cycle_count"] == 0
    assert (
        analyze_receipts(journal.rows, max_gap_seconds=110)["complete_cycle_count"] == 1
    )
    many = Journal()
    for index in range(405):
        many.poll(index + 1, index * 30, bool(index % 2))
    report = analyze_receipts(many.rows)
    assert report["complete_cycle_count"] == 202
    assert len(report["cycles"]) == 100
    assert len(report["reported_flags"]["compressor_relay"]["transitions"]) == 100
    assert report["details_truncated"]["cycles"]
    assert report["details_truncated"]["flag_transitions"]["compressor_relay"]


@pytest.mark.parametrize("maximum", [0, -1, True, float("nan"), float("inf"), "90"])
def test_invalid_gap_limit_is_rejected(maximum):
    with pytest.raises(ValueError, match="invalid_max_gap_seconds"):
        analyze_receipts([], max_gap_seconds=maximum)
