"""Offline register coverage follows receipt identities, never group prefixes."""

import asyncio
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.proxon_hesp.t300 import READ_PLAN
from custom_components.proxon_hesp.t300_acquisition import CANDIDATES, T300Acquisition
from tools.t300_coverage import (
    CANDIDATE_GROUPS,
    CORE_IDENTITIES,
    EXPECTED66,
    analyze_coverage,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)
LEGACY_GROUPS = tuple(CANDIDATE_GROUPS)[:8]


def receipt(function=3, address=6, *, seconds=0, **changes):
    return {
        "capture_id": "synthetic-capture",
        "function": function,
        "address": address,
        "count": 1,
        "words": [1],
        "error": None,
        "backend_validated_response": True,
        "request_start_utc": (BASE + timedelta(seconds=seconds)).isoformat(),
        "request_end_utc": (BASE + timedelta(seconds=seconds + 0.01)).isoformat(),
        "request_start_monotonic_ns": int(seconds * 1_000_000_000),
        "request_end_monotonic_ns": int(seconds * 1_000_000_000) + 10_000_000,
        **changes,
    }


def register(report, function, address):
    return next(
        row
        for row in report["registers"]
        if (row["function"], row["address"]) == (function, address)
    )


def pairs(rows):
    return {(row["function"], row["address"]) for row in rows}


def test_pinned_66_identity_and_group_mirror_matches_real_runtime():
    # HA imports belong only to this harness, never the standalone analyzer.
    assert CANDIDATE_GROUPS == CANDIDATES
    core = {(function, address) for function, address, _, _ in READ_PLAN}
    candidates = {pair for _interval, reads in CANDIDATES.values() for pair in reads}
    assert CORE_IDENTITIES == core
    assert len(EXPECTED66) == 66
    assert sum(function == 3 for function, _address in EXPECTED66) == 43
    assert sum(function == 4 for function, _address in EXPECTED66) == 23
    assert EXPECTED66 == core | candidates
    assert len(core) == 17 and len(candidates - core) == 49
    assert (3, 32) not in EXPECTED66 and (4, 49) not in EXPECTED66


def test_all_legacy_groups_describe_32_selected_and_34_unselected_not_successes():
    report = analyze_coverage([], selected_groups=LEGACY_GROUPS)
    assert report["counts"]["selected_identities"] == 32
    assert report["counts"]["unselected"] == 34
    assert report["counts"]["attempted_source_identities"] == 0
    assert report["counts"]["selected_but_not_attempted"] == 32
    assert len(report["registers"]) == 66
    assert all(row["max_gap_seconds"] is None for row in report["registers"])


def test_full_selection_cannot_turn_unattempted_or_failed_fields_into_observations():
    report = analyze_coverage(
        [
            receipt(
                address=3, words=None, backend_validated_response=False, error="Timeout"
            ),
            receipt(address=6, seconds=1),
        ],
        selected_groups=list(CANDIDATE_GROUPS),
    )
    assert report["counts"]["selected_identities"] == 66
    assert report["counts"]["attempted_source_identities"] == 2
    assert report["counts"]["backend_successful_source_identities"] == 1
    assert len(report["selected_but_not_attempted"]) == 64
    assert (3, 3) not in pairs(report["selected_but_not_attempted"])
    assert (3, 3) in pairs(report["selected_without_non_sentinel_success"])
    assert (3, 9) in pairs(report["selected_but_not_attempted"])
    assert register(report, 3, 3)["error"] == 1
    assert register(report, 3, 6)["backend_success"] == 1


def test_sentinels_and_interpretation_errors_are_separate_from_backend_validation():
    rows = [
        receipt(words=[65535]),
        receipt(seconds=30, words=[65534]),
        receipt(seconds=60, words=[7], error="interpretation_unconfirmed"),
        receipt(seconds=90, words=[2]),
    ]
    original = json.dumps(rows)
    report = analyze_coverage(iter(rows), selected_groups=["d_settings"])
    stat = register(report, 3, 6)
    assert stat["attempted"] == stat["backend_validated_responses"] == 4
    assert stat["backend_success"] == 3
    assert stat["error"] == 1 and stat["sentinel"] == 2
    assert stat["non_sentinel_success"] == 1
    assert stat["first_request_start_utc"] == rows[0]["request_start_utc"]
    assert stat["last_request_end_utc"] == rows[-1]["request_end_utc"]
    assert stat["max_gap_seconds"] == 30
    assert json.dumps(rows) == original


def test_unselected_source_identity_observed_by_another_read_is_still_counted():
    report = analyze_coverage([receipt(address=25)], selected_groups=[])
    assert report["counts"]["selected_identities"] == 17
    assert report["counts"]["attempted_source_identities"] == 1
    assert pairs(report["observed_unselected"]) == {(3, 25)}
    assert (3, 25) in pairs(report["unselected"])
    assert report["unexpected_observed"] == []
    assert register(report, 3, 25)["backend_success"] == 1
    assert register(report, 3, 25)["selected"] is False


def test_unknown_observed_identity_is_not_borrowed_from_a_known_namespace():
    report = analyze_coverage([receipt(address=865)], selected_groups=[])
    assert pairs(report["unexpected_observed"]) == {(3, 865)}
    assert report["counts"]["attempted_source_identities"] == 0
    assert register(report, 3, 865)["in_source_expectation"] is False
    assert register(report, 4, 65)["attempted"] == 0


def test_utc_steps_do_not_replace_monotonic_gaps_and_epochs_never_join():
    rows = [
        receipt(seconds=100),
        receipt(seconds=130, request_start_utc=BASE.isoformat()),
        receipt(seconds=5, capture_id="new-capture"),
        receipt(seconds=4, capture_id="new-capture"),
        receipt(seconds=14, capture_id="new-capture"),
    ]
    stat = register(analyze_coverage(rows, selected_groups=["d_settings"]), 3, 6)
    assert stat["max_gap_seconds"] == 30
    assert stat["time_axis_breaks"] == 2
    assert stat["attempted"] == 5


def test_unknown_selection_and_incomplete_journal_preserve_observation_counts():
    report = analyze_coverage(
        [receipt()], selected_groups=["future_group"], integrity_blocked=True
    )
    assert report["unknown_selected_groups"] == ["future_group"]
    assert report["selection_mapping_complete"] is False
    assert report["journal_integrity_blocked"] is True
    assert report["counts"]["backend_successful_source_identities"] == 1
    assert report["scope"] == "raw_register_receipt_observations_only"
    assert "physical" in report["semantics"]["validation"]


def test_clock_repeats_are_receipts_and_same_address_different_fc_stays_separate():
    rows = [
        receipt(function=function, address=address, seconds=index / 10)
        for index, (function, address) in enumerate(CANDIDATE_GROUPS["clock"][1])
    ]
    rows += [receipt(3, 25, seconds=3), receipt(4, 25, seconds=4)]
    report = analyze_coverage(rows, selected_groups=["clock", "legionella_config"])
    assert report["counts"]["receipt_count"] == 16
    assert report["counts"]["attempted_source_identities"] == 9
    assert register(report, 3, 200)["attempted"] == 2
    assert register(report, 3, 200)["max_gap_seconds"] == 0.7
    assert register(report, 3, 25)["core"] is False
    assert register(report, 4, 25)["core"] is True


@pytest.mark.parametrize("selection", [[[]], ["clock", "clock"], "clock", ["x" * 65]])
def test_invalid_selections_fail_with_value_error(selection):
    with pytest.raises(ValueError, match="invalid_coverage_selection"):
        analyze_coverage([], selected_groups=selection)


@pytest.mark.parametrize(
    "changes",
    [
        {"function": True},
        {"address": -1},
        {"words": [True]},
        {"words": [], "backend_validated_response": True},
        {"words": None, "backend_validated_response": True},
        {"request_start_monotonic_ns": -1},
        {"request_end_utc": "not-a-date"},
    ],
)
def test_invalid_receipt_values_are_not_counted_as_backend_success(changes):
    with pytest.raises(ValueError):
        analyze_coverage([receipt(**changes)], selected_groups=[])


async def test_real_writer_and_stdlib_cli_report_actual_address_after_error(
    hass, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    acquisition = T300Acquisition(hass)
    summary = await acquisition.start(60, ["d_settings"])
    for address, words, error in (
        (3, None, "ModbusTimeoutError"),
        (6, [1], None),
        (9, [65535], None),
        (25, [0], None),
    ):
        started_utc, started_ns = datetime.now(UTC), time.monotonic_ns()
        acquisition.recorder.record(
            function=3,
            address=address,
            words=words,
            error=error,
            poll_id=1,
            request_start_utc=started_utc,
            request_end_utc=datetime.now(UTC),
            request_start_monotonic_ns=started_ns,
            request_end_monotonic_ns=time.monotonic_ns(),
        )
    # A group's flattened result has no positions after its first error. Actual
    # receipts still identify the successful later fields independently.
    acquisition.candidate_result("d_settings", [], "candidate_read_failed")
    await acquisition.stop()
    path = tmp_path / "proxon_hesp" / summary["journal_file"]
    original = path.read_bytes()
    script = Path(__file__).parents[1] / "tools/analyze_t300_acquisition.py"
    proc = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-S", str(script), str(path)],
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    coverage = report["register_coverage"]
    assert report["source"]["sha256"] == hashlib.sha256(original).hexdigest()
    assert coverage["journal_integrity_blocked"] is False
    assert register(coverage, 3, 3)["error"] == 1
    assert register(coverage, 3, 6)["backend_success"] == 1
    assert register(coverage, 3, 9)["sentinel"] == 1
    assert register(coverage, 3, 9)["backend_success"] == 1
    assert register(coverage, 3, 9)["non_sentinel_success"] == 0
    assert pairs(coverage["observed_unselected"]) == {(3, 25)}
    assert (3, 10) in pairs(coverage["selected_but_not_attempted"])
    assert path.read_bytes() == original
