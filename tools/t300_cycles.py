"""Pure, streaming analysis of validated T300 register-word receipts.

No HA imports, files, network, forward filling or wire-time claims. The input is
in journal order, using the native T300EvidenceRecorder receipt fields. Header
durations and candidate interpretations are deliberately not used as evidence.
"""

import math
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime

if __package__:
    from .t300_journal import (
        REFERENCE_RANGES,
        REFERENCE_READ_STRATEGY,
        reference_fields,
    )
else:
    from t300_journal import REFERENCE_RANGES, REFERENCE_READ_STRATEGY, reference_fields

# Exact mirror of t300.py READ_PLAN; kept independent of its HA dependencies.
READ_PLAN = (
    (4, 81, "software", "software"),
    (4, 13, "tank_bottom", "temperature"),
    (4, 14, "tank_middle", "temperature"),
    (3, 0, "target_temperature", "target"),
    (4, 11, "temp_before_evaporator", "temperature"),
    (4, 12, "temp_evaporator", "temperature"),
    (4, 15, "temp_compressor", "temperature"),
    (4, 16, "temp_suction", "temperature"),
    (4, 38, "fan_percent", "percent"),
    (4, 24, "compressor_relay", "flag"),
    (4, 25, "auxiliary_pump_relay", "flag"),
    (4, 26, "heat_rod_relay", "flag"),
    (4, 27, "fan_relay", "flag"),
    (4, 28, "defrost_relay", "flag"),
    (3, 2, "operation_enabled", "flag"),
    (3, 1, "boost_configured", "flag"),
    (3, 39, "modbus_write_enabled", "flag"),
)
_IDENTITIES = tuple((f, a) for f, a, _, _ in READ_PLAN)
_CORE = frozenset(_IDENTITIES)
_DEFINITIONS = {(f, a): (key, kind) for f, a, key, kind in READ_PLAN}
_FLAGS = tuple(key for _, _, key, kind in READ_PLAN if kind == "flag")
_LIMIT = 100
_NS = 1_000_000_000


def _utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("naive_receipt_timestamp")
    return stamp.astimezone(UTC)


def _value(word, kind):
    if kind == "software":
        return "0038" if word == 38 else None
    if word in (0xFFFE, 0xFFFF):
        return None
    if kind == "temperature":
        value = (word - 1000) / 10
        return value if -50 <= value <= 160 else None
    if kind == "target":
        value = word / 10
        return value if 5 <= value <= 80 else None
    if kind == "percent":
        return word if word <= 100 else None
    return bool(word) if word in (0, 1) else None


def _observation(row):
    return {
        key: row[key]
        for key in (
            "capture_id",
            "poll_id",
            "sequence",
            "request_start_utc",
            "request_end_utc",
            "request_start_monotonic_ns",
            "request_end_monotonic_ns",
        )
    }


def _bracket(before, after):
    return {
        "before": before,
        "after": after,
        "earliest_utc": before["request_start_utc"],
        "latest_utc": after["request_end_utc"],
        "earliest_monotonic_ns": before["request_start_monotonic_ns"],
        "latest_monotonic_ns": after["request_end_monotonic_ns"],
    }


def analyze_receipts(receipts: Iterable[dict], *, max_gap_seconds: float = 90) -> dict:
    """Summarize core polls and bracket reported off→on→off sequences.

    ``observed_core_span_seconds`` is the largest same-epoch span from the end
    of its first valid core poll to the start of its last, including explicitly
    reported gaps. Continuous windows use the same conservative endpoints.
    Each cycle requires continuous valid core observations. Inter-poll changes
    remain unobserved, and a reported relay is not physical-operation evidence.
    Detail lists retain at most 100 entries; all aggregate counts remain exact.
    """
    if (
        isinstance(max_gap_seconds, bool)
        or not isinstance(max_gap_seconds, (int, float))
        or not math.isfinite(max_gap_seconds)
        or max_gap_seconds <= 0
    ):
        raise ValueError("invalid_max_gap_seconds")
    return _Analysis(float(max_gap_seconds)).run(receipts)


class _Analysis:
    def __init__(self, maximum):
        self.maximum = maximum
        self.counts = Counter()
        self.issues = Counter()
        self.samples = []
        self.stats = {
            key: {
                "count": 0,
                "min": None,
                "max": None,
                "invalid_count": 0,
                "sentinel_count": 0,
            }
            for _, _, key, _ in READ_PLAN
        }
        self.flags = {
            key: {
                "on_count": 0,
                "off_count": 0,
                "transition_count": 0,
                "transitions": [],
            }
            for key in _FLAGS
        }
        self.windows = []
        self.references = []
        self.cycles = []
        self.longest = 0.0
        self.reference_span = 0.0
        self.strict_threshold = False
        self.reference_threshold = False
        self.strict_witness = self.reference_witness = None
        self.previous = self.anchor = self.group = self.window = None
        self.reference = None
        self.last_flags = {}
        self.on_run = None
        self.epoch = 0
        self.first = self.last = None
        self.last_valid = None
        self.captures = set()

    def issue(self, code, row=None, amount=1):
        self.issues[code] += amount
        if row is not None and len(self.samples) < _LIMIT:
            self.samples.append(
                {
                    "code": code,
                    "capture_id": row["capture_id"],
                    "poll_id": row["poll_id"],
                    "sequence": row["sequence"],
                }
            )

    def close_window(self, reason):
        if self.window is None:
            return
        if self.on_run is not None:
            self.counts["incomplete_on_run_count"] += 1
        self.on_run = None
        self.last_flags = {}
        window, self.window = self.window, None
        window["end_reason"] = reason
        window["observed_seconds"] = max(
            0,
            (
                window["last_core_poll_start_monotonic_ns"]
                - window["first_core_poll_end_monotonic_ns"]
            )
            / _NS,
        )
        self.longest = max(self.longest, window["observed_seconds"])
        self.strict_threshold |= (
            window["observed_seconds"] >= 86400 and window["complete_cycle_count"] >= 2
        )
        if self.strict_witness is None and (
            window["observed_seconds"] >= 86400 and window["complete_cycle_count"] >= 2
        ):
            self.strict_witness = window
        self.counts["continuous_window_count"] += 1
        if len(self.windows) < _LIMIT:
            self.windows.append(window)

    def close_reference(self):
        if self.reference is None:
            return
        ref, self.reference = self.reference, None
        ref["observed_core_span_seconds"] = max(
            0,
            (
                ref["last_core_poll_start_monotonic_ns"]
                - ref["first_core_poll_end_monotonic_ns"]
            )
            / _NS,
        )
        self.reference_span = max(
            self.reference_span, ref["observed_core_span_seconds"]
        )
        self.reference_threshold |= (
            ref["observed_core_span_seconds"] >= 86400
            and ref["complete_cycle_count"] >= 2
        )
        if self.reference_witness is None and (
            ref["observed_core_span_seconds"] >= 86400
            and ref["complete_cycle_count"] >= 2
        ):
            self.reference_witness = ref
        self.counts["reference_window_count"] += 1
        if len(self.references) < _LIMIT:
            self.references.append(ref)

    def time_check(self, row, same_group, is_core):
        prev = self.previous
        start = row["request_start_monotonic_ns"]
        end = row["request_end_monotonic_ns"]
        utc_start, utc_end = (
            _utc(row["request_start_utc"]),
            _utc(row["request_end_utc"]),
        )
        codes = set()
        new_epoch = prev is None or row["capture_id"] != prev["capture_id"]
        if prev is not None and not new_epoch:
            delta = row["sequence"] - prev["sequence"]
            if delta != 1:
                code = (
                    "sequence_gap" if delta > 1 else "sequence_duplicate_or_regression"
                )
                codes.add(code)
                if delta > 1:
                    self.counts["missing_sequence_count"] += delta - 1
            if start < prev["request_start_monotonic_ns"]:
                codes.add("monotonic_regression")
                new_epoch = True
            if start < prev["request_end_monotonic_ns"]:
                codes.add("overlapping_request")
            if not same_group:
                delta_poll = row["poll_id"] - prev["poll_id"]
                if delta_poll != 1:
                    codes.add("poll_id_gap" if delta_poll > 1 else "poll_id_regression")
                    if delta_poll > 1:
                        self.counts["missing_poll_count"] += delta_poll - 1
                    else:
                        new_epoch = True
        if new_epoch:
            if prev is not None:
                self.epoch += 1
                self.group["break_before"] = True
            self.anchor = (start, utc_start)
        if row.get("overlaps_previous_request"):
            codes.add("overlapping_request")
        if row.get("started_before_capture"):
            self.issue("request_started_before_capture", row)
        if (
            row.get("clock_discontinuity")
            or utc_end < utc_start
            or abs((utc_end - utc_start).total_seconds() - (end - start) / _NS) > 1
        ):
            codes.add("clock_discontinuity")
        if (
            abs(
                (utc_start - self.anchor[1]).total_seconds()
                - (start - self.anchor[0]) / _NS
            )
            > 1
        ):
            codes.add("utc_clock_step")
            self.anchor = (start, utc_start)
        if (end - start) / _NS > self.maximum:
            codes.add("long_request")
        for code in sorted(codes):
            self.issue(code, row)
        if codes:
            if same_group:
                self.group["core_tainted" if is_core else "break_after"] = True
            else:
                self.group["break_before"] = True
            if is_core and codes & {"clock_discontinuity", "long_request"}:
                self.group["core_tainted"] = True
        self.group["epoch"] = self.epoch

    def finish_group(self, *, final=False):
        group = self.group
        if group is None:
            return
        self.counts["poll_group_count"] += 1
        core = group["core"]
        if not core:
            self.counts["candidate_only_group_count"] += 1
            self.close_window("missing_core_poll")
            return
        self.counts["core_poll_group_count"] += 1
        ordered = tuple((r["function"], r["address"]) for r in core) == _IDENTITIES
        complete = ordered and not group["candidate_before_core_end"]
        if not complete:
            self.counts["incomplete_or_malformed_core_poll_count"] += 1
            if group["first"]:
                self.counts["start_fragment_count"] += 1
            if final:
                self.counts["end_fragment_count"] += 1
            self.issue("incomplete_or_malformed_core_poll", core[0])
        values = {}
        if complete:
            self.counts["complete_core_poll_count"] += 1
            if all(row["error"] is None and row["words"] is not None for row in core):
                self.counts["transport_successful_core_poll_count"] += 1
            values = dict(
                zip((item[2] for item in READ_PLAN), group["decoded"], strict=True)
            )
            if (
                core[-1]["request_end_monotonic_ns"]
                - core[0]["request_start_monotonic_ns"]
            ) / _NS > self.maximum:
                self.issue("core_poll_duration_exceeds_max_gap", core[0])
                group["core_tainted"] = True
        valid = (
            complete
            and not group["core_tainted"]
            and all(value is not None for value in values.values())
        )
        if not valid:
            self.counts["invalid_core_poll_count"] += 1
            self.close_window("invalid_core_poll")
            return
        self.counts["valid_core_poll_count"] += 1
        if group["break_before"]:
            self.close_window("receipt_or_poll_discontinuity")
        if self.reference is not None and self.reference["epoch"] != group["epoch"]:
            self.close_reference()
        start, end = core[0], core[-1]
        if self.last_valid is not None and self.last_valid[0] == group["epoch"]:
            start_gap = (start["request_start_monotonic_ns"] - self.last_valid[1]) / _NS
            register_gap = max(
                (row["request_end_monotonic_ns"] - previous_start) / _NS
                for row, previous_start in zip(core, self.last_valid[2], strict=True)
            )
            gap = max(start_gap, register_gap)
            self.counts["max_core_start_gap_seconds"] = max(
                self.counts["max_core_start_gap_seconds"],
                start_gap,
            )
            self.counts["max_register_observation_gap_seconds"] = max(
                self.counts["max_register_observation_gap_seconds"],
                register_gap,
            )
            self.counts["max_inter_poll_gap_seconds"] = max(
                self.counts["max_inter_poll_gap_seconds"],
                gap,
            )
            if gap > self.maximum:
                self.issue("inter_poll_gap", start)
                self.close_window("inter_poll_gap")
        self.last_valid = (
            group["epoch"],
            start["request_start_monotonic_ns"],
            tuple(row["request_start_monotonic_ns"] for row in core),
        )
        if self.window is None:
            self.window = self.new_window(group, start, end)
        if self.reference is None:
            self.reference = self.new_window(group, start, end)
        for window in (self.window, self.reference):
            window["end_utc"] = end["request_end_utc"]
            window["end_monotonic_ns"] = end["request_end_monotonic_ns"]
            window["last_core_poll_start_utc"] = start["request_start_utc"]
            window["last_core_poll_start_monotonic_ns"] = start[
                "request_start_monotonic_ns"
            ]
            window["valid_core_poll_count"] += 1
        for _, _, key, _ in READ_PLAN:
            stats, value = self.stats[key], values[key]
            stats["count"] += 1
            stats["min"] = value if stats["min"] is None else min(stats["min"], value)
            stats["max"] = value if stats["max"] is None else max(stats["max"], value)
        for index, (_, _, key, _) in enumerate(READ_PLAN):
            if key not in self.flags:
                continue
            value, obs = values[key], _observation(core[index])
            history = self.flags[key]
            history["on_count" if value else "off_count"] += 1
            previous = self.last_flags.get(key)
            if previous is not None and previous[0] != value:
                history["transition_count"] += 1
                if len(history["transitions"]) < _LIMIT:
                    history["transitions"].append(
                        {
                            "from": previous[0],
                            "to": value,
                            **_bracket(previous[1], obs),
                        }
                    )
            if key == "compressor_relay":
                self.compressor(value, obs, previous, values)
            self.last_flags[key] = (value, obs)
        if group["break_after"]:
            self.close_window("candidate_timing_or_sequence_discontinuity")

    def new_window(self, group, start, end):
        return {
            "capture_id": start["capture_id"],
            "epoch": group["epoch"],
            "start_utc": start["request_start_utc"],
            "start_monotonic_ns": start["request_start_monotonic_ns"],
            "first_core_poll_end_utc": end["request_end_utc"],
            "first_core_poll_end_monotonic_ns": end["request_end_monotonic_ns"],
            "valid_core_poll_count": 0,
            "complete_cycle_count": 0,
        }

    def compressor(self, value, obs, previous, values):
        if value:
            if previous is None or not previous[0]:
                self.on_run = {
                    "onset": _bracket(previous[1], obs) if previous else None,
                    "first_on": obs,
                    "on_core_poll_count": 0,
                    "heat_rod_on_core_poll_count": 0,
                    "defrost_on_core_poll_count": 0,
                }
            self.on_run["on_core_poll_count"] += 1
            self.on_run["heat_rod_on_core_poll_count"] += values["heat_rod_relay"]
            self.on_run["defrost_on_core_poll_count"] += values["defrost_relay"]
            return
        if previous is None or not previous[0]:
            return
        if self.on_run["onset"] is None:
            self.counts["incomplete_on_run_count"] += 1
        else:
            onset = self.on_run["onset"]
            offset = _bracket(previous[1], obs)
            cycle = {
                "classification": "reported_compressor_run_charge_cycle_unverified",
                "capture_id": obs["capture_id"],
                "epoch": self.epoch,
                "onset": onset,
                "offset": offset,
                "duration_min_seconds": max(
                    0,
                    (offset["earliest_monotonic_ns"] - onset["latest_monotonic_ns"])
                    / _NS,
                ),
                "duration_max_seconds": (
                    offset["latest_monotonic_ns"] - onset["earliest_monotonic_ns"]
                )
                / _NS,
                "reported_core_poll_context": {
                    key: self.on_run[key]
                    for key in (
                        "on_core_poll_count",
                        "heat_rod_on_core_poll_count",
                        "defrost_on_core_poll_count",
                    )
                },
                "ending_core_poll_context": {
                    key: values[key] for key in ("heat_rod_relay", "defrost_relay")
                },
            }
            self.counts["complete_cycle_count"] += 1
            self.window["complete_cycle_count"] += 1
            self.reference["complete_cycle_count"] += 1
            if len(self.cycles) < _LIMIT:
                self.cycles.append(cycle)
        self.on_run = None

    def run(self, receipts):
        for row in receipts:
            if row.get("kind", "receipt") != "receipt":
                raise ValueError("expected_receipt_not_session_metadata")
            key = row["capture_id"], row["poll_id"]
            same = self.group is not None and self.group["key"] == key
            if not same:
                self.finish_group()
                self.group = {
                    "key": key,
                    "core": [],
                    "decoded": [],
                    "core_seen": Counter(),
                    "candidate_before_core_end": False,
                    "core_tainted": False,
                    "break_before": False,
                    "break_after": False,
                    "first": self.first is None,
                }
            identity = row["function"], row["address"]
            is_core = identity in _CORE
            self.time_check(row, same, is_core)
            self.captures.add(row["capture_id"])
            self.counts["receipt_count"] += 1
            if row.get("profile", "t300_v38_modbus") != "t300_v38_modbus":
                self.issue("profile_mismatch", row)
                self.group["core_tainted"] = True
            if is_core:
                self.counts["core_receipt_count"] += 1
                if self.group["core_seen"][identity]:
                    self.issue("duplicate_core_request", row)
                    self.group["core_tainted"] = True
                self.group["core_seen"][identity] += 1
                data_key, kind = _DEFINITIONS[identity]
                word = None if row["words"] is None else row["words"][0]
                value = None if row.get("error") or word is None else _value(word, kind)
                if word in (0xFFFE, 0xFFFF):
                    self.stats[data_key]["sentinel_count"] += 1
                    self.issue("core_sentinel", row)
                elif kind == "software" and word is not None and word != 38:
                    self.issue("unsupported_firmware", row)
                if value is None:
                    self.stats[data_key]["invalid_count"] += 1
                    if word not in (None, 0xFFFE, 0xFFFF) and kind != "software":
                        self.issue("implausible_core_value", row)
                # Retain one overflow item to reject excessive core requests.
                if len(self.group["core"]) <= len(READ_PLAN):
                    self.group["core"].append(row)
                    self.group["decoded"].append(value)
            else:
                self.counts["candidate_receipt_count"] += 1
                if len(self.group["core"]) != len(READ_PLAN):
                    self.group["candidate_before_core_end"] = True
            if row.get("error") or row["words"] is None:
                self.issue(
                    "core_read_error" if is_core else "candidate_read_error", row
                )
            self.first = row if self.first is None else self.first
            self.previous = self.last = row
        self.finish_group(final=True)
        self.close_window("end_of_input")
        self.close_reference()
        count = self.counts["core_poll_group_count"]
        return {
            "format_version": 1,
            "profile": "t300_v38_modbus",
            "max_gap_seconds": self.maximum,
            "read_plan": [list(item) for item in READ_PLAN],
            "observation_start_monotonic_ns": (
                self.first["request_start_monotonic_ns"] if self.first else None
            ),
            "observation_end_monotonic_ns": (
                self.last["request_end_monotonic_ns"] if self.last else None
            ),
            "observation_start_utc": self.first["request_start_utc"]
            if self.first
            else None,
            "observation_end_utc": self.last["request_end_utc"] if self.last else None,
            "observed_core_span_seconds": self.reference_span,
            "longest_continuous_core_window_seconds": self.longest,
            "complete_cycle_count": self.counts["complete_cycle_count"],
            "cycle_semantics": "reported_compressor_run_charge_cycle_unverified",
            "valid_core_poll_ratio": self.counts["valid_core_poll_count"] / count
            if count
            else None,
            "max_inter_poll_gap_seconds": self.counts["max_inter_poll_gap_seconds"],
            "max_core_start_gap_seconds": self.counts["max_core_start_gap_seconds"],
            "max_register_observation_gap_seconds": self.counts[
                "max_register_observation_gap_seconds"
            ],
            "gap_metric": (
                "max(core_start_spacing, "
                "next_same_register_request_end_minus_previous_request_start)"
            ),
            "counts": dict(self.counts),
            "integrity": {
                "journal_integrity": "not_checked_by_this_function",
                "input_contract": "structurally_validated_receipts_in_file_order",
                "capture_count": len(self.captures),
                "sequence_contiguous": not any(
                    self.issues[k]
                    for k in ("sequence_gap", "sequence_duplicate_or_regression")
                ),
                "wire_frames_available": False,
            },
            "coverage_issues": dict(self.issues),
            "issue_samples": self.samples,
            "continuous_windows": self.windows,
            "reference_windows": self.references,
            "cycles": self.cycles,
            "statistics_scope": "complete_plausible_timing_valid_core_polls_only",
            "decoder_statistics": self.stats,
            "reported_flags": self.flags,
            "detail_limit": _LIMIT,
            "details_truncated": {
                "continuous_windows": self.counts["continuous_window_count"]
                > len(self.windows),
                "reference_windows": self.counts["reference_window_count"]
                > len(self.references),
                "cycles": self.counts["complete_cycle_count"] > len(self.cycles),
                "issue_samples": sum(self.issues.values()) > len(self.samples),
                "flag_transitions": {
                    key: value["transition_count"] > len(value["transitions"])
                    for key, value in self.flags.items()
                },
            },
            "reference_span_24h_and_two_cycles": self.reference_threshold,
            "continuous_24h_and_two_cycles": self.strict_threshold,
            "reference_threshold_window": self.reference_witness,
            "continuous_threshold_window": self.strict_witness,
            "limitations": [
                "Reported register states; physical operation and intervening "
                "state changes are not proven.",
                "Request UTC/monotonic intervals bracket backend operations, "
                "not individual wire frames.",
                "Header duration, candidate clock/counters, hygiene outcome, "
                "energy and COP are not inferred.",
                "Interventions and capture provenance require separate evidence; "
                "no goal completion is asserted.",
            ],
        }


def analyze_reference_receipts(
    receipts: Iterable[dict],
    *,
    read_strategy: str = REFERENCE_READ_STRATEGY,
    control_mode: str | None = None,
    max_gap_seconds: float = 90,
    integrity_blocked: bool = False,
) -> dict:
    """Keep block requests intact; summarize reference polls and raw-word coverage.

    This is deliberately separate from the 17-single-word cycle model. Word
    coverage describes the words contained in the original backend response,
    with one unchanged API interval for the entire block. It creates no synthetic
    single-word receipts, per-word sequence numbers or cycle/physical claims.
    """
    fields = reference_fields(read_strategy, control_mode)
    if (
        type(integrity_blocked) is not bool
        or isinstance(max_gap_seconds, bool)
        or not isinstance(max_gap_seconds, (int, float))
        or not math.isfinite(max_gap_seconds)
        or max_gap_seconds <= 0
    ):
        raise ValueError("invalid_reference_analysis_options")
    expected_words = {
        (function, address)
        for function, start, count in REFERENCE_RANGES
        for address in range(start, start + count)
    }
    coverage = {
        identity: {
            "function": identity[0],
            "address": identity[1],
            "attempted": 0,
            "backend_success": 0,
            "error": 0,
            "sentinel": 0,
            "non_sentinel_success": 0,
            "min_raw_word": None,
            "max_raw_word": None,
        }
        for identity in expected_words
    }
    counts = Counter()
    groups, current = [], []
    details_truncated = False
    previous_key = previous_group_start = first = last = None

    def finish_group():
        nonlocal details_truncated
        if not current:
            return
        counts["reference_poll_group_count"] += 1
        identities = tuple(
            (row["function"], row["address"], row["count"]) for row in current
        )
        complete = identities == REFERENCE_RANGES
        successful = complete and all(
            row["error"] is None and row["words"] is not None for row in current
        )
        counts["complete_reference_poll_count"] += complete
        counts["transport_successful_reference_poll_count"] += successful
        counts["incomplete_reference_poll_count"] += not complete
        counts["reference_poll_with_error_count"] += any(
            row["error"] is not None or row["words"] is None for row in current
        )
        duration = (
            current[-1]["request_end_monotonic_ns"]
            - current[0]["request_start_monotonic_ns"]
        ) / _NS
        counts["max_reference_poll_duration_seconds"] = max(
            counts["max_reference_poll_duration_seconds"], duration
        )
        counts["reference_poll_duration_exceeds_maximum_count"] += (
            duration > max_gap_seconds
        )
        if len(groups) < _LIMIT:
            groups.append(
                {
                    "capture_id": current[0]["capture_id"],
                    "poll_id": current[0]["poll_id"],
                    "first_sequence": current[0]["sequence"],
                    "last_sequence": current[-1]["sequence"],
                    "request_count": len(current),
                    "complete_reference_plan": complete,
                    "transport_successful": successful,
                    "request_start_utc": current[0]["request_start_utc"],
                    "request_end_utc": current[-1]["request_end_utc"],
                    "request_start_monotonic_ns": current[0][
                        "request_start_monotonic_ns"
                    ],
                    "request_end_monotonic_ns": current[-1]["request_end_monotonic_ns"],
                }
            )
        else:
            details_truncated = True

    for row in receipts:
        counts["receipt_count"] += 1
        if counts["receipt_count"] > 100_000:
            raise ValueError("reference_receipt_limit")
        if row.get("kind", "receipt") != "receipt":
            raise ValueError("expected_receipt_not_session_metadata")
        function, address, count = row["function"], row["address"], row["count"]
        if (
            type(function) is not int
            or type(address) is not int
            or type(count) is not int
            or (function, address, count) not in REFERENCE_RANGES
        ):
            raise ValueError("unsupported_reference_request")
        words = row["words"]
        if words is not None and (
            not isinstance(words, list)
            or len(words) != count
            or any(type(word) is not int or not 0 <= word <= 65535 for word in words)
        ):
            raise ValueError("invalid_reference_words")
        key = row["capture_id"], row["poll_id"]
        if previous_key is not None and previous_key != key:
            finish_group()
            current = []
            gap = (row["request_start_monotonic_ns"] - previous_group_start) / _NS
            counts["max_reference_poll_start_gap_seconds"] = max(
                counts["max_reference_poll_start_gap_seconds"], gap
            )
            counts["reference_poll_gap_exceeds_maximum_count"] += gap > max_gap_seconds
        if not current:
            previous_group_start = row["request_start_monotonic_ns"]
        if last is not None:
            request_gap = (
                row["request_start_monotonic_ns"] - last["request_end_monotonic_ns"]
            ) / _NS
            counts["max_inter_request_gap_seconds"] = max(
                counts["max_inter_request_gap_seconds"], request_gap
            )
        current.append(row)
        previous_key = key
        first = row if first is None else first
        last = row
        failure = row["error"] is not None or words is None
        counts["error_receipt_count"] += failure
        counts["returned_word_count"] += len(words) if words is not None else 0
        for offset in range(count):
            item = coverage[function, address + offset]
            item["attempted"] += 1
            item["error"] += failure
            if words is None:
                continue
            word = words[offset]
            item["sentinel"] += word in (0xFFFE, 0xFFFF)
            item["backend_success"] += not failure
            item["non_sentinel_success"] += not failure and word not in (0xFFFE, 0xFFFF)
            item["min_raw_word"] = (
                word
                if item["min_raw_word"] is None
                else min(item["min_raw_word"], word)
            )
            item["max_raw_word"] = (
                word
                if item["max_raw_word"] is None
                else max(item["max_raw_word"], word)
            )
    finish_group()
    reference_coverage = {
        **fields,
        "scope": "words_in_the_seven_reference_requests_only",
        "request_count": counts["receipt_count"],
        "returned_word_count": counts["returned_word_count"],
        "expected_word_identity_count": len(expected_words),
        "word_identities_received": sum(
            item["backend_success"] > 0 for item in coverage.values()
        ),
        "integrity_blocked": integrity_blocked,
        "registers": [coverage[identity] for identity in sorted(coverage)],
        "limitations": [
            "Per-word counts refer to words covered by original block receipts.",
            "No synthetic receipts or per-word timestamps are generated.",
            "This is not coverage of all documented T300 registers.",
        ],
    }
    return {
        "format_version": 1,
        "profile": "t300_v38_modbus",
        **fields,
        "read_plan": [list(identity) for identity in REFERENCE_RANGES],
        "max_gap_seconds": max_gap_seconds,
        "counts": dict(counts),
        "journal_integrity_blocked": integrity_blocked,
        "reference_polls": groups,
        "details_truncated": details_truncated,
        "observed_reference_span_seconds": (
            (last["request_end_monotonic_ns"] - first["request_start_monotonic_ns"])
            / _NS
            if first is not None
            else 0
        ),
        "register_coverage": reference_coverage,
        "observed_core_span_seconds": 0,
        "complete_cycle_count": 0,
        "reference_span_24h_and_two_cycles": False,
        "cycle_analysis_performed": False,
        "cycle_semantics": "not_computed_for_reference_request_profile",
        "limitations": [
            "The reference profile is not analyzed as the legacy 17-read core plan.",
            "Seven completed requests establish plan coverage, not physical operation.",
            "No firmware, register meaning, hygiene outcome or cycle is inferred.",
        ],
    }
