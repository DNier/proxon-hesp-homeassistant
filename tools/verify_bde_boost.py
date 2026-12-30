"""Compare three local HA diagnostics for one stopped-compressor P2 boost trial.

Only verifies consistency of the exported measurements. Physical panel,
equipment identity and continuous compressor standstill require separate checks.
No HA imports, network, journal access or mutation of the input files.
"""

import argparse
import json
import math
import re
from datetime import datetime
from itertools import combinations, pairwise
from pathlib import Path


class Incomplete(Exception):
    """Fixed reason codes only. Do not copy diagnostic content to the output."""


def _check(condition: bool, reason: str) -> None:
    if not condition:
        raise Incomplete(reason)


def _number(value):
    _check(type(value) in (float, int) and math.isfinite(value), "measurement")
    return value


def _counter(value):
    _check(type(value) is int and value >= 0, "counter")
    return value


def _snapshot(data, setting="boost"):
    control = data["bde_controls"]
    _check(
        data["profile"] == "lt_zim_16_observed"
        and data["connected"] is True
        and data["last_error"] is None
        and control["blocked"] is False
        and control["storage_error"] is False
        and isinstance(control["enabled"], list)
        and setting in control["enabled"]
        and not any(
            data.get(k)
            for k in ("endpoint_history_blocked", "ambiguous_host", "endpoint_conflict")
        ),
        "receiver",
    )
    stamp = datetime.fromisoformat(data["last_valid_received_utc"])
    _check(stamp.tzinfo is not None, "timestamp")
    return stamp, tuple(
        _counter(n)
        for n in (
            control["settings_attempted"],
            control["settings_confirmed"],
            control["bytes_sent"],
            data["application_bytes_sent"],
            data["reconnects"],
            data["clock_bytes_attempted"],
            data["clock_bytes_confirmed"],
        )
    )


def _handoffs(data):
    """Include withheld frames even if the refused attempt sent zero bytes."""
    counts = data["bde_controls"].get("handoff_rejections")
    _check(
        isinstance(counts, dict)
        and counts.keys() <= {"prerequisite", "baseline", "set", "readback"},
        "handoffs",
    )
    for reasons in counts.values():
        _check(
            isinstance(reasons, dict)
            and reasons
            and reasons.keys()
            <= {
                "previous_processing",
                "no_empty_sample",
                "timing_order",
                "pending_input",
                "transport_not_ready",
                "time_budget",
            }
            and all(type(n) is int and n > 0 for n in reasons.values()),
            "handoffs",
        )
    return counts


def _reservations(data):
    """Count even attempts aborted before the first frame was prepared."""
    control = data["bde_controls"]
    count = control.get("reservations_started")
    _check(
        type(count) is int
        and control["settings_confirmed"] <= control["settings_attempted"] <= count,
        "reservations",
    )
    return count


def _reply_counts(data):
    """Only accepted direct replies count, regardless of expiry at export."""
    stats = data.get("statistics")
    _check(isinstance(stats, dict), "reply_counts")
    boost = stats.get("bde_boost_replies")
    duration = stats.get("bde_duration_replies")
    _check(
        type(boost) is int and boost >= 0 and type(duration) is int and duration >= 0,
        "reply_counts",
    )
    return boost, duration


def _deferred_baseline(control):
    """Validate an optional delay attached to this operation's first 019A."""
    if "boost_baseline_wait_us" not in control:
        return False
    wait = control["boost_baseline_wait_us"]
    # Each part was under 1500 us, but their sum exhausted the slot.
    # Both measurements were rounded independently to nanoseconds.
    _check(
        isinstance(wait, dict)
        and wait.keys() == {"before_delivery", "queue"}
        and all(type(n) in (float, int) and 0 <= n <= 1500 for n in wait.values())
        and round(sum(wait.values()), 3) >= 1499.999,
        "baseline_wait",
    )
    return True


def _operation(data, key, active):
    control = data["bde_controls"]
    receipt = data["bde_boost_operations"][key]
    identifier = receipt["operation_id"]
    _check(
        re.fullmatch("[0-9a-f]{32}", identifier)
        and identifier == control["operation_id"]
        and control["last_setting"] == "boost"
        and control["status"] == "confirmed"
        and "abort_step" not in control
        and "abort_reason" not in control
        and control["already_current"] is None
        and all(
            control[field] is None
            for field in (
                "observed",
                "missing_confirmation",
                "resolution",
                "conflict",
                "panel_conflict",
            )
        )
        and control["previous"] is receipt["previous"] is (not active)
        and control["requested"] is receipt["readback"] is active
        and receipt["preset_minutes"] == 30,
        "operation",
    )
    timing = receipt["ms_from_set"]
    preset, previous, ack, flag, readback, confirmed = (
        _number(timing[k])
        for k in (
            "preset",
            "previous",
            "acknowledgement",
            "flag",
            "readback",
            "confirmed",
        )
    )
    _check(
        -30000 <= preset < previous < 0 < ack < flag < readback < confirmed <= 50000
        and previous >= -11000
        and confirmed - readback >= 11.999  # closing frame, rounded to microseconds
        and ack < 60
        and flag <= 22000,
        "timing",
    )
    # BdeWindow requires at least one 4750 ms rotation between triggers.
    # For 1.0, subtract the common 4 ms minimum turnaround. Replies still
    # arrive within 60 ms of the trigger. SET dispatch is within 1.5 + 6 ms.
    # Older captures used immediate dispatch. Keep their original limits.
    events = (preset, previous, 0, readback)
    legacy = data["integration_version"].startswith(("0.", "1.0.0rc"))
    delays = (60, 60, 1.5) if legacy else (56, 56, 3.5)
    deferred = _deferred_baseline(control)
    for i, j in combinations(range(len(events)), 2):
        gap = round(events[j] - events[i], 3)  # integer microsecond precision
        # Only intervals starting at 0195 include the unused baseline slot.
        rotations = j - i + int(i == 0 and deferred)
        _check(gap >= rotations * 4750 - delays[i], "timing")
    return identifier


def _fans(rows, active, timing):
    """Accept a delayed controller response but never a reversal or an RPM guess."""
    _check(len(rows) == 4, "rounds")
    old, new = (3, 4) if active else (4, 3)
    last = _number(rows[0]["offset_s"])
    followed = False
    for i, row in enumerate(rows):
        offset = _number(row["offset_s"])
        if i:
            gap = round(offset - last, 6)
            _check(3.5 <= gap <= 6.5 and (i != 1 or offset == 0), "rounds")
        last = offset
        level = new if i else old
        controller = row["controller"]
        _check(
            row["active"] is (level == 4)
            and row["requested"] == level
            and controller in (old, new)
            and (i > 0 or controller == old)
            and (not followed or controller == new)
            and row["conflicting_inputs"] == []
            and _number(row["compressor_rpm"]) == 0,
            "feedback",
        )
        if controller == new and not followed:
            # After matching 0208 the transaction still needs the following
            # 01F8, 00E1 and 00D7. Its confirmation cannot predate that
            # round's 01F8. Allow only independent microsecond rounding.
            earliest = timing["flag"] + 1000 * offset
            _check(round(earliest - timing["confirmed"], 3) <= 0.002, "controller_time")
        followed = controller == new
        for fan in ("supply", "extract"):
            _check(
                0 < _number(row[fan + "_rpm"]) <= 10000
                and row[fan + "_control_raw"] == (10000 if level == 4 else 5200),
                "fans",
            )
    _check(followed, "controller")
    # Both fans can briefly move in the opposite direction. Compare each
    # second follow-up with its own speed before the flag change.
    for key in ("supply_rpm", "extract_rpm"):
        before, after = rows[0][key], rows[-1][key]
        _check(after > before if active else after < before, "fan_response")


def _off_timer(timer):
    if not isinstance(timer, dict):
        return False
    remaining = timer.get("remaining_minutes")
    return (
        timer["status"] == "off"
        and type(remaining) is int
        and remaining == 0
        and "duration_at_start_minutes" not in timer
    )


_REQUIRED = {
    "intensive_ventilation",
    "operating_mode",
    "target_temperature",
    "compressor_rpm",
    "raw_006c",
    "fan_level",
    "raw_0208",
    "controller_fan_level",
    "fan_supply_rpm",
    "fan_extract_rpm",
    "fan_supply_control",
    "fan_extract_control",
}


def _comfort_feedback(data, active):
    """Check current Comfort mode and fans, independently of the setting tested."""
    control = data["bde_controls"]
    fresh = data["fresh_keys"]
    rejected = control.get("rejected_inputs", [])
    menu = control.get("panel_options")
    state = data.get("bde_boost_fan_state")
    expected_level = 4 if active else 3
    _check(
        isinstance(fresh, list)
        and _REQUIRED.issubset(fresh)
        and isinstance(rejected, list)
        and _REQUIRED.isdisjoint(rejected)
        and isinstance(menu, dict)
        and menu.get("mode") == "comfort"
        and isinstance(state, dict)
        and type(state.get("requested")) is int
        and state["requested"] == expected_level
        and type(state.get("controller")) is int
        and state["controller"] == expected_level
        and state.get("controller_basis") == "reported_status_word"
        and all(
            data["fan_control"][fan]["status"]
            in ("incomplete_curve", "no_matching_stage", "matched_stage")
            and data["fan_control"][fan]["raw_control"] == (10000 if active else 5200)
            for fan in ("supply", "extract")
        ),
        "fresh_feedback",
    )


def _current_feedback(data, active, timing=None):
    """Stored edge samples cannot vouch for the state at a later export."""
    _comfort_feedback(data, active)
    # These are short-lived observations. They may expire well before
    # export, unlike the receipts bound to the exact pair of flag edges.
    for key, field, expected in (
        ("bde_boost_readback", "active", active),
        ("bde_boost_duration_readback", "minutes", 30),
        ("bde_mode_readback", "mode", "comfort"),
        ("bde_target_readback", "temperature_c", 21.0),
    ):
        reply = data[key]
        if reply is not None:
            _check(
                isinstance(reply, dict)
                and type(reply["age_seconds"]) is int
                and 0 <= reply["age_seconds"] < 30
                and type(reply[field]) is type(expected)
                and reply[field] == expected,
                "readback",
            )
    # 0192 and 019D may have been sampled while the controller was still
    # catching up. Compare only replies definitely newer than the completed
    # operation. Both displayed ages are truncated to whole seconds.
    anchor = data["bde_boost_readback"]
    for key in (
        "bde_controller_fan_level_readback",
        "bde_requested_fan_level_readback",
    ):
        reply = data[key]
        if reply is None:
            continue
        _check(isinstance(reply, dict), "readback")
        age, level = reply.get("age_seconds"), reply.get("level")
        _check(
            type(age) is int
            and 0 <= age < 30
            and type(level) is int
            and level in (2, 3, 4),  # Direct 0192/019D replies on this P2.
            "readback",
        )
        if timing is None:
            continue
        # An isolated, confirmed 019A exchange on the same connection is
        # already required. Its expiry gives a lower bound, even though
        # the exact age can no longer be recovered from this export.
        reference_age = 30 if anchor is None else anchor["age_seconds"]
        minimum_gap = (reference_age - age - 1) * 1000
        if minimum_gap > timing["confirmed"] - timing["readback"] + 0.001:
            _check(level == (4 if active else 3), "readback")
    timer = data["bde_boost_timer"]
    if "preset_readback_minutes" in timer:
        _check(
            type(timer["preset_readback_minutes"]) is int
            and timer["preset_readback_minutes"] == 30,
            "readback",
        )


def _baseline_status(data):
    """Distinguish a resolved old boost attempt from an outstanding one.

    A passive reconciliation leaves the old journal outcome intact. Require
    the current OFF observation independently of what the old command asked
    for. The receiver check, series identity and new operation IDs still apply.
    """
    control = data["bde_controls"]
    if control["status"] in ("idle", "aborted", "confirmed"):
        return control["resolution"] is None and control["observed"] is None
    if control["status"] != "unconfirmed":
        return False
    fresh = data["fresh_keys"]
    return (
        control["last_setting"] == "boost"
        and isinstance(control["operation_id"], str)
        and re.fullmatch("[0-9a-f]{32}", control["operation_id"]) is not None
        and type(control["requested"]) is bool
        and control["previous"] is (not control["requested"])
        and control["missing_confirmation"]
        in ("unknown", "acknowledgement", "readback", "cyclic_values")
        and control["resolution"] == "passive"
        and control["observed"] is False
        and control["panel_conflict"] is None
        and control.get("rejected_inputs", []) == []
        and isinstance(fresh, list)
        and _REQUIRED.issubset(fresh)
    )


def _compressor(reports, on_reports=None):
    """Require one stopped 051C in each flag round, including between exports."""
    rounds = []
    baseline = None
    for data in reports:
        counts = data.get("bde_boost_compressor")
        _check(isinstance(counts, dict), "compressor")
        total, running, unknown = (
            counts.get(k) for k in ("rounds", "running", "unverified")
        )
        _check(
            counts.get("latest_stopped") is True
            and all(type(n) is int and n >= 0 for n in (total, running, unknown))
            and total > running + unknown,
            "compressor",
        )
        if baseline is None:
            baseline = running, unknown
        _check((running, unknown) == baseline, "compressor")
        rounds.append(total)
    if on_reports is None:
        return
    # Each edge requires its two follow-up reports. Neither completed
    # export can borrow the other direction's observations.
    _check(
        all(b - a >= 3 for a, b in pairwise(rounds))
        and rounds[2] - rounds[0] >= on_reports + 3,
        "compressor",
    )


def _trial_context(reports, on_reports=None):
    """Reject changes even if the original values had returned by export."""
    fields = {
        "operating_mode",
        "target_temperature",
        "raw_006c",
        "fan_supply_rpm",
        "fan_extract_rpm",
    }
    baseline = None
    steady = []
    changes = []
    for data in reports:
        state = data.get("bde_boost_trial_context")
        counters = state.get("interruptions") if isinstance(state, dict) else None
        _check(
            isinstance(counters, dict)
            and counters.keys() == fields
            and all(type(n) is int and n >= 0 for n in counters.values())
            and state.get("unconfirmed") == []
            and (baseline is None or baseline == counters),
            "trial_context",
        )
        baseline = counters
        steady.append(state.get("steady_boost"))
        changes.append(state.get("flag_changes"))

    # A complete manual ON/OFF before the first HA request leaves the
    # series intact and gets overwritten by the two later HA fan traces.
    # Ignore changes before the first export, then require exactly one per leg.
    _check(any(n is not None for n in changes), "historical_evidence")
    _check(
        all(type(n) is int and n >= 0 for n in changes)
        and all(current == previous + 1 for previous, current in pairwise(changes)),
        "flag_changes",
    )

    # Each subsequent flag closes the previous round. Before the new ON
    # edge these counters may refer to a different run.
    _check(any(item is not None for item in steady), "historical_evidence")
    for i, item in enumerate(steady):
        _check(
            isinstance(item, dict)
            and type(item.get("rounds")) is int
            and type(item.get("unverified")) is int
            and 0 <= item["unverified"] <= item["rounds"]
            and (i == 0 or item["unverified"] == 0),
            "steady_boost",
        )
    if on_reports is not None:
        _check(
            steady[2]["rounds"] == on_reports - 3
            and steady[1]["rounds"] <= max(0, steady[2]["rounds"] - 1),
            "steady_boost",
        )

    # Each new flag closes one previous round. Between two OFF exports the
    # remainder after subtracting closed OFF rounds must match the ON timer.
    rows = [r["bde_boost_trial_context"].get("steady_off") for r in reports]
    _check(any(row is not None for row in rows), "historical_evidence")
    totals = [r["bde_boost_compressor"]["rounds"] for r in reports]
    closed = []
    for row, total in zip(rows, totals, strict=True):
        _check(
            isinstance(row, dict)
            and type(row.get("rounds")) is int
            and type(row.get("unverified")) is int
            and 0 <= row["unverified"] <= row["rounds"] < total
            and row["unverified"] == rows[0]["unverified"]
            and row.get("open_conflict") is False,
            "steady_off",
        )
        closed.append(row["rounds"])
    if on_reports is None:
        return
    seen = totals[1] - totals[0] - (closed[1] - closed[0]) + 1
    _check(
        closed[1] > closed[0]
        and closed[2] - closed[1] >= 2
        and 3 <= seen <= on_reports
        and steady[1]["rounds"] == max(0, seen - 4)
        and totals[2] - totals[0] - (closed[2] - closed[0]) == on_reports,
        "steady_off",
    )


def _opening(reports):
    before = reports[0]
    start, counts = _snapshot(before)
    # Older trios may only show the edge traces or the final fan levels.
    _check(
        all(
            any(key in data for data in reports)
            for key in ("bde_boost_fan_state", "bde_boost_trial_context")
        ),
        "historical_evidence",
    )
    boost_replies, preset_replies = _reply_counts(before)
    refused = _handoffs(before)
    reservations = _reservations(before)
    _check(
        _off_timer(before["bde_boost_timer"])
        and _baseline_status(before)
        and isinstance(before["integration_version"], str)
        and bool(before["integration_version"]),
        "baseline",
    )
    series = before["bde_boost_series"]
    _check(isinstance(series, str) and re.fullmatch("[0-9a-f]{32}", series), "series")
    return start, counts, boost_replies, preset_replies, refused, reservations, series


def _baseline(before):
    """Check only the first saved export, never authorize a command."""
    reports = (before,)
    _opening(reports)
    _current_feedback(before, False)
    _compressor(reports)
    _trial_context(reports)


def _trial(before, on, off):
    reports = (before, on, off)
    start, counts, boost_replies, preset_replies, refused, reservations, series = (
        _opening(reports)
    )
    seen = {before["bde_controls"]["operation_id"]}
    for key, data, active in (("on", on, True), ("off", off, False)):
        stamp, current = _snapshot(data)
        _check(_handoffs(data) == refused, "handoffs")
        _check(data["bde_boost_series"] == series, "series")
        _check(stamp > start, "timestamp")
        _check(
            data["integration_version"] == before["integration_version"]
            and data["bde_controls"]["enabled"] == before["bde_controls"]["enabled"],
            "configuration",
        )
        # A preset read, a prior state read, one SET and a direct readback.
        delta = tuple(n - p for p, n in zip(counts, current, strict=True))
        _check(delta == (1, 1, 47, 47, 0, 0, 0), "counters")
        # A redundant 019A reply with the same value does not break the
        # flag series or change HA's sent bytes. Check both directions.
        boost_replies += 2  # 019A before SET and direct readback afterwards
        preset_replies += 1  # 0195 preset
        _check(_reply_counts(data) == (boost_replies, preset_replies), "reply_counts")
        reservations += 1
        _check(_reservations(data) == reservations, "reservations")
        start, counts = stamp, current
        operation = _operation(data, key, active)
        _check(operation not in seen, "operation_id")
        seen.add(operation)
        _fans(
            data["bde_boost_fan_response"][key],
            active,
            data["bde_boost_operations"][key]["ms_from_set"],
        )
    for name in ("bde_boost_operations", "bde_boost_fan_response"):
        _check(
            set(on[name]) == {"on"}
            and set(off[name]) == {"on", "off"}
            and off[name]["on"] == on[name]["on"],
            "pair",
        )
    run = off["bde_boost_last_run"]
    # Independent counters and fan rows share the two flag edges. Each
    # relative time is rounded separately to one microsecond on export.
    rows = off["bde_boost_fan_response"]
    duration = _number(run["first_on_to_first_off_s"])
    last_on = _number(run["first_on_to_last_on_s"])
    span = _number(run["preceding_off_to_first_off_s"])
    _check(
        rows["on"][-1]["offset_s"] <= last_on < duration < span
        and abs(span - duration + rows["on"][0]["offset_s"]) <= 0.000002
        and abs(duration - last_on + rows["off"][0]["offset_s"]) <= 0.000002,
        "duration",
    )
    longest = _number(run["longest_flag_interval_s"])
    intervals = _counter(run["on_reports"]) - 1
    # The last two rounds after OFF are outside the measured run.
    on_times = [row["offset_s"] for row in rows["on"]]
    known_max = max(
        -rows["off"][0]["offset_s"],
        *(b - a for a, b in pairwise(on_times)),
    )
    # The ON rows cover exactly the first two intervals. If the reported
    # maximum wasn't seen there or at either edge it must fit in the rest.
    unseen = intervals - 2
    unseen_span = round(last_on - on_times[-1], 6)
    _check(
        3.5 <= longest <= 6.5
        and unseen >= 0
        and unseen * 3.5 <= unseen_span <= unseen * (longest + 0.000001)
        and known_max <= longest + 0.000002
        and (
            longest <= known_max + 0.000002
            or (unseen > 0 and unseen_span + 0.000002 >= (unseen - 1) * 3.5 + longest)
        ),
        "intervals",
    )
    timer = on["bde_boost_timer"]
    _check(isinstance(timer, dict), "run")
    remaining = timer.get("remaining_minutes")
    _check(
        timer["status"] == "active_estimated"
        and timer["duration_at_start_minutes"] == 30
        and type(remaining) is int
        and 1 <= remaining <= 30
        and _off_timer(off["bde_boost_timer"])
        and run["confirmed_start_minutes"] == run["preset_before_start_minutes"] == 30
        and _counter(run["unmapped_presets_during_run"]) == 0
        and _counter(run["preset_replies_during_run"]) == 1,
        "run",
    )
    # Express both commands on the first ON flag's time axis. A confirmed
    # start binds only if SET followed the preceding OFF flag. The ON export
    # precedes the OFF preset reply and already contains both follow-ups.
    # Each relative time was rounded independently to one microsecond.
    operations = off["bde_boost_operations"]
    start = operations["on"]["ms_from_set"]
    stop = operations["off"]["ms_from_set"]
    first_off_reply = duration * 1000 + stop["preset"] - stop["flag"]
    earliest_export = max(
        (30 - remaining) * 60000,
        on_times[-1] * 1000,
        start["confirmed"] - start["flag"],
    )
    _check(
        round(start["flag"] + on_times[0] * 1000, 3) <= 0.001
        and round(earliest_export - first_off_reply, 3) <= 0.002,
        "run_time",
    )
    _current_feedback(before, False)
    _current_feedback(on, True, start)
    _current_feedback(off, False, stop)
    _compressor(reports, run["on_reports"])
    _trial_context(reports, run["on_reports"])
    # These are the two distinct 0195 pre-reads in the same trial.
    # The second belongs to the ON phase, before the stop command.
    _check(
        off.get("bde_boost_preset_comparison")
        == {"before": "observed_30", "last_during": "observed_30"},
        "preset_comparison",
    )
    # Older series have no duration comparison. Where present, require a
    # consistent export generation and cross-check the unrounded finding
    # against both rounded bounds. Equality may hide a sub-microsecond gap.
    field = "bde_boost_duration_comparison"
    if any(field in report for report in (before, on, off)):
        comparison = off.get(field)
        _check(
            field in before
            and field in on
            and on[field] is None
            and isinstance(comparison, dict)
            and comparison.get("basis") == "confirmed_start"
            and _counter(comparison.get("minutes")) == 30
            and comparison.get("during") == "matching"
            and (
                (comparison.get("result") == "shorter" and span <= 1800)
                or (
                    comparison.get("result") == "compatible" and last_on <= 1800 <= span
                )
                or (comparison.get("result") == "longer" and last_on >= 1800)
            ),
            "duration_comparison",
        )


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _read(path):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 64 * 1024 * 1024
    ):
        raise ValueError
    report = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    data = report["data"]
    if not isinstance(data, dict) or "bde_controls" not in data:
        raise ValueError
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Inspect only the first saved export before a trial.",
    )
    parser.add_argument("before", type=Path)
    parser.add_argument("on", type=Path, nargs="?")
    parser.add_argument("off", type=Path, nargs="?")
    args = parser.parse_args(argv)
    if args.baseline and (args.on or args.off):
        parser.error("--baseline takes only the before export")
    if not args.baseline and not (args.on and args.off):
        parser.error("provide before, on and off exports or use --baseline")
    paths = (args.before,) if args.baseline else (args.before, args.on, args.off)
    try:
        reports = [_read(path) for path in paths]
    except OSError, KeyError, TypeError, RecursionError, ValueError:
        print("invalid_export")
        return 2
    try:
        if args.baseline:
            _baseline(reports[0])
            print("consistent_baseline reception_and_panel_separate")
            return 0
        _trial(*reports)
    except Incomplete as exc:
        print("incomplete", str(exc))
        return 1
    except KeyError, TypeError, IndexError, ValueError, OverflowError, RecursionError:
        print("incomplete fields")
        return 1
    print("consistent_measurements panel_check_separate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
