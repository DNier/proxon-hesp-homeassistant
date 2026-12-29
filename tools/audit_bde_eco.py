"""Audit P2 level selection, requests and controller feedback in HA exports.

Each file stands alone. observed counts all windows and distinct_utc counts
exact receipt times per observation or comparison. Times are private. Compare
only the latest preceding report in wire order within a rotation. Commands,
actual airflow, Auto and the origin of a change cannot be inferred.
If both clocks are present, both must support the comparison. Receipts in
one millisecond with different UTC times are excluded from distinct_utc
but retain their individual age limits.

In direct_vs_previous the first number is the panel reply and the second
is the preceding 0208 (0192) or 00E1 (019D and 0196). The stored selection
0196 can differ from the request. Pairs at_request and at_controller describe
different sampling points and must not be added as independent changes.
extra_requests counts additional 00E1 reports after the first since a
regular 01F8, within the same fresh Eco context. This counts wire events,
not menu actions. Direct mode/boost replies can veto but never supply context.
"""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from custom_components.proxon_hesp.bde_display import (
    MAX_SOURCE_AGE,
    P2_CONTEXT_FAN_WORDS,
    P2_CONTROLLER_FAN_LEVELS,
)
from custom_components.proxon_hesp.hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    Decoder,
)
from tools.audit_bde_boost import ROTATION_MS, _segments
from tools.audit_bde_modes import DIRECT as DIRECT_MODE
from tools.audit_bde_modes import FLAGS, MODE, UNKNOWN
from tools.audit_p2_clock import _chunks
from tools.frame_observations import frames
from tools.inventory_capture import inventory

REQUEST = "118000/0x00E1/2"
STATUS = "224000/0x0208/4"
STORED = "124000/0x0196/2"
DIRECT_BOOST = "124000/0x019A/1"
DIRECT = {f"124000/0x{dp:04X}/2": key for dp, key in BDE_FAN_POINTS.items()}
POINTS = {
    MODE: "operating_mode",
    FLAGS: "intensive_ventilation",
    REQUEST: "fan_level",
    STATUS: "controller_fan_level",
    DIRECT_MODE: BDE_MODE_KEY,
    DIRECT_BOOST: BDE_BOOST_KEY,
    **DIRECT,
}
ROUTES = {point.rsplit("/", 1)[0]: point for point in POINTS}


class _Sample(NamedTuple):
    ms: int
    utc: int | None  # Unambiguous timestamp for distinct_utc.
    point: str
    value: str
    received_utc: int | None  # Exact completion time, also in a shared ms.


def _fresh(sample, ms, utc, limit):
    if not 0 <= ms - sample.ms <= limit:
        return False
    if utc is None or sample.received_utc is None:
        return utc is sample.received_utc
    return 0 <= utc - sample.received_utc <= limit * 1000


def _decode(point, raw, mode, ms, utc):
    # No derived/held levels or context words requiring valves, RPM or drives.
    if point == STATUS:
        if raw in P2_CONTEXT_FAN_WORDS:
            return None
        if raw in P2_CONTROLLER_FAN_LEVELS:
            if (
                mode
                and mode.value == "eco_winter"
                and _fresh(mode, ms, utc, MAX_SOURCE_AGE * 1000)
            ):
                return str(P2_CONTROLLER_FAN_LEVELS[raw])
            return None
    if point == FLAGS and raw == "ffffffff":
        return None
    value = Decoder._value(POINTS[point], bytes.fromhex(raw))
    if value is None:
        return None
    if point in (FLAGS, DIRECT_BOOST):
        return "on" if value else "off"
    return str(value)


def _observe(item, recent, add):
    """Previous replies never supply missing regular telemetry."""
    key = item.point
    mode, boost, request, status = (
        recent.get(k) for k in (MODE, FLAGS, REQUEST, STATUS)
    )
    if key == DIRECT_MODE:
        if mode and mode.value != item.value:
            recent.clear()
        return
    if key == DIRECT_BOOST:
        if boost and boost.value != item.value:
            recent.pop(FLAGS)
            recent.pop("since_flags", None)
        return
    if key in DIRECT:
        dp = key.split("/")[1][2:]
        previous = status if dp == "0192" else request
        if previous:
            pair = f"{item.value}/{previous.value}"
            add("direct_vs_previous", f"{dp} {pair}", previous.utc, item.utc)
            if mode and key == STORED:
                add(
                    "selection_vs_request",
                    f"{mode.value} {pair}",
                    mode.utc,
                    previous.utc,
                    item.utc,
                )
        if mode and request and status and boost:
            add(
                "direct_context",
                f"{dp}={item.value} {mode.value} boost={boost.value} "
                f"request={request.value} controller={status.value}",
                mode.utc,
                boost.utc,
                request.utc,
                status.utc,
                item.utc,
            )
        return
    if key == MODE and (mode is None or item.value != mode.value):
        recent.clear()
    if key == FLAGS:
        recent.pop("since_flags", None)
    if key == REQUEST and mode and boost and mode.value in ("eco_summer", "eco_winter"):
        prior = recent.get("since_flags")
        if prior:
            add(
                "extra_requests",
                f"{mode.value} boost={boost.value} from={prior.value} to={item.value}",
                mode.utc,
                boost.utc,
                prior.utc,
                item.utc,
            )
        recent["since_flags"] = item
    if key in (REQUEST, STATUS) and mode and boost:
        previous = recent.get(key)
        req, ctrl = (item, status) if key == REQUEST else (request, item)
        if req and ctrl:
            kind = "request" if key == REQUEST else "controller"
            context = (
                f"{mode.value} boost={boost.value} "
                f"request={req.value} controller={ctrl.value}"
            )
            add(f"at_{kind}", context, mode.utc, boost.utc, req.utc, ctrl.utc)
            if previous and previous.ms < item.ms and previous.value != item.value:
                add(
                    f"{kind}_changes",
                    f"{context} from={previous.value}",
                    previous.utc,
                    mode.utc,
                    boost.utc,
                    req.utc,
                    ctrl.utc,
                )
    recent[key] = item


def _scan(batch, counts, add):
    # Match the completing chunk by index. Milliseconds alone can merge
    # separate reads on opposite sides of the comparison deadline.
    indexed = [{"elapsed_ms": i, "hex": chunk["hex"]} for i, chunk in enumerate(batch)]
    report = inventory(indexed, include_frame_observations=True)
    receipts = {}
    for chunk in batch:
        ms, utc = chunk["elapsed_ms"], chunk["utc"]
        if receipts.setdefault(ms, utc) != utc:
            receipts[ms] = None
    skipped = 0
    recent = {}
    winter_status = False
    for row in frames(report):
        if row["unparsed_bytes_before"] != skipped:
            counts["framing_breaks"] += 1
            skipped = row["unparsed_bytes_before"]
            recent.clear()
        identity = row["identity"]
        chunk = batch[row["elapsed_ms"]]
        stamp, received = chunk["elapsed_ms"], chunk["utc"]
        utc = receipts[stamp]
        if row["dp"] in BDE_FAN_POINTS:
            add("inventory", identity, utc)
        point = ROUTES.get(identity.rsplit("/", 1)[0])
        if point is None:
            continue
        if point != identity:
            add("unexpected_length", identity, utc)
            recent.clear()
            continue
        recent = {
            k: v for k, v in recent.items() if _fresh(v, stamp, received, ROTATION_MS)
        }
        if (
            winter_status
            and STATUS in recent
            and (
                MODE not in recent
                or not all(
                    _fresh(recent[k], stamp, received, MAX_SOURCE_AGE * 1000)
                    for k in (MODE, STATUS)
                )
            )
        ):
            recent.pop(STATUS)
        raw = row["payload_hex"]
        if point == STATUS:
            winter_status = raw in P2_CONTROLLER_FAN_LEVELS
        value = _decode(point, raw, recent.get(MODE), stamp, received)
        add("values", f"{identity} {value or UNKNOWN}", utc)
        if value is None:
            if point in (MODE, DIRECT_MODE):
                recent.clear()
            if point == DIRECT_BOOST:
                recent.pop(FLAGS, None)
            if point in (REQUEST, FLAGS, DIRECT_BOOST):
                recent.pop("since_flags", None)
            recent.pop(point, None)
            continue
        _observe(_Sample(stamp, utc, point, value, received), recent, add)


def audit(paths: list[Path], source: str = "passive") -> dict:
    return audit_windows(_chunks(path, source) for path in paths)


def audit_windows(captures: Iterable[list[dict]]) -> dict:
    """Return aggregates, never dates, capture identifiers or raw payloads."""
    counts = dict.fromkeys(("captures", "empty", "receive_gaps", "framing_breaks"), 0)
    groups = (
        "inventory",
        "values",
        "unexpected_length",
        "direct_vs_previous",
        "selection_vs_request",
        "direct_context",
        "at_request",
        "at_controller",
        "request_changes",
        "controller_changes",
        "extra_requests",
    )
    observed = {group: Counter() for group in groups}
    distinct = {group: defaultdict(set) for group in groups}
    windows = set()

    def add(group, key, *times):
        observed[group][key] += 1
        if None not in times:
            distinct[group][key].add(times)

    for chunks in captures:
        if not chunks:
            counts["empty"] += 1
            continue
        counts["captures"] += 1
        windows.add(
            hashlib.sha256(json.dumps(chunks, sort_keys=True).encode()).digest()
        )
        for batch in _segments(chunks, counts, precise=True):
            _scan(batch, counts, add)
    return {
        **counts,
        "distinct_windows": len(windows),
        "observed": observed,
        "distinct_utc": {
            group: {key: len(times) for key, times in values.items()}
            for group, values in distinct.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", choices=("passive", "event", "capture"), default="passive"
    )
    parser.add_argument("exports", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        report = audit(args.exports, args.source)
    except OSError, ValueError, KeyError, TypeError, OverflowError:
        parser.error("Cannot read the selected HA capture and timing data")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
