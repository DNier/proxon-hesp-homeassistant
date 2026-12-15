"""Explicit, bounded receipts of T300 backend register reads, without wire data.

This module performs no I/O and starts no timers or tasks. Callers must supply
the actual request timestamps and unchanged words returned by their backend.
The byte limit covers retained UTF-8 JSON records including their newline;
Python object overhead and a caller's exported copies are additional memory.
"""

import json
import re
import time
import uuid
from array import array
from bisect import bisect_right
from datetime import UTC, datetime

from .const import T300_BLOCK_CONTROLS, T300_READ_ESPHOME_REFERENCE
from .t300_reference import REFERENCE_RANGES

MAX_DURATION_SECONDS = 48 * 60 * 60
MAX_ENTRIES = 100_000
MAX_BYTES = 64 * 1024 * 1024
MAX_EXPORT_ENTRIES = 10_000
MAX_INTEGER = (1 << 63) - 1
MAX_CLOCK_SKEW_NS = 1_000_000_000
_ERROR_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")


def _utc_now():
    return datetime.now(UTC)


def _integer(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"invalid_{name}")
    return value


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("invalid_utc_timestamp")
    try:
        return value.astimezone(UTC)
    except (OverflowError, ValueError) as error:
        raise ValueError("invalid_utc_timestamp") from error


class T300EvidenceRecorder:
    """Keep every admitted receipt until an explicit stop or a hard limit.

    Sequence numbers count attempted records during active captures, including
    rejected malformed receipts. They continue across explicit replacements on
    this instance. A new instance restarts at zero; capture UUIDs distinguish it.
    No sampling or ring overwrite occurs. All methods belong to one owner/task.
    """

    def __init__(
        self,
        *,
        max_entries=MAX_ENTRIES,
        max_bytes=MAX_BYTES,
        reference_read_only=False,
        control_strategy=None,
    ):
        if type(reference_read_only) is not bool:
            raise ValueError("invalid_reference_read_only")
        if control_strategy is not None and (
            reference_read_only
            or type(control_strategy) is not str
            or control_strategy not in T300_BLOCK_CONTROLS
        ):
            raise ValueError("invalid_reference_control_mode")
        self.reference_read_only = reference_read_only
        self.uses_reference_blocks = reference_read_only or control_strategy is not None
        self._strategy_fields = {}
        if control_strategy is not None:
            self._strategy_fields = {
                "read_strategy": control_strategy,
                "control_mode": {
                    "legionella_config": "d04",
                    "clock_minute_qualification": "h201",
                    "target_temperature": "h0",
                    "combined": "combined",
                }[T300_BLOCK_CONTROLS[control_strategy]],
            }
        elif reference_read_only:
            self._strategy_fields = {"read_strategy": T300_READ_ESPHOME_REFERENCE}
        self.max_entries = _integer(max_entries, 1, MAX_ENTRIES, "max_entries")
        self.max_bytes = _integer(max_bytes, 1, MAX_BYTES, "max_bytes")
        self._sequence = 0
        self._records = []
        self._sequences = array("Q")
        self._capture_id = None
        self._state = "idle"
        self._replacements = 0
        self._reset_counts()

    def _reset_counts(self):
        self._size = self._attempted = self._rejected = self._ignored = 0
        self._errors = self._clock_steps = self._overlaps = 0
        self._started_utc = self._stopped_utc = None
        self._start_ns = self._stop_ns = self._deadline_ns = None
        self._last_request_end_ns = None
        self._duration = 0
        self._first_sequence = self._sequence + 1
        self._truncated = False
        self._replaced = None

    def start(self, duration_seconds, *, replace=False):
        """Start manually; replacing retained evidence requires explicit opt-in."""
        duration_seconds = _integer(
            duration_seconds, 1, MAX_DURATION_SECONDS, "duration_seconds"
        )
        if type(replace) is not bool:
            raise ValueError("invalid_replace")
        self._expire()
        if self._state == "recording":
            raise ValueError("capture_already_recording")
        if self._capture_id is not None and not replace:
            raise ValueError("retained_evidence_requires_replace")
        replaced = None
        if self._capture_id is not None:
            replaced = {"capture_id": self._capture_id, "records": len(self._records)}
            self._replacements += 1
        self._records = []
        self._sequences = array("Q")
        self._reset_counts()
        self._replaced = replaced
        self._capture_id = uuid.uuid4().hex
        self._started_utc = _utc_now().isoformat()
        self._start_ns = time.monotonic_ns()
        self._deadline_ns = self._start_ns + duration_seconds * 1_000_000_000
        self._duration = duration_seconds
        self._state = "recording"
        return self.status()

    def _finish(self, reason):
        if self._state == "recording":
            self._state = reason
            self._stop_ns = time.monotonic_ns()
            self._stopped_utc = _utc_now().isoformat()
            self._truncated |= reason in {"entry_limit", "byte_limit"}

    def _expire(self):
        if self._state == "recording" and time.monotonic_ns() >= self._deadline_ns:
            self._finish("duration_limit")

    def stop(self):
        """Stop manually, preserving all retained records and limit reasons."""
        self._expire()
        self._finish("manual")
        return self.status()

    def record(
        self,
        *,
        function,
        address,
        words,
        poll_id,
        request_start_utc,
        request_end_utc,
        request_start_monotonic_ns,
        request_end_monotonic_ns,
        count=1,
        error=None,
    ):
        """Record one permitted FC03/04 result; return whether retained.

        ``words`` is the backend's unchanged uint16 list or None for a failed
        read. ``error`` is a bounded stable code, never an exception message.
        An interpretation error may accompany valid backend words. UTC clock
        steps are retained and flagged; elapsed time always uses monotonic time.
        """
        self._expire()
        if self._state != "recording":
            if self._capture_id is not None:
                self._ignored += 1
            return False
        self._attempted += 1
        self._sequence += 1
        try:
            _integer(function, 3, 4, "function")
            _integer(address, 0, 0xFFFF, "address")
            _integer(count, 1, 6 if self.uses_reference_blocks else 1, "count")
            if (
                self.uses_reference_blocks
                and (function, address, count) not in REFERENCE_RANGES
            ):
                raise ValueError("invalid_reference_request")
            _integer(poll_id, 0, MAX_INTEGER, "poll_id")
            start_ns = _integer(
                request_start_monotonic_ns, 0, MAX_INTEGER, "request_start_monotonic_ns"
            )
            end_ns = _integer(
                request_end_monotonic_ns,
                start_ns,
                MAX_INTEGER,
                "request_end_monotonic_ns",
            )
            if end_ns < self._start_ns or end_ns > time.monotonic_ns():
                raise ValueError("request_outside_observed_time")
            start_utc, end_utc = _utc(request_start_utc), _utc(request_end_utc)
            if error is not None and (
                not isinstance(error, str) or not _ERROR_CODE.fullmatch(error)
            ):
                raise ValueError("invalid_error_code")
            if words is None:
                if error is None:
                    raise ValueError("missing_response_or_error")
            elif (
                not isinstance(words, list)
                or len(words) != count
                or any(
                    type(word) is not int or not 0 <= word <= 0xFFFF for word in words
                )
            ):
                raise ValueError("invalid_register_words")
            delta = end_utc - start_utc
            utc_ns = (
                (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
            ) * 1000
            elapsed_ns = end_ns - start_ns
            clock_step = utc_ns < 0 or abs(utc_ns - elapsed_ns) > MAX_CLOCK_SKEW_NS
            overlap = (
                self._last_request_end_ns is not None
                and start_ns < self._last_request_end_ns
            )
            receipt = {
                "capture_id": self._capture_id,
                "sequence": self._sequence,
                "poll_id": poll_id,
                "function": function,
                "address": address,
                "count": count,
                "words": words,
                "error": error,
                "backend_validated_response": words is not None,
                "request_start_utc": start_utc.isoformat(),
                "request_end_utc": end_utc.isoformat(),
                "request_start_monotonic_ns": start_ns,
                "request_end_monotonic_ns": end_ns,
                "duration_ns": elapsed_ns,
                "utc_minus_monotonic_duration_ns": utc_ns - elapsed_ns,
                "clock_discontinuity": clock_step,
                "overlaps_previous_request": overlap,
                "started_before_capture": start_ns < self._start_ns,
            }
            raw = json.dumps(receipt, separators=(",", ":"), ensure_ascii=True).encode()
        except ValueError:
            self._rejected += 1
            self._truncated = True
            raise
        if self._size + len(raw) + 1 > self.max_bytes:
            self._rejected += 1
            self._finish("byte_limit")
            return False
        self._records.append(raw)
        self._sequences.append(self._sequence)
        self._size += len(raw) + 1
        self._last_request_end_ns = end_ns
        self._errors += error is not None
        self._clock_steps += clock_step
        self._overlaps += overlap
        if len(self._records) >= self.max_entries:
            self._finish("entry_limit")
        elif self._size == self.max_bytes:
            self._finish("byte_limit")
        return True

    def status(self):
        """Return a small fresh snapshot without copying register values."""
        self._expire()
        elapsed_ns = 0
        if self._start_ns is not None:
            end = self._stop_ns if self._stop_ns is not None else time.monotonic_ns()
            elapsed_ns = max(0, min(end, self._deadline_ns) - self._start_ns)
        return {
            **self._strategy_fields,
            "format_version": 1,
            "format": "raw_register_words",
            "validation": "backend_validated_response",
            "wire_frames_available": False,
            "address_basis": 0,
            "capture_id": self._capture_id,
            "status": self._state,
            "active": self._state == "recording",
            "started_utc": self._started_utc,
            "stopped_utc": self._stopped_utc,
            "started_monotonic_ns": self._start_ns,
            "stopped_monotonic_ns": self._stop_ns,
            "deadline_monotonic_ns": self._deadline_ns,
            "duration_seconds": self._duration,
            "duration_enforcement": "on_record_status_or_export",
            "stop_timestamp_semantics": "stop_observation",
            "elapsed_seconds": elapsed_ns / 1_000_000_000,
            "record_count": len(self._records),
            "attempted_records": self._attempted,
            "rejected_records": self._rejected,
            "ignored_while_inactive": self._ignored,
            "error_records": self._errors,
            "clock_discontinuities": self._clock_steps,
            "overlapping_requests": self._overlaps,
            "stored_json_bytes": self._size,
            "byte_budget_scope": "retained_utf8_json_records_including_lf",
            "max_entries": self.max_entries,
            "max_bytes": self.max_bytes,
            "max_duration_seconds": MAX_DURATION_SECONDS,
            "truncated": self._truncated,
            "sampling": False,
            "overwritten_records": 0,
            "first_sequence": self._first_sequence if self._capture_id else None,
            "last_sequence": self._sequence,
            "replacements": self._replacements,
            "replaced_capture": dict(self._replaced) if self._replaced else None,
            "sequence_scope": "instance; resets after restart; capture_id changes",
        }

    def export(self):
        """Copy the full bounded capture; prefer paged export for large windows."""
        return {**self.status(), "records": [json.loads(raw) for raw in self._records]}

    def records_since(self, sequence, *, limit=1000):
        """Copy a bounded ordered page; cursors are local to this instance.

        Always compare capture_id after restart/replacement. A future cursor is
        rejected rather than silently skipping a newly restarted instance.
        """
        _integer(sequence, 0, self._sequence, "sequence")
        _integer(limit, 1, MAX_EXPORT_ENTRIES, "export_limit")
        status = self.status()
        # Decode only the requested page, even in a 100,000-receipt capture.
        # Rejected attempts leave an explicit sequence gap and counter.
        start = bisect_right(self._sequences, sequence)
        page = [json.loads(raw) for raw in self._records[start : start + limit]]
        has_more = start + len(page) < len(self._records)
        return {
            **status,
            "records": page,
            "has_more": has_more,
            "next_sequence": page[-1]["sequence"] if has_more else self._sequence,
            "prior_capture_not_retained": bool(
                self._capture_id and sequence < self._first_sequence - 1
            ),
        }
