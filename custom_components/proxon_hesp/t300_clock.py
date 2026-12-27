"""Decode the T300 clock's seven read-only holding words (200..206).

The direct reference's ``get_time()`` defines the field order:
https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/t300.py

These words contain no seconds, timezone, or daylight-saving automation flag.
I/O and consistency checks across separate register reads belong to the caller.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from math import ceil, floor
from typing import Literal
from zoneinfo import ZoneInfo

from .clock_observation import unique_local


class ClockDisplayError(ValueError):
    """A complete D06 reply that cannot identify a unique local minute."""

    def __init__(self, reason: str, **fields: str) -> None:
        # Preserve the decoder's existing error codes in acquisition logs.
        super().__init__(reason)
        self.reason = reason
        self.fields = fields


@dataclass(frozen=True, slots=True)
class T300Clock:
    """One decoded local minute, with an independent host observation time.

    ``device_minute`` is the start of a 60-second interval, not a measured
    seconds value. ``display_format`` does not describe DST automation.
    """

    raw_words: tuple[int, ...]
    device_minute: datetime
    display_format: Literal["12h", "24h"]
    observed_at_utc: datetime
    observed_at_local: datetime
    resolution_seconds: Literal[60] = field(default=60, init=False)
    dst_automatic: None = field(default=None, init=False)


def _local_minute(local: datetime, timezone: ZoneInfo) -> datetime:
    """Require exactly one UTC instant for this local minute."""
    candidates: dict[datetime, datetime] = {}
    for fold in (0, 1):
        candidate = local.replace(tzinfo=timezone, fold=fold)
        try:
            instant = candidate.astimezone(UTC)
            roundtrip = instant.astimezone(timezone)
        except (OverflowError, ValueError) as err:
            raise ValueError("clock_timezone_out_of_range") from err
        if roundtrip.replace(tzinfo=None) == local:
            candidates.setdefault(instant, candidate)
    if len(candidates) != 1:
        raise ClockDisplayError(
            "ambiguous_local_minute" if candidates else "nonexistent_local_minute",
            local=local.isoformat(sep=" ", timespec="minutes"),
            zone=timezone.key,
        )
    return next(iter(candidates.values()))


def decode_clock(
    words: list[int], *, timezone: ZoneInfo, observed_at: datetime
) -> T300Clock:
    """Decode seven single-register results without supplying missing fields.

    Addresses 200..206 are hour, minute, ISO weekday, day, month, year minus
    2000, and display format (0=12h, 1=24h). A 12h value has no proven AM/PM
    encoding, so it cannot produce an interpreted clock. The supplied timezone
    is the caller's context; it is not detected from the device.
    """
    if (
        not isinstance(words, list)
        or len(words) != 7
        or any(type(word) is not int or not 0 <= word <= 0xFFFF for word in words)
    ):
        raise ValueError("invalid_clock_words")
    if not isinstance(timezone, ZoneInfo):
        raise ValueError("invalid_clock_timezone")
    if not isinstance(observed_at, datetime) or observed_at.utcoffset() is None:
        raise ValueError("naive_clock_observation")

    hour, minute, weekday, day, month, year_offset, display_format = words
    if display_format not in (0, 1):
        raise ClockDisplayError("invalid_clock_format", value=str(display_format))
    if display_format == 0:
        raise ClockDisplayError("ambiguous_12h_clock")
    try:
        local = datetime(2000 + year_offset, month, day, hour, minute)
    except ValueError as err:
        raise ClockDisplayError(
            "invalid_clock_calendar",
            date=f"{2000 + year_offset:04}-{month:02}-{day:02}",
            time=f"{hour:02}:{minute:02}",
        ) from err
    if not 1 <= weekday <= 7 or local.isoweekday() != weekday:
        raise ClockDisplayError(
            "invalid_clock_weekday",
            date=local.date().isoformat(),
            reported=str(weekday),
            expected=str(local.isoweekday()),
        )

    device_minute = _local_minute(local, timezone)
    try:
        observed_at_utc = observed_at.astimezone(UTC)
        observed_at_local = observed_at_utc.astimezone(timezone)
    except (OverflowError, ValueError) as err:
        raise ValueError("clock_observation_out_of_range") from err
    return T300Clock(
        raw_words=tuple(words),
        device_minute=device_minute,
        display_format="24h",
        observed_at_utc=observed_at_utc,
        observed_at_local=observed_at_local,
    )


def _differences(device: datetime, other: datetime, source: str) -> dict:
    """Compare local display fields. The order never implies a write sequence."""
    fields = {
        "hour": (device.hour, other.hour),
        "minute": (device.minute, other.minute),
        "iso_weekday": (device.isoweekday(), other.isoweekday()),
        "day": (device.day, other.day),
        "month": (device.month, other.month),
        "year": (device.year, other.year),
    }
    return {
        name: {"device": value, source: reference}
        for name, (value, reference) in fields.items()
        if value != reference
    }


def _compare_display(clock: T300Clock, start_utc: datetime) -> dict:
    """Compare displayed fields only when the entire call fits one HA minute."""
    host = clock.observed_at_local.replace(second=0, microsecond=0)
    if start_utc < host.astimezone(UTC):
        return {"status": "ha_minute_changed", "differences": None}
    if not unique_local(host, host.tzinfo):
        return {"status": "ambiguous_host_minute", "differences": None}

    device = clock.device_minute
    differences = _differences(device, host, "ha")
    if not differences:
        return {"status": "same_minute", "differences": {}}
    behind = device.replace(tzinfo=None) < host.replace(tzinfo=None)
    return {
        "status": "device_behind" if behind else "device_ahead",
        "differences": differences,
    }


def describe_clock(
    words: list[int],
    timezone: ZoneInfo,
    start: datetime,
    end: datetime,
    *,
    preview_minute: datetime | None = None,
) -> dict:
    """Describe one observation without assuming a device second or a write order."""
    clock = decode_clock(words, timezone=timezone, observed_at=end)
    return describe_observation(clock, start, preview_minute=preview_minute)


def describe_observation(
    clock: T300Clock, start: datetime, *, preview_minute: datetime | None = None
) -> dict:
    """Keep the target preview and the HA comparison on the same D06 reading."""
    timezone = clock.observed_at_local.tzinfo
    if start.utcoffset() is None:
        raise ValueError("invalid_clock_interval")
    start_utc = start.astimezone(UTC)
    if start_utc > clock.observed_at_utc:
        raise ValueError("invalid_clock_interval")
    minute = clock.device_minute.astimezone(UTC)
    # The actual sample falls somewhere inside the host call. Round outwards.
    result = {
        "device_date": clock.device_minute.date().isoformat(),
        "device_time": clock.device_minute.strftime("%H:%M"),
        "iso_weekday": clock.device_minute.isoweekday(),
        "display_format": clock.display_format,
        "assumed_timezone": timezone.key,
        "ha_local": clock.observed_at_local.isoformat(timespec="seconds"),
        "display_comparison": _compare_display(clock, start_utc),
        "observed_from_utc": start_utc.isoformat(),
        "observed_until_utc": clock.observed_at_utc.isoformat(),
        "device_minus_ha_seconds_min": floor(
            (minute - clock.observed_at_utc).total_seconds()
        ),
        "device_minus_ha_seconds_max_exclusive": ceil(
            (minute - start_utc).total_seconds()
        )
        + 60,
        "words": list(clock.raw_words),
    }
    if preview_minute is not None:
        result["target_preview"] = {
            "local": preview_minute.isoformat(timespec="minutes"),
            "iso_weekday": preview_minute.isoweekday(),
            "differences": _differences(clock.device_minute, preview_minute, "target"),
        }
    status = result["display_comparison"]["status"]
    # A signed difference of the displayed minutes, not elapsed UTC time.
    # An unambiguous D06 value alone cannot disambiguate a repeated HA hour.
    result["device_minus_ha_minutes"] = None
    if status in ("same_minute", "device_behind", "device_ahead"):
        host = clock.observed_at_local.replace(tzinfo=None, second=0, microsecond=0)
        delta = clock.device_minute.replace(tzinfo=None) - host
        result["device_minus_ha_minutes"] = int(delta.total_seconds() // 60)
    return result
