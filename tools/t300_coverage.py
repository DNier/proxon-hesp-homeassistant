"""Count actual T300 journal register observations, without HA or device I/O.

Source membership and a successful backend response do not establish a decoded
entity, physical meaning, supported write, original frame or verified CRC. Use
the strict journal reader before calling this streaming receipt summarizer.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta

if __package__:
    from .t300_cycles import READ_PLAN
else:
    from t300_cycles import READ_PLAN

SOURCE_REVISION = "d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8"
SOURCE_URL = f"https://github.com/zathras777/t300/tree/{SOURCE_REVISION}"
CORE_IDENTITIES = frozenset(
    (function, address) for function, address, _, _ in READ_PLAN
)

# Explicit direct, zero-based addresses from the pinned Python definitions and
# register notes. No GLT/FWT conversion, inferred offsets or neighbouring words.
EXPECTED66 = frozenset(
    [
        (3, address)
        for address in (
            0,
            1,
            2,
            3,
            4,
            5,
            6,
            9,
            10,
            11,
            12,
            24,
            25,
            26,
            27,
            28,
            29,
            30,
            31,
            33,
            34,
            35,
            36,
            37,
            38,
            39,
            50,
            51,
            52,
            65,
            81,
            88,
            89,
            90,
            91,
            92,
            200,
            201,
            202,
            203,
            204,
            205,
            206,
        )
    ]
    + [
        (4, address)
        for address in (
            11,
            12,
            13,
            14,
            15,
            16,
            17,
            19,
            22,
            23,
            24,
            25,
            26,
            27,
            28,
            29,
            38,
            48,
            59,
            60,
            65,
            79,
            81,
        )
    ]
)

# Runtime mirror, checked against the real HA implementation by a harness test.
# Cadences are earliest retry-free next attempts, not guaranteed freshness.
CANDIDATE_GROUPS = {
    "legionella_config": (900, ((3, 25),)),
    "clock": (60, tuple((3, address) for address in range(200, 207)) * 2),
    "auxiliary_temperature": (30, ((4, 17),)),
    "valve_diagnostic": (30, ((4, 22),)),
    "defrost_diagnostic": (30, ((4, 19),)),
    "defrost_counter": (60, ((4, 65),)),
    "legionella_elapsed": (60, ((4, 59), (4, 60), (4, 59), (4, 60))),
    "valve_temperature_candidate": (30, ((4, 29),)),
    "d_settings": (3600, tuple((3, address) for address in (3, 6, 9, 10, 11, 12))),
    "pv_settings": (3600, tuple((3, address) for address in (88, 89, 90, 91))),
    "fan_settings": (3600, tuple((3, address) for address in (4, 5, 50, 92))),
    "thermal_settings": (
        3600,
        tuple((3, address) for address in (26, 27, 28, 29, 30, 31, 35, 52, 65)),
    ),
    "defrost_pressure_settings": (3600, ((3, 33), (3, 34))),
    "interface_settings": (3600, ((3, 24), (3, 51), (3, 81))),
    "serial_settings": (3600, ((3, 36), (3, 37), (3, 38))),
    "unassigned_heat_e": (60, ((4, 23),)),
    "alternate_target": (60, ((4, 79),)),
    "heater_counter": (300, ((4, 48),)),
}
_MAX_RECEIPTS = 100_000
_MAX_NS = (1 << 63) - 1
_SENTINELS = frozenset({0xFFFE, 0xFFFF})


def _integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("invalid_coverage_receipt")
    return value


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError("invalid_coverage_timestamp")
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid_coverage_timestamp") from None
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("invalid_coverage_timestamp")
    return value


def _empty(identity, selected, groups):
    return {
        "function": identity[0],
        "address": identity[1],
        "in_source_expectation": identity in EXPECTED66,
        "core": identity in CORE_IDENTITIES,
        "selected": identity in selected,
        "candidate_groups": groups,
        "attempted": 0,
        "backend_validated_responses": 0,
        "backend_success": 0,
        "error": 0,
        "sentinel": 0,
        "non_sentinel_success": 0,
        "first_request_start_utc": None,
        "last_request_end_utc": None,
        "max_gap_seconds": None,
        "time_axis_breaks": 0,
    }


def _identities(pairs):
    return [
        {"function": function, "address": address}
        for function, address in sorted(pairs)
    ]


def analyze_coverage(
    receipts: Iterable[dict], *, selected_groups, integrity_blocked: bool = False
) -> dict:
    """Count receipt identities, never infer them from flattened group results.

    Counts overlap: a sentinel can be a backend success, and validated words may
    coexist with an interpretation error. ``backend_success`` requires no error;
    ``non_sentinel_success`` additionally excludes 0xFFFE/0xFFFF. These counters
    still make no claim that any physical interpretation has been validated.
    """
    if (
        type(integrity_blocked) is not bool
        or not isinstance(selected_groups, (list, tuple))
        or len(selected_groups) > 32
        or any(
            not isinstance(group, str) or not 1 <= len(group) <= 64
            for group in selected_groups
        )
        or len(set(selected_groups)) != len(selected_groups)
    ):
        raise ValueError("invalid_coverage_selection")
    unknown = sorted(set(selected_groups) - CANDIDATE_GROUPS.keys())
    selected = set(CORE_IDENTITIES)
    membership = {}
    for group, (_interval, pairs) in CANDIDATE_GROUPS.items():
        for pair in set(pairs):
            membership.setdefault(pair, []).append(group)
            if group in selected_groups:
                selected.add(pair)
    stats = {
        pair: _empty(pair, selected, sorted(membership.get(pair, [])))
        for pair in EXPECTED66
    }
    previous = {}
    receipt_count = 0
    for row in receipts:
        receipt_count += 1
        if receipt_count > _MAX_RECEIPTS:
            raise ValueError("coverage_receipt_limit")
        function = _integer(row["function"], 3, 4)
        address = _integer(row["address"], 0, 65535)
        _integer(row["count"], 1, 1)
        pair = function, address
        words, error = row["words"], row["error"]
        backend = row["backend_validated_response"]
        if (
            type(backend) is not bool
            or backend != (words is not None)
            or (error is not None and not isinstance(error, str))
            or (words is None and error is None)
            or (words is not None and (type(words) is not list or len(words) != 1))
        ):
            raise ValueError("invalid_coverage_receipt")
        word = None if words is None else _integer(words[0], 0, 65535)
        start = _integer(row["request_start_monotonic_ns"], 0, _MAX_NS)
        _integer(row["request_end_monotonic_ns"], start, _MAX_NS)
        first = _stamp(row["request_start_utc"])
        last = _stamp(row["request_end_utc"])
        capture = row["capture_id"]
        if not isinstance(capture, str) or not 1 <= len(capture) <= 128:
            raise ValueError("invalid_coverage_capture")
        if pair not in stats:
            stats[pair] = _empty(pair, selected, sorted(membership.get(pair, [])))
        stat = stats[pair]
        stat["attempted"] += 1
        stat["backend_validated_responses"] += backend
        success = backend and error is None
        stat["backend_success"] += success
        stat["error"] += error is not None
        sentinel = backend and word in _SENTINELS
        stat["sentinel"] += sentinel
        stat["non_sentinel_success"] += success and not sentinel
        if stat["first_request_start_utc"] is None:
            stat["first_request_start_utc"] = first
        stat["last_request_end_utc"] = last
        if pair in previous:
            previous_capture, previous_start = previous[pair]
            if capture != previous_capture or start < previous_start:
                stat["time_axis_breaks"] += 1
            else:
                gap = (start - previous_start) / 1_000_000_000
                stat["max_gap_seconds"] = max(stat["max_gap_seconds"] or 0, gap)
        previous[pair] = capture, start
    attempted = {pair for pair, stat in stats.items() if stat["attempted"]}
    succeeded = {pair for pair, stat in stats.items() if stat["backend_success"]}
    nonsentinel = {pair for pair, stat in stats.items() if stat["non_sentinel_success"]}
    return {
        "coverage_format_version": 1,
        "scope": "raw_register_receipt_observations_only",
        "source_expectation": {
            "source_url": SOURCE_URL,
            "source_revision": SOURCE_REVISION,
            "namespace": "direct_t300_modbus",
            "address_basis": 0,
            "identity_count": len(EXPECTED66),
        },
        "selected_groups": list(selected_groups),
        "unknown_selected_groups": unknown,
        "journal_integrity_blocked": integrity_blocked,
        "selection_mapping_complete": not unknown,
        "counts": {
            "receipt_count": receipt_count,
            "source_identities": len(EXPECTED66),
            "selected_identities": len(selected),
            "attempted_source_identities": len(attempted & EXPECTED66),
            "backend_successful_source_identities": len(succeeded & EXPECTED66),
            "non_sentinel_successful_source_identities": len(nonsentinel & EXPECTED66),
            "selected_but_not_attempted": len(selected - attempted),
            "unselected": len(EXPECTED66 - selected),
        },
        "selected_but_not_attempted": _identities(selected - attempted),
        "selected_without_non_sentinel_success": _identities(selected - nonsentinel),
        "unselected": _identities(EXPECTED66 - selected),
        "observed_unselected": _identities((attempted & EXPECTED66) - selected),
        "unexpected_observed": _identities(attempted - EXPECTED66),
        "registers": [stats[pair] for pair in sorted(stats)],
        "semantics": {
            "selected_but_not_attempted": (
                "No saved receipt for a selected identity. Rejected, lost or "
                "truncated receipts can hide real API invocations; this is not "
                "evidence that no request or physical transmission occurred."
            ),
            "max_gap_seconds": (
                "Consecutive request starts for this identity on the same capture's "
                "monotonic axis, in journal order; capture changes or regressions "
                "break comparison. None means no comparable pair."
            ),
            "first_last_utc": (
                "First invocation start and last invocation end in journal order; "
                "UTC clock steps can reverse their chronological order."
            ),
            "sampling": (
                "Selection and source membership describe plans. Counts report "
                "only saved attempts; they do not prove fixed cadence, continuous "
                "coverage or representative device states. Unknown groups leave "
                "selection classification incomplete. Journal issues retain "
                "observed counts but block complete-coverage claims."
            ),
            "validation": (
                "Backend-valid register words, including sentinels, are not "
                "validated units, decoded entities, physical measurements, "
                "supported writes or original CRC-verified wire frames."
            ),
        },
    }
