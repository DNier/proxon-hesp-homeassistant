"""Verify one local T300 acquisition JSONL file and print only aggregate counts.

Ready means a closed, internally consistent archive of complete poll attempts.
Documented read failures are preserved. Cancellations mark partial captures.
Long intervals warn about sampling. The check cannot establish continuous
sampling, device identity, measurement validity or wire integrity.
Exit 0 for ready, 1 for a partial snapshot, 2 for invalid or unreadable input.
"""

import argparse
import json
from datetime import datetime
from itertools import groupby, islice, pairwise, takewhile
from operator import itemgetter
from pathlib import Path

if __package__:
    from .t300_coverage import CANDIDATE_GROUPS, analyze_coverage
    from .t300_cycles import READ_PLAN, analyze_receipts, analyze_reference_receipts
    from .t300_journal import Journal, JournalError, load_journal
else:
    from t300_coverage import CANDIDATE_GROUPS, analyze_coverage
    from t300_cycles import READ_PLAN, analyze_receipts, analyze_reference_receipts
    from t300_journal import Journal, JournalError, load_journal


def _check_candidates(journal: Journal, reasons: set[str]) -> None:
    """Reconcile complete optional attempts, including repeated register reads."""
    groups = journal.header["candidate_groups"]
    latest = {}
    identity = itemgetter("function", "address")
    d04 = (3, 25)
    control = False
    polls = groupby(journal.receipts, key=itemgetter("poll_id"))
    for index, (_, poll) in enumerate(polls):
        extra = list(islice(poll, len(READ_PLAN), None))
        # Older D04 controls read H25 before the optional groups every poll.
        # All selected groups are due on the first pass, later ones are sparse.
        if index == 0:
            control = (
                bool(extra)
                and identity(extra[0]) == d04
                and (
                    groups[:1] != ["legionella_config"]
                    or (len(extra) > 1 and identity(extra[1]) == d04)
                )
            )
        pos = 0
        if control:
            if extra and identity(extra[0]) == d04:
                pos += 1
            else:
                # The optional H25 candidate has a sparse cadence. The
                # separately observed control read belongs to every poll.
                reasons.add("incomplete_d04_control")
        for key in groups:
            _, plan = CANDIDATE_GROUPS[key]
            if pos == len(extra) or identity(extra[pos]) != plan[0]:
                if index == 0:
                    reasons.add("incomplete_candidate")
                continue
            start = pos
            for expected in plan:
                if pos == len(extra) or identity(extra[pos]) != expected:
                    reasons.add("incomplete_candidate")
                    break
                pos += 1
                # Only the two double reads abort after the first error.
                if extra[pos - 1]["error"] and key in ("clock", "legionella_elapsed"):
                    break
            latest[key] = extra[start:pos]
        if pos != len(extra):
            reasons.add("unexpected_register")

    results = journal.footer["candidate_results"]
    if results.keys() != latest.keys():
        reasons.add("candidate_summary_mismatch")
        return
    stop = datetime.fromisoformat(journal.footer["stopped_utc"])
    for key, attempt in latest.items():
        summary = results[key]
        # Independent settings keep reading after an error. The summary
        # contains only the initial successful words, unlike the journal.
        words = [
            row["words"][0]
            for row in takewhile(lambda row: row["error"] is None, attempt)
        ]
        observed = datetime.fromisoformat(summary["observed_at_utc"])
        end = datetime.fromisoformat(attempt[-1]["request_end_utc"])
        if (
            summary["raw_words"] != words
            or (summary["error"] == "candidate_read_failed")
            != (len(words) < len(attempt))
            or summary["error"] == "capture_ended_during_candidate"
            or (end - observed).total_seconds() > 1
            or (observed - stop).total_seconds() > 1
        ):
            reasons.add("candidate_summary_mismatch")


def _check_session(journal: Journal, reasons: set[str]) -> None:
    """A restart resets sequence numbers. Replacing a capture does not."""
    header, footer = journal.header, journal.footer
    previous = header["replaced_capture"]
    # The acquisition writes its header before accepting the first request.
    if journal.receipts and (
        header["started_monotonic_ns"]
        + round(header["elapsed_seconds"] * 1_000_000_000)
        > journal.receipts[0]["request_start_monotonic_ns"]
    ):
        reasons.add("header_time_mismatch")
    if (
        header["replacements"] != footer["replacements"]
        or bool(header["replacements"]) != (previous is not None)
        or (previous is None and header["first_sequence"] != 1)
        or (previous is not None and previous["records"] >= header["first_sequence"])
    ):
        reasons.add("replacement_mismatch")
    if footer["status"] in ("manual", "duration_limit") and (
        footer["record_count"] == footer["max_entries"]
        or footer["stored_json_bytes"] == footer["max_bytes"]
    ):
        # The recorder closes at the limit, including an exact fit.
        reasons.add("unreported_limit")


def _long_interval(journal: Journal) -> bool:
    """Use the cycle analyzers' 90 s horizon as a warning, not proof of loss."""
    previous = journal.header["started_monotonic_ns"]
    limit = 90_000_000_000
    for _, poll in groupby(journal.receipts, key=itemgetter("poll_id")):
        start = next(poll)["request_start_monotonic_ns"]
        if start - previous > limit:
            return True
        previous = start
    stop = (journal.footer or {}).get("stopped_monotonic_ns")
    return bool(journal.receipts and stop is not None and stop - previous > limit)


def _poll_counts(journal: Journal, reasons: set[str]) -> tuple[int, int]:
    """Keep the seven reference requests distinct from the 17 single reads."""
    header = journal.header
    if "read_strategy" in header:
        counts = analyze_reference_receipts(
            journal.receipts,
            read_strategy=header["read_strategy"],
            control_mode=header.get("control_mode"),
            integrity_blocked=journal.coverage_blocked,
        )["counts"]
        return (
            counts.get("reference_poll_group_count", 0),
            counts.get("complete_reference_poll_count", 0),
        )

    counts = analyze_receipts(journal.receipts)["counts"]
    coverage = analyze_coverage(
        journal.receipts,
        selected_groups=header["candidate_groups"],
        integrity_blocked=journal.coverage_blocked,
    )
    if coverage["unknown_selected_groups"]:
        reasons.add("unknown_candidate_group")
    if coverage["unexpected_observed"]:
        reasons.add("unexpected_register")
    if coverage["selected_but_not_attempted"]:
        reasons.add("missing_selected_registers")
    return counts.get("poll_group_count", 0), counts.get("complete_core_poll_count", 0)


def _report(journal: Journal) -> dict:
    receipts, footer = journal.receipts, journal.footer
    # Never include arbitrary strings from the file, including error names,
    # filenames, candidate groups, timestamps or the supplied stop reason.
    issues = {item["code"] for item in journal.issues}
    reasons = issues.copy()
    polls, complete = _poll_counts(journal, reasons)
    if not receipts:
        reasons.add("no_receipts")
    if polls != complete:
        reasons.add("incomplete_poll")
    gaps = sum(
        right["poll_id"] > left["poll_id"] + 1 for left, right in pairwise(receipts)
    )
    if gaps:
        reasons.add("poll_gap")
    if any(row["error"] == "cancelled" for row in receipts):
        reasons.add("cancelled_request")
    if footer:
        _check_session(journal, reasons)
        if not reasons and "read_strategy" not in journal.header:
            _check_candidates(journal, reasons)
        status = footer["status"]
        if status in ("entry_limit", "byte_limit"):
            reasons.add(status)
        elif (
            status not in ("manual", "duration_limit")
            or footer["stop_reason"] != status
        ):
            reasons.add("interrupted_stop")
        elif status == "duration_limit" and (
            footer["stopped_monotonic_ns"] is None
            or footer["stopped_monotonic_ns"] < journal.header["deadline_monotonic_ns"]
        ):
            reasons.add("premature_duration_stop")
        if footer["ignored_while_inactive"]:
            reasons.add("ignored_receipts")

    errors = sum(r["error"] is not None for r in receipts)
    warnings = ["recorded_errors"] if errors else []
    if _long_interval(journal):
        warnings.append("long_poll_interval")
    if not footer:
        state = "open_or_interrupted"
    elif reasons:
        state = "partial"
    else:
        state = "complete_with_errors" if errors else "complete"
    return {
        "ready": not reasons,
        "readable": True,
        "status": state,
        "reasons": sorted(reasons),
        "warnings": warnings,
        "integrity_issues": sorted(issues),
        "footer_present": footer is not None,
        "plan": "blocks" if "read_strategy" in journal.header else "single_registers",
        "receipts": len(receipts),
        "returned_words": sum(len(r["words"] or ()) for r in receipts),
        "error_receipts": errors,
        "missing_responses": sum(r["words"] is None for r in receipts),
        "complete_polls": complete,
        "partial_polls": polls - complete,
        "poll_gaps": gaps,
    }


def verify(path: Path) -> dict:
    """Validate a bounded read-only snapshot, without exporting private evidence."""
    try:
        return _report(load_journal(path))
    except JournalError as error:
        status, code = "invalid", error.code
    except OSError:
        status, code = "unreadable", "file_error"
    except OverflowError:
        status, code = "invalid", "numeric_overflow"
    except ValueError:
        status, code = "invalid", "invalid_data"
    return {
        "ready": False,
        "readable": False,
        "status": status,
        "reasons": [code],
        "warnings": [],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.verify_t300_archive", description=__doc__
    )
    parser.add_argument("archive", type=Path, help="One local T300 JSONL file")
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error("Expected one T300 archive")
    report = verify(args.archive)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ready"] else 1 if report["readable"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
