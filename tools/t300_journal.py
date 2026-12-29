"""Read bounded T300 register-receipt journals offline, without HA dependencies.

A SHA-256 identifies the bytes read; it does not authenticate a device. Issues
permit partial analysis but block coverage claims. Backend-validated register
words are not an original RTU frame or an independently verified CRC trace.
Only the regular file's size at open is read, even if its owner appends later.
"""

import hashlib
import json
import math
import os
import re
import stat
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_RECEIPTS = 100_000
MAX_LINES = MAX_RECEIPTS + 3
MAX_ISSUES = 1000
MAX_INTEGER = (1 << 63) - 1
MAX_STORED_BYTES = 64 * 1024 * 1024
# Mirror of the explicit runtime reference allowlist; kept independent of HA.
REFERENCE_READ_STRATEGY = "esphome_reference_2026_5"
REFERENCE_CONTROL_MODES = {
    "esphome_reference_d04": "d04",
    "esphome_reference_menu_b": "h0",
    "esphome_reference_combined": "combined",
    "esphome_reference_clock": "h201",
}
REFERENCE_RANGES = (
    (3, 0, 4),
    (3, 9, 2),
    (3, 25, 1),
    (4, 11, 6),
    (4, 23, 6),
    (4, 38, 1),
    (4, 59, 2),
)
_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)\Z")
_FIXED = {
    "format_version": 1,
    "format": "raw_register_words",
    "validation": "backend_validated_response",
    "wire_frames_available": False,
    "address_basis": 0,
    "profile": "t300_v38_modbus",
    "source": "existing_ha_t300_owner",
    "duration_enforcement": "on_record_status_or_export",
    "stop_timestamp_semantics": "stop_observation",
    "byte_budget_scope": "retained_utf8_json_records_including_lf",
    "sequence_scope": "instance; resets after restart; capture_id changes",
    "max_duration_seconds": 172800,
}
_SUMMARY_KEYS = set(_FIXED) | set(
    "kind capture_id status active started_utc stopped_utc started_monotonic_ns "
    "stopped_monotonic_ns deadline_monotonic_ns duration_seconds elapsed_seconds "
    "record_count attempted_records rejected_records ignored_while_inactive "
    "error_records clock_discontinuities overlapping_requests stored_json_bytes "
    "max_entries max_bytes truncated sampling overwritten_records first_sequence "
    "last_sequence replacements replaced_capture unit_id candidate_groups "
    "candidate_results journal_file journal_last_sequence journal_error "
    "stop_reason".split()
)
_RECEIPT_KEYS = set(
    "kind capture_id sequence poll_id function address count words error "
    "backend_validated_response request_start_utc request_end_utc "
    "request_start_monotonic_ns request_end_monotonic_ns duration_ns "
    "utc_minus_monotonic_duration_ns clock_discontinuity "
    "overlaps_previous_request started_before_capture".split()
)
_COUNTERS = (
    "record_count",
    "attempted_records",
    "rejected_records",
    "ignored_while_inactive",
    "error_records",
    "clock_discontinuities",
    "overlapping_requests",
    "stored_json_bytes",
    "last_sequence",
    "replacements",
    "journal_last_sequence",
    "overwritten_records",
)


class JournalError(ValueError):
    """The input cannot be interpreted safely as the supported journal format."""

    def __init__(self, code: str, line: int | None = None):
        self.code, self.line = code, line
        super().__init__(f"{code} (line {line})" if line is not None else code)


@dataclass(slots=True)
class Journal:
    header: dict
    receipts: list[dict]
    footer: dict | None
    issues: list[dict]
    source_sha256: str
    source_size_bytes: int

    @property
    def coverage_blocked(self) -> bool:
        """Parsing success alone never establishes complete acquisition coverage."""
        return bool(self.issues) or self.footer is None


def _integer(value, line, *, minimum=0, maximum=MAX_INTEGER):
    if type(value) is not int or not minimum <= value <= maximum:
        raise JournalError("invalid_integer", line)
    return value


def _boolean(value, line):
    if type(value) is not bool:
        raise JournalError("invalid_boolean", line)


def _uuid(value, line):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise JournalError("invalid_capture_id", line)
    if uuid.UUID(value).version != 4:
        raise JournalError("invalid_capture_id", line)


def _utc(value, line):
    if not isinstance(value, str) or not _STAMP.fullmatch(value):
        raise JournalError("invalid_utc_timestamp", line)
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError as error:
        raise JournalError("invalid_utc_timestamp", line) from error
    if stamp.utcoffset() != timedelta(0):
        raise JournalError("invalid_utc_timestamp", line)
    return stamp


def _ns(delta):
    return (
        (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    ) * 1000


def _code(value, line, *, nullable=True):
    if value is None and nullable:
        return
    if not isinstance(value, str) or not _CODE.fullmatch(value):
        raise JournalError("invalid_error_or_name", line)


def _words(value, line, *, nullable=True, maximum=1):
    if value is None and nullable:
        return
    if not isinstance(value, list) or len(value) > maximum:
        raise JournalError("invalid_register_words", line)
    for word in value:
        _integer(word, line, maximum=65535)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _finite(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite_number")
    return result


def _constant(_value):
    raise ValueError("nonfinite_number")


def _decode(raw, line):
    try:
        row = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_float=_finite,
            parse_constant=_constant,
        )
    except (ValueError, UnicodeError, RecursionError) as error:
        raise JournalError("invalid_json", line) from error
    if type(row) is not dict:
        raise JournalError("invalid_row", line)
    return row


def reference_fields(read_strategy, control_mode=None, *, line=None):
    """Validate the exact recorder profile independently of the shared blocks."""
    if read_strategy == REFERENCE_READ_STRATEGY and control_mode is None:
        return {"read_strategy": read_strategy}
    if type(read_strategy) is not str or read_strategy not in REFERENCE_CONTROL_MODES:
        raise JournalError("unsupported_read_strategy", line)
    if control_mode != REFERENCE_CONTROL_MODES[read_strategy]:
        raise JournalError("invalid_reference_control_mode", line)
    return {"read_strategy": read_strategy, "control_mode": control_mode}


def _summary(row, line, issue):
    fields = (
        reference_fields(row["read_strategy"], row.get("control_mode"), line=line)
        if "read_strategy" in row
        else {}
    )
    if row.keys() != _SUMMARY_KEYS | fields.keys():
        raise JournalError("unsupported_summary_fields", line)
    for key, value in _FIXED.items():
        if type(row[key]) is not type(value) or row[key] != value:
            raise JournalError("unsupported_summary_format", line)
    _uuid(row["capture_id"], line)
    _integer(row["unit_id"], line, minimum=1, maximum=247)
    _integer(row["duration_seconds"], line, minimum=1, maximum=172800)
    _integer(row["max_entries"], line, minimum=1, maximum=MAX_RECEIPTS)
    _integer(row["max_bytes"], line, minimum=1, maximum=MAX_STORED_BYTES)
    _integer(row["first_sequence"], line, minimum=1)
    for key in _COUNTERS:
        _integer(row[key], line)
    for key in ("active", "truncated", "sampling"):
        _boolean(row[key], line)
    for key in ("started_monotonic_ns", "deadline_monotonic_ns"):
        _integer(row[key], line)
    _utc(row["started_utc"], line)
    if row["stopped_utc"] is not None:
        _utc(row["stopped_utc"], line)
    if row["stopped_monotonic_ns"] is not None:
        _integer(row["stopped_monotonic_ns"], line)
    if not isinstance(row["status"], str) or row["status"] not in {
        "recording",
        "manual",
        "duration_limit",
        "entry_limit",
        "byte_limit",
    }:
        raise JournalError("invalid_status", line)
    _code(row["journal_error"], line)
    _code(row["stop_reason"], line)
    elapsed = row["elapsed_seconds"]
    if (
        type(elapsed) not in (int, float)
        or not 0 <= elapsed <= 172800
        or (type(elapsed) is float and not math.isfinite(elapsed))
    ):
        raise JournalError("invalid_elapsed_seconds", line)
    if row["journal_file"] != f"t300-{row['capture_id']}.jsonl":
        raise JournalError("invalid_journal_filename", line)
    groups, candidates = row["candidate_groups"], row["candidate_results"]
    if not isinstance(groups, list) or len(groups) > 32:
        raise JournalError("invalid_candidate_groups", line)
    for group in groups:
        _code(group, line, nullable=False)
    if (
        len(set(groups)) != len(groups)
        or type(candidates) is not dict
        or len(candidates) > 32
    ):
        raise JournalError("invalid_candidate_groups", line)
    if fields and (groups or candidates):
        raise JournalError("reference_candidates_disabled", line)
    for key, candidate in candidates.items():
        _code(key, line, nullable=False)
        if type(candidate) is not dict or candidate.keys() != {
            "observed_at_utc",
            "raw_words",
            "error",
            "interpretation",
        }:
            raise JournalError("invalid_candidate_result", line)
        _utc(candidate["observed_at_utc"], line)
        _words(candidate["raw_words"], line, nullable=False, maximum=128)
        _code(candidate["error"], line)
        if candidate["interpretation"] != "unconfirmed_candidate":
            raise JournalError("unsupported_candidate_interpretation", line)
        if key not in groups:
            issue("candidate_not_selected", line)
    replaced = row["replaced_capture"]
    if replaced is not None:
        if type(replaced) is not dict or replaced.keys() != {"capture_id", "records"}:
            raise JournalError("invalid_replaced_capture", line)
        _uuid(replaced["capture_id"], line)
        _integer(replaced["records"], line, maximum=MAX_RECEIPTS)
        if replaced["capture_id"] == row["capture_id"]:
            issue("replacement_reuses_capture_id", line)
    expected_deadline = (
        row["started_monotonic_ns"] + row["duration_seconds"] * 1_000_000_000
    )
    if row["deadline_monotonic_ns"] != expected_deadline:
        issue("deadline_mismatch", line)
    if row["active"] != (row["status"] == "recording"):
        issue("active_status_mismatch", line)
    if row["active"] != (
        row["stopped_utc"] is None and row["stopped_monotonic_ns"] is None
    ):
        issue("stop_timestamp_state_mismatch", line)
    if (row["stopped_utc"] is None) != (row["stopped_monotonic_ns"] is None):
        issue("stop_timestamp_pair_mismatch", line)
    if not 0 <= elapsed <= row["duration_seconds"]:
        issue("elapsed_seconds_out_of_range", line)
    if row["sampling"] or row["overwritten_records"]:
        issue("sampling_or_overwrite", line)
    if (
        row["status"] in {"duration_limit", "entry_limit", "byte_limit"}
        and row["stop_reason"] != row["status"]
    ):
        issue("stop_reason_mismatch", line)


def _receipt(row, line, header, previous, issue):
    if row.keys() != _RECEIPT_KEYS:
        raise JournalError("unsupported_receipt_fields", line)
    if row["capture_id"] != header["capture_id"]:
        raise JournalError("capture_id_mismatch", line)
    for key in (
        "sequence",
        "poll_id",
        "request_start_monotonic_ns",
        "request_end_monotonic_ns",
        "duration_ns",
    ):
        _integer(row[key], line, minimum=1 if key == "sequence" else 0)
    _integer(row["function"], line, minimum=3, maximum=4)
    _integer(row["address"], line, maximum=65535)
    reference = "read_strategy" in header
    _integer(row["count"], line, minimum=1, maximum=6 if reference else 1)
    if (
        reference
        and (row["function"], row["address"], row["count"]) not in REFERENCE_RANGES
    ):
        raise JournalError("unsupported_reference_request", line)
    _integer(
        row["utc_minus_monotonic_duration_ns"], line, minimum=-(10**21), maximum=10**21
    )
    for key in (
        "backend_validated_response",
        "clock_discontinuity",
        "overlaps_previous_request",
        "started_before_capture",
    ):
        _boolean(row[key], line)
    _code(row["error"], line)
    _words(row["words"], line, maximum=row["count"])
    if row["words"] is not None and len(row["words"]) != row["count"]:
        raise JournalError("invalid_register_words", line)
    start, end = (
        _utc(row["request_start_utc"], line),
        _utc(row["request_end_utc"], line),
    )
    mono_start, mono_end = (
        row["request_start_monotonic_ns"],
        row["request_end_monotonic_ns"],
    )
    mono_ns, utc_ns = mono_end - mono_start, _ns(end - start)
    if row["sequence"] <= (
        previous["sequence"] if previous else header["first_sequence"] - 1
    ):
        raise JournalError("nonincreasing_sequence", line)
    expected = previous["sequence"] + 1 if previous else header["first_sequence"]
    if row["sequence"] != expected:
        issue("sequence_gap", line, expected=expected, observed=row["sequence"])
    if mono_ns < 0 or row["duration_ns"] != mono_ns:
        issue("request_duration_mismatch", line)
    skew = utc_ns - mono_ns
    if row["utc_minus_monotonic_duration_ns"] != skew:
        issue("request_clock_delta_mismatch", line)
    clock_step = utc_ns < 0 or abs(skew) > 1_000_000_000
    if row["clock_discontinuity"] != clock_step:
        issue("clock_discontinuity_flag_mismatch", line)
    if clock_step:
        issue("request_clock_discontinuity", line)
    before = mono_start < header["started_monotonic_ns"]
    if row["started_before_capture"] != before:
        issue("capture_boundary_flag_mismatch", line)
    if (
        before
        or mono_end < header["started_monotonic_ns"]
        or mono_end >= header["deadline_monotonic_ns"]
    ):
        issue("request_outside_capture_window", line)
    overlap = previous is not None and mono_start < previous["request_end_monotonic_ns"]
    if row["overlaps_previous_request"] != overlap:
        issue("request_overlap_flag_mismatch", line)
    if overlap:
        issue("request_overlap", line)
    if previous:
        utc_gap = _ns(start - _utc(previous["request_end_utc"], line))
        mono_gap = mono_start - previous["request_end_monotonic_ns"]
        if utc_gap < 0 or abs(utc_gap - mono_gap) > 1_000_000_000:
            issue("between_request_clock_discontinuity", line)
        if row["poll_id"] < previous["poll_id"]:
            issue("poll_id_decreased", line)
    else:
        utc_gap = _ns(start - _utc(header["started_utc"], line))
        mono_gap = mono_start - header["started_monotonic_ns"]
        if abs(utc_gap - mono_gap) > 1_000_000_000:
            issue("capture_start_clock_discontinuity", line)
    if row["backend_validated_response"] != (row["words"] is not None):
        issue("backend_validation_flag_mismatch", line)
    if row["words"] is None and row["error"] is None:
        issue("missing_response_and_error", line)


def _reconcile(header, receipts, footer, line, issue):
    if header.get("read_strategy") != footer.get("read_strategy"):
        raise JournalError("read_strategy_mismatch", line)
    for key in _SUMMARY_KEYS - {
        "kind",
        "candidate_results",
        "status",
        "active",
        "stopped_utc",
        "stopped_monotonic_ns",
        "elapsed_seconds",
        "stop_reason",
        "journal_error",
        *_COUNTERS,
        "truncated",
    }:
        if footer[key] != header[key]:
            issue("session_metadata_changed", line, field=key)
    if footer["active"]:
        issue("active_footer", line)
    expected = {
        "record_count": len(receipts),
        "error_records": sum(row["error"] is not None for row in receipts),
        "clock_discontinuities": sum(row["clock_discontinuity"] for row in receipts),
        "overlapping_requests": sum(
            row["overlaps_previous_request"] for row in receipts
        ),
        "stored_json_bytes": sum(
            len(
                json.dumps(
                    {key: value for key, value in row.items() if key != "kind"},
                    separators=(",", ":"),
                    ensure_ascii=True,
                ).encode()
            )
            + 1
            for row in receipts
        ),
    }
    for key, value in expected.items():
        if footer[key] != value:
            issue(
                "footer_counter_mismatch",
                line,
                field=key,
                expected=value,
                observed=footer[key],
            )
    if (
        footer["attempted_records"]
        != footer["record_count"] + footer["rejected_records"]
    ):
        issue("attempted_record_count_mismatch", line)
    if (
        footer["last_sequence"]
        != header["first_sequence"] + footer["attempted_records"] - 1
    ):
        issue("footer_sequence_count_mismatch", line)
    observed_last = (
        receipts[-1]["sequence"] if receipts else header["first_sequence"] - 1
    )
    if footer["last_sequence"] != observed_last:
        issue("missing_tail_sequences", line)
    if (
        receipts
        and not observed_last
        <= footer["journal_last_sequence"]
        <= footer["last_sequence"]
    ):
        issue("journal_cursor_mismatch", line)
    if not receipts and footer["journal_last_sequence"]:
        issue("journal_cursor_mismatch", line)
    if footer["rejected_records"] or footer["truncated"] or footer["journal_error"]:
        issue("acquisition_incomplete", line)
    if (
        footer["record_count"] > footer["max_entries"]
        or footer["stored_json_bytes"] > footer["max_bytes"]
    ):
        issue("recorder_budget_exceeded", line)
    if footer["rejected_records"] and not footer["truncated"]:
        issue("truncation_flag_mismatch", line)
    if footer["status"] in {"entry_limit", "byte_limit"} and not footer["truncated"]:
        issue("truncation_flag_mismatch", line)
    stop_ns = footer["stopped_monotonic_ns"]
    if stop_ns is not None:
        elapsed = (
            max(
                0,
                min(stop_ns, header["deadline_monotonic_ns"])
                - header["started_monotonic_ns"],
            )
            / 1_000_000_000
        )
        if stop_ns < header["started_monotonic_ns"] or not math.isclose(
            elapsed, footer["elapsed_seconds"], rel_tol=0, abs_tol=1e-9
        ):
            issue("session_duration_mismatch", line)
        if receipts and stop_ns < max(
            row["request_end_monotonic_ns"] for row in receipts
        ):
            issue("receipt_after_session_stop", line)
        if footer["stopped_utc"] is not None:
            wall = _ns(
                _utc(footer["stopped_utc"], line) - _utc(header["started_utc"], line)
            )
            if abs(wall - (stop_ns - header["started_monotonic_ns"])) > 1_000_000_000:
                issue("session_clock_discontinuity", line)
            if receipts:
                tail_wall = _ns(
                    _utc(footer["stopped_utc"], line)
                    - _utc(receipts[-1]["request_end_utc"], line)
                )
                tail_mono = stop_ns - receipts[-1]["request_end_monotonic_ns"]
                if abs(tail_wall - tail_mono) > 1_000_000_000:
                    issue("capture_stop_clock_discontinuity", line)


def source_stamp(info: os.stat_result) -> tuple[int, ...]:
    """Bind the contents read to the regular file seen in the directory."""
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def load_journal(
    path: str | Path, *, expected_stamp: tuple[int, ...] | None = None
) -> Journal:
    """Read and hash one bounded regular-file snapshot; never modify its source."""
    issues, receipts = [], []
    header = footer = None
    digest, size, number = hashlib.sha256(), 0, 0

    def issue(code, line=None, **details):
        if len(issues) >= MAX_ISSUES:
            raise JournalError("issue_limit", line)
        issues.append(
            {
                "code": code,
                "blocks_coverage": True,
                **({"line": line} if line else {}),
                **details,
            }
        )

    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    if expected_stamp is not None:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        initial = os.fstat(handle.fileno())
        if expected_stamp is not None and source_stamp(initial) != expected_stamp:
            raise JournalError("snapshot_changed")
        if not stat.S_ISREG(initial.st_mode):
            raise JournalError("not_regular_file")
        if initial.st_size > MAX_SOURCE_BYTES:
            raise JournalError("source_size_limit")
        remaining = initial.st_size
        while remaining:
            number += 1
            if number > MAX_LINES:
                raise JournalError("line_count_limit", number)
            raw = handle.readline(min(MAX_LINE_BYTES + 1, remaining))
            if not raw:
                issue("source_shortened_during_read", number)
                break
            digest.update(raw)
            size += len(raw)
            remaining -= len(raw)
            if len(raw) > MAX_LINE_BYTES:
                raise JournalError("line_size_limit", number)
            if not raw.endswith(b"\n"):
                issue("incomplete_last_line", number, bytes=len(raw))
                break
            row = _decode(raw, number)
            kind = row.get("kind")
            if not isinstance(kind, str):
                raise JournalError("invalid_row_kind", number)
            if header is None:
                if kind != "session_start":
                    raise JournalError("missing_session_header", number)
                _summary(row, number, issue)
                header = row
                if (
                    any(
                        row[key]
                        for key in _COUNTERS
                        if key not in {"last_sequence", "replacements"}
                    )
                    or row["last_sequence"] != row["first_sequence"] - 1
                ):
                    issue("noninitial_header_counters", number)
                if (
                    row["status"] != "recording"
                    or not row["active"]
                    or row["truncated"]
                    or row["candidate_results"]
                    or row["stop_reason"] is not None
                    or row["journal_error"] is not None
                ):
                    issue("noninitial_header_state", number)
            elif footer is not None:
                raise JournalError("data_after_footer", number)
            elif kind == "receipt":
                if len(receipts) >= MAX_RECEIPTS:
                    raise JournalError("receipt_count_limit", number)
                _receipt(row, number, header, receipts[-1] if receipts else None, issue)
                receipts.append(row)
            elif kind == "session_stop":
                _summary(row, number, issue)
                if row["capture_id"] != header["capture_id"]:
                    raise JournalError("capture_id_mismatch", number)
                footer = row
                _reconcile(header, receipts, footer, number, issue)
            else:
                raise JournalError("unsupported_row_kind", number)
        final = os.fstat(handle.fileno())
        if expected_stamp is not None and source_stamp(final) != expected_stamp:
            raise JournalError("snapshot_changed")
        if (final.st_size, final.st_mtime_ns) != (initial.st_size, initial.st_mtime_ns):
            issue("source_changed_during_read")
    if header is None:
        raise JournalError("missing_session_header")
    if footer is None:
        issue("missing_footer")
    return Journal(header, receipts, footer, issues, digest.hexdigest(), size)
