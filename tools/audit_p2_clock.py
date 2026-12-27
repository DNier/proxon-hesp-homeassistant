"""Audit P2 calendar reception in local HA exports, without device access.

Each file is replayed separately. Overlapping windows count repeatedly.
Intervals use elapsed_ms (fallback received_utc) of the chunk completing
a frame, never the displayed clock. A compatible pair
means two distinct receipts less than 300 s apart with local minute progression
within one minute of elapsed time. This does not establish synchronization,
timezone or cause of a jump. Only gaps bounded by receipts are counted.
"""

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median, quantiles

from custom_components.proxon_hesp.hesp.decoder import Decoder, decode_calendar

GAP = 300


def _intervals(seconds):
    """Inclusive linear percentiles using all within-capture intervals."""
    p95 = None
    if seconds:
        p95 = quantiles(seconds, n=20, method="inclusive")[-1]
    return {
        "count": len(seconds),
        "p50": round(median(seconds), 6) if seconds else None,
        "p95": round(p95, 6) if p95 is not None else None,
        "max": round(max(seconds), 6) if seconds else None,
        "at_least_300s": sum(s >= GAP for s in seconds),
    }


def _weekday_only(raw):
    """Count a weekday error only if every other calendar field is valid."""
    if raw is None:
        return False
    base = raw & ~(7 << 11)
    return any(
        decode_calendar((base | day << 11).to_bytes(4, "little")) is not None
        for day in range(7)
    )


def _chunks(path, source):
    data = json.loads(path.read_bytes())["data"]
    if source == "passive":
        capture = data["event_capture"]["passive_capture"]
    else:
        capture = data[{"event": "event_capture", "capture": "capture"}[source]]
    chunks = capture["chunks"]
    if not isinstance(chunks, list):
        raise ValueError("Missing chunk list")
    return chunks


def _timestamp(chunk, elapsed):
    if elapsed:
        ms = chunk["elapsed_ms"]
        if type(ms) is not int or ms < 0:
            raise ValueError("Invalid elapsed time")
        return ms * 1000
    stamp = datetime.fromisoformat(chunk["received_utc"])
    if stamp.tzinfo is None:
        raise ValueError("Missing timezone")
    return (stamp - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def audit(paths: list[Path], source: str = "passive") -> dict:
    """Replay only the selected source per file, never link separate captures."""
    receive_gaps, valid_gaps = [], []
    empty = long_windows = missing = stable = 0
    valid = weekday_errors = other_errors = 0
    consistent = inconsistent = simultaneous = 0
    observations = []

    def observe(key, readings):
        if key == "uptime":  # Decoder validates 224000/032E identity and checksum.
            observations.append({item.key: item.value for item in readings})

    for path in paths:
        chunks = _chunks(path, source)
        if not chunks:
            empty += 1
            continue
        elapsed = "elapsed_ms" in chunks[0]
        start = _timestamp(chunks[0], elapsed)
        decoder = Decoder(observe)
        last_chunk = last_valid = previous_clock = None
        before = consistent
        for chunk in chunks:
            now = _timestamp(chunk, elapsed)
            if last_chunk is not None:
                delta = (now - last_chunk) / 1_000_000
                if delta < 0:
                    raise ValueError("Unordered capture")
                receive_gaps.append(delta)
                if delta >= GAP:
                    decoder = Decoder(observe)  # Drop a pre-gap partial frame.
                    previous_clock = None
            last_chunk = now
            observations.clear()
            decoder.feed(bytes.fromhex(chunk["hex"]))
            for values in observations:
                if "device_datetime" not in values:
                    if _weekday_only(values.get("uptime")):
                        weekday_errors += 1
                    else:
                        other_errors += 1
                    previous_clock = None
                    continue
                valid += 1
                clock = datetime.fromisoformat(values["device_datetime"])
                if last_valid is not None:
                    gap = (now - last_valid) / 1_000_000
                    valid_gaps.append(gap)
                    if not gap:
                        simultaneous += 1
                    elif previous_clock is not None and gap < GAP:
                        advance = (clock - previous_clock).total_seconds()
                        if abs(advance - gap) < 60:
                            consistent += 1
                        else:
                            inconsistent += 1
                last_valid, previous_clock = now, clock
        long_windows += (last_chunk - start) >= GAP * 1_000_000
        missing += last_valid is None
        stable += consistent > before
    return {
        "captures": len(paths) - empty,
        "empty": empty,
        "captures_at_least_300s": long_windows,
        "captures_without_valid_calendar": missing,
        "captures_with_consistent_pair": stable,
        "valid_calendars": valid,
        "weekday_errors": weekday_errors,
        "other_invalid_calendars": other_errors,
        "consistent_pairs": consistent,
        "inconsistent_pairs": inconsistent,
        "same_timestamp_pairs": simultaneous,
        "receive_interval_seconds": _intervals(receive_gaps),
        "valid_calendar_interval_seconds": _intervals(valid_gaps),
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
    print(json.dumps(report))


if __name__ == "__main__":
    main()
