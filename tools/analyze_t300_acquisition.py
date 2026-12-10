"""Analyze one saved T300 register journal without importing HA or using a bus.

Exit zero means a report was produced, not that the thread goal or physical
device validation is complete. Input files are never altered. An output path
must be new; reports may contain private installation observations.
"""

import argparse
import json
import math
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from .t300_coverage import analyze_coverage
    from .t300_cycles import analyze_receipts, analyze_reference_receipts
    from .t300_journal import REFERENCE_READ_STRATEGY, JournalError, load_journal
else:
    from t300_coverage import analyze_coverage
    from t300_cycles import analyze_receipts, analyze_reference_receipts
    from t300_journal import REFERENCE_READ_STRATEGY, JournalError, load_journal

REQUIRED_SPAN_SECONDS = 24 * 60 * 60
REQUIRED_CYCLES = 2


def build_report(path: Path, *, max_gap_seconds: float = 90) -> dict:
    """Keep evidence integrity, temporal coverage and device claims separate."""
    journal = load_journal(path)
    reference = journal.header.get("read_strategy") == REFERENCE_READ_STRATEGY
    if reference:
        observations = analyze_reference_receipts(
            journal.receipts,
            max_gap_seconds=max_gap_seconds,
            integrity_blocked=journal.coverage_blocked,
        )
        register_coverage = observations.pop("register_coverage")
    else:
        observations = analyze_receipts(
            journal.receipts, max_gap_seconds=max_gap_seconds
        )
        register_coverage = analyze_coverage(
            journal.receipts,
            selected_groups=journal.header.get("candidate_groups", []),
            integrity_blocked=journal.coverage_blocked,
        )
    span = observations["observed_core_span_seconds"]
    cycle_count = observations["complete_cycle_count"]
    journal_consistent = not journal.coverage_blocked
    span_met = span >= REQUIRED_SPAN_SECONDS
    cycles_met = cycle_count >= REQUIRED_CYCLES
    same_reference_met = observations["reference_span_24h_and_two_cycles"]
    minimums_met = journal_consistent and same_reference_met
    header = journal.header
    footer = journal.footer
    return {
        "analysis_format_version": 1,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source": {
            **({"read_strategy": REFERENCE_READ_STRATEGY} if reference else {}),
            "file": path.name,
            "sha256": journal.source_sha256,
            "size_bytes": journal.source_size_bytes,
            "capture_id": header["capture_id"],
            "profile": header["profile"],
            "unit_id": header["unit_id"],
        },
        "evidence_boundary": {
            "format": "raw_register_words",
            "validation": "backend_validated_response",
            "wire_frames_available": False,
            "timestamp_semantics": (
                "Host API invocation intervals, including backend pacing and "
                "possible internal retries; not exact frame reception times."
            ),
            "sha256_semantics": (
                "Identifies the analyzed file snapshot; does not authenticate "
                "the physical device or prove absence of external intervention."
            ),
            "cycle_semantics": (
                "Cycle inference is not performed for the reference request profile."
                if reference
                else "Reported compressor relay off/on/off with bounded transition "
                "intervals; not proof of heat output or hygiene completion. "
                "Defrost interruptions can split one charge into several runs."
            ),
        },
        "journal": {
            "footer_present": footer is not None,
            "issues": journal.issues,
            "coverage_blocked": journal.coverage_blocked,
            "declared_start_utc": header["started_utc"],
            "declared_stop_utc": footer["stopped_utc"] if footer else None,
            "requested_duration_seconds": header["duration_seconds"],
            "status": footer["status"] if footer else "snapshot_without_footer",
            "stop_reason": footer["stop_reason"] if footer else None,
        },
        "observations": observations,
        "register_coverage": register_coverage,
        "reference_window": {
            **({"analysis_performed": False} if reference else {}),
            "required_observed_span_seconds": REQUIRED_SPAN_SECONDS,
            "required_reported_cycles": REQUIRED_CYCLES,
            "journal_consistent": journal_consistent,
            "observed_span_met": span_met,
            "reported_cycles_met": cycles_met,
            "same_reference_span_and_cycles_met": same_reference_met,
            "observation_minimums_met": minimums_met,
            "natural_cycles_verified": None,
            "charge_cycle_classification_verified": None,
            "device_display_mapping_verified": None,
            "acceptance": (
                "not_evaluated_for_reference_request_profile"
                if reference
                else "requires_provenance_and_quality_review"
                if minimums_met
                else "insufficient_observations_or_journal_integrity"
            ),
            "interpretation": (
                "The reference profile reports block requests and raw-word coverage. "
                "It does not reuse the legacy cycle or 24-hour acceptance model."
                if reference
                else "The observed span may contain gaps, which remain in the "
                "quality report. Each counted cycle needs its own continuous "
                "valid evidence. A 24-hour span and two reported cycles do "
                "not by themselves establish representative coverage, natural "
                "operation, display mappings, or completion of the goal."
            ),
        },
    }


def _gap(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("gap must be a finite number") from error
    if not math.isfinite(seconds) or not 1 <= seconds <= 300:
        raise argparse.ArgumentTypeError("gap must be between 1 and 300 seconds")
    return seconds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path, help="One saved T300 JSONL journal")
    parser.add_argument(
        "--max-gap-seconds",
        type=_gap,
        default=90.0,
        help="Maximum gap between core polls within one cycle (default: 90)",
    )
    parser.add_argument(
        "--output", type=Path, help="Create a new private JSON report; never overwrite"
    )
    args = parser.parse_args(argv)
    try:
        report = build_report(args.journal, max_gap_seconds=args.max_gap_seconds)
        raw = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if args.output is None:
            sys.stdout.write(raw)
        else:
            descriptor = os.open(
                args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
    except (JournalError, OSError, ValueError) as error:
        # Do not echo malformed source lines, arbitrary exception messages,
        # or private raw words into a terminal error report.
        details = {"error": "t300_analysis_failed", "type": type(error).__name__}
        if isinstance(error, JournalError):
            details.update(code=error.code, line=error.line)
        sys.stderr.write(json.dumps(details) + "\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
