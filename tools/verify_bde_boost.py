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
from itertools import pairwise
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


def _snapshot(data):
    control = data["bde_controls"]
    _check(
        data["profile"] == "lt_zim_16_observed"
        and data["connected"] is True
        and data["last_error"] is None
        and control["blocked"] is False
        and control["storage_error"] is False
        and isinstance(control["enabled"], list)
        and "boost" in control["enabled"]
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


def _operation(data, key, active):
    control = data["bde_controls"]
    receipt = data["bde_boost_operations"][key]
    identifier = receipt["operation_id"]
    _check(
        re.fullmatch("[0-9a-f]{32}", identifier)
        and identifier == control["operation_id"]
        and control["last_setting"] == "boost"
        and control["status"] == "confirmed"
        and control["already_current"] is None
        and all(
            control[field] is None
            for field in (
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
            _check(3.5 <= offset - last <= 6.5 and (i != 1 or offset == 0), "rounds")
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
            # 0208 may precede its 01F8 by up to one second in this export.
            earliest = timing["flag"] + 1000 * offset - 1000
            _check(timing["confirmed"] >= earliest - 0.002, "controller_time")
        followed = controller == new
        for fan in ("supply", "extract"):
            _check(
                0 < _number(row[fan + "_rpm"]) <= 10000
                and row[fan + "_control_raw"] == (10000 if level == 4 else 5200),
                "fans",
            )
    _check(followed, "controller")


def _trial(before, on, off):
    start, counts = _snapshot(before)
    _check(
        before["bde_boost_timer"]["status"] == "off"
        and before["bde_controls"]["status"] in ("idle", "aborted", "confirmed")
        and isinstance(before["integration_version"], str)
        and bool(before["integration_version"]),
        "baseline",
    )
    series = before["bde_boost_series"]
    _check(isinstance(series, str) and re.fullmatch("[0-9a-f]{32}", series), "series")
    seen = {before["bde_controls"]["operation_id"]}
    for key, data, active in (("on", on, True), ("off", off, False)):
        stamp, current = _snapshot(data)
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
    _check(
        3.5 <= longest <= 6.5
        and intervals >= 2
        and intervals * 3.5 <= last_on <= intervals * (longest + 0.000001)
        and max(
            -rows["off"][0]["offset_s"],
            *(b - a for a, b in pairwise(on_times)),
        )
        <= longest + 0.000002,
        "intervals",
    )
    _check(
        on["bde_boost_timer"]["status"] == "active_estimated"
        and on["bde_boost_timer"]["duration_at_start_minutes"] == 30
        and off["bde_boost_timer"]["status"] == "off"
        and run["confirmed_start_minutes"] == run["preset_before_start_minutes"] == 30
        and _counter(run["unmapped_presets_during_run"]) == 0
        and _counter(run["preset_replies_during_run"]) == 1,
        "run",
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
    for name in ("before", "on", "off"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args(argv)
    try:
        reports = [_read(path) for path in (args.before, args.on, args.off)]
    except OSError, KeyError, TypeError, RecursionError, ValueError:
        print("invalid_export")
        return 2
    try:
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
