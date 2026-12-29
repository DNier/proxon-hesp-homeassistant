"""One P2 calendar decision per event, on the already connected receiver."""

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .bde_session import P2EntryRevision
from .clock_journal import DAILY_SOURCES, ClockJournal
from .clock_observation import (
    ClockSample,
    MinuteBounds,
    check_pair,
    matches_dst_shift,
    unique_local,
)
from .const import (
    CONF_AUTO_CLOCK_SYNC,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    CONF_RECONNECT_CLOCK_SYNC,
    DOMAIN,
    PROFILE,
    STALE_SECONDS,
)
from .endpoint import owns_endpoint
from .hesp.calendar import calendar_frame, calendar_payload
from .hesp.decoder import decode_clock
from .hesp.transport import socket_input_pending

_LOGGER = logging.getLogger(__name__)
RECOVERY_GAP = 300
MIN_SAMPLE_SPACING = 4
MAX_RECOVERY_WINDOW = 90
_BUTTON_READY = {"idle", "already_current", "confirmed", "aborted"}
_TRIGGER_ENTITIES = {
    "initial": ("switch", CONF_AUTO_CLOCK_SYNC),
    "dst": ("switch", CONF_AUTO_CLOCK_SYNC),
    "reconnect": ("switch", CONF_RECONNECT_CLOCK_SYNC),
    "manual_button": ("button", "clock_sync"),
    "scheduled_button": ("button", "clock_sync"),
}
_CONFIRMATION_SECONDS = 20
COMPARISONS = (
    "same_minute",
    "device_ahead",
    "device_behind",
    "offset_transition",
    "minute_boundary",
)
CLOCK_OBSERVATIONS = (
    "not_checked",
    *COMPARISONS,
    "invalid_calendar",
    "clock_conflict",
    "invalid_host_time",
    "ambiguous_local_time",
    "uncertain_delivery",
    "stalled_calendar",
    "inconsistent_samples",
    "changed_before_send",
    "pending_confirmation",
    "unconfirmed",
)
_CLOCK_HEADERS = (bytes.fromhex("2240002e03000008"), bytes.fromhex("2240003003000008"))
_HEADER_PREFIXES = tuple(
    header[:n] for header in _CLOCK_HEADERS for n in range(1, len(header))
)


def _continuous(start, stamp, local, max_age):
    """Compare local and monotonic progress at the point of use."""
    elapsed = time.monotonic() - stamp
    return (
        0 <= elapsed < max_age
        and start.tzinfo == local.tzinfo
        and unique_local(local, local.tzinfo)
        and start.utcoffset() == local.utcoffset()
        and abs(
            (local.astimezone(UTC) - start.astimezone(UTC)).total_seconds() - elapsed
        )
        <= 1
    )


class _ReconnectRevision(P2EntryRevision):
    """Keep the original opt-in through the second sample and queued work."""

    def __init__(self, clock):
        super().__init__(clock.entry)
        self.trigger = clock._trigger_entity(_TRIGGER_ENTITIES["reconnect"])

    def current(self, clock):
        return (
            self.matches(clock.entry)
            and self.trigger is not None
            and self.trigger is clock._trigger_entity(_TRIGGER_ENTITIES["reconnect"])
        )


class P2Clock:
    """Keep live evidence separate from the durable outcome of the last attempt."""

    def __init__(self, runtime):
        self.rt = runtime
        self.journal = ClockJournal()
        self.entry = None
        self._identity = None
        self._idle = asyncio.Event()
        self._idle.set()
        self._last_rx = None
        self._recovery: tuple[float, _ReconnectRevision] | None = None
        self._first = self.latest = None
        self._batch_rollover = False
        self._seconds = None
        self._minute: MinuteBounds | None = None
        self._armed = False
        self._worker = None
        self._scheduled_until = None
        self._dispatched = None
        self._echo_lost = False
        self.last_comparison = None
        self.last_observation = {"status": "not_checked", "checked_at_utc": None}
        self.last_check = None

    async def open(self, entry):
        self.entry = entry
        self._identity = entry.entry_id, entry.unique_id
        await self.journal.open(self.rt.hass, entry)
        if record := self.journal.record:
            self.rt.clock_sync_status = record.status
            self.rt.clock_sync_target = record.target

    async def close(self):
        self.entry = None
        self.disconnect()
        if self._worker:
            await asyncio.gather(self._worker, return_exceptions=True)
        await self._idle.wait()

    def arm(self, enabled):
        """Neither restoring a preference nor enabling it counts as an outage."""
        if self._armed == enabled:
            return
        self._armed = enabled
        self._scheduled_until = None
        self._recovery = None
        self._last_rx = None

    def disconnect(self):
        self._seconds = None
        self._first = self.latest = None
        self._recovery = None
        # The previous receipt survives a socket reconnect, never an HA restart.
        if (p := self.rt._clock_pending) is not None and not p.done():
            p.set_result(False)

    def reject_batch(self, reason="invalid_calendar"):
        """One invalid calendar also disqualifies its otherwise valid neighbors."""
        if self._echo_observed:
            self._echo_lost = True
        self._first = self.latest = None
        self._recovery = None
        self._observation(reason)
        self._note("receive", reason)

    @property
    def _echo_observed(self):
        pending = self.rt._clock_pending
        return pending is not None and pending.done()

    def consistent_batch(self, readings, now):
        """One network read can straddle one minute, never establish a pair."""
        self._batch_rollover = False
        values = [r.value for r in readings if r.key == "device_datetime"]
        if len(values) < 2:
            return bool(values)
        # A final valid minute must not hide an earlier contradiction.
        first = datetime.fromisoformat(values[0])
        last = datetime.fromisoformat(values[-1])
        if (
            any(a > b for a, b in pairwise(values))
            or last - first > timedelta(minutes=1)
            or (
                (self.rt._clock_pending is None or self._echo_observed)
                and self.latest is not None
                and 0 <= now - self.latest.stamp < STALE_SECONDS
                and first < self.latest.device
            )
        ):
            return False
        zone = ZoneInfo(self.rt.hass.config.time_zone)
        self._batch_rollover = first != last
        return (
            unique_local(first, zone)
            and unique_local(last, zone)
            and first.replace(tzinfo=zone).utcoffset()
            == last.replace(tzinfo=zone).utcoffset()
        )

    def _note(self, source, result):
        self.last_check = {
            "source": source,
            "result": result,
            "checked_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    def _observation(self, status, sample=None):
        """A rejected receipt must not replace the last usable comparison."""
        when = sample.host_time.astimezone(UTC) if sample else datetime.now(UTC)
        self.last_observation = {
            "status": status,
            "checked_at_utc": when.isoformat(timespec="seconds"),
        }

    def _compare(self, sample):
        if sample.reason:
            self._observation(sample.reason, sample)
            return
        local = sample.host_time
        if sample.device.replace(tzinfo=local.tzinfo).utcoffset() != local.utcoffset():
            status = "offset_transition"
        elif sample.difference == 0:
            status = "same_minute"
        elif abs(sample.difference) == 1:
            status = "minute_boundary"
        else:
            status = "device_ahead" if sample.difference > 0 else "device_behind"
        self._observation(status, sample)
        self.last_comparison = {
            "device_local": sample.device.isoformat(timespec="minutes"),
            "device_minus_ha_minutes": sample.difference,
            "checked_at_utc": self.last_observation["checked_at_utc"],
            "assumed_timezone": local.tzinfo.key,
        }

    @property
    def current_difference(self):
        """Keep the internal timing baseline separate from the display value."""
        if self.latest is None or self.last_observation["status"] not in COMPARISONS:
            return None
        return self.latest.difference

    def _stalled(self, sample):
        """A stalled minute stays blocked until we observe progress."""
        return self._minute is not None and sample.stamp >= self._minute.by + 60

    def _begin_progress(self, current, rollover):
        self._minute = MinuteBounds.observed(
            current.stamp, current.stamp, rollover=rollover
        )

    def _clock_conflict(self, readings, now, calendar_seen):
        """0330 can contradict 032E, never supply a date or confirm a write."""
        seconds = []
        for index, reading in enumerate(readings):
            if reading.key == "raw_0330":
                value = decode_clock(bytes.fromhex(reading.value))
                seconds.append((value, self.rt._sample_time(index, now)))
        if not seconds and not calendar_seen:
            return False
        previous = self._seconds
        if seconds:
            self._seconds = seconds[-1]
        if calendar_seen and previous is not None:
            seconds.append(previous)
        if not seconds:
            return False
        if calendar_seen:
            calendar = self.rt.get("device_datetime")
            if calendar is None:
                return False
            minute = datetime.fromisoformat(calendar.value)
            stamp = now
        elif self.latest is not None and (
            self._dispatched is None or self._echo_observed
        ):
            minute, stamp = self.latest.device, self.latest.stamp
        else:
            return False
        for value, at in seconds:
            if abs(at - stamp) >= STALE_SECONDS:
                continue
            if value is None:
                return True
            hour, mins, sec = map(int, value.split(":"))
            # Project the seconds back to the calendar receipt. Wrap midnight
            # and allow one second for rounding at either minute boundary.
            delta = ((hour - minute.hour) * 60 + mins - minute.minute) * 60
            phase = (delta + sec - (at - stamp) + 43200) % 86400 - 43200
            if not -1 <= phase <= 60:
                return True
        return False

    def received(self, now, supported, calendar_seen, readings=()):
        """Date samples at delivery, never when the decoder caught up."""
        rollover, self._batch_rollover = self._batch_rollover, False
        processed = time.monotonic()
        if self._clock_conflict(
            readings, processed if now is None else now, calendar_seen
        ):
            self.reject_batch("clock_conflict")
            if self._dispatched is not None:
                self._echo_lost = True
                if not self.rt._clock_pending.done():
                    self.rt._clock_pending.set_result(False)
            if supported and self._armed:
                self._last_rx = processed
            return
        if now is None or not 0 <= processed - now < STALE_SECONDS:
            # Untimed telemetry can shorten a gap, never open one. A merged,
            # split or stale calendar remains display data only.
            if supported and self._armed:
                self._last_rx = processed
            if calendar_seen:
                self.reject_batch("uncertain_delivery")
            return
        if supported and self._armed and self.entry is not None:
            if self._last_rx is not None and now - self._last_rx >= RECOVERY_GAP:
                self._first = self.latest = None
                self._recovery = now + MAX_RECOVERY_WINDOW, _ReconnectRevision(self)
                self._note("reconnect", "waiting_for_calendar")
            self._last_rx = now
        if self._recovery is not None and now > self._recovery[0]:
            self._recovery = None
            self._note("reconnect", "insufficient_calendar_data")
        if not calendar_seen:
            return
        reading = self.rt.get("device_datetime")
        if reading is None:
            self._observation("invalid_calendar")
            if self._echo_observed:
                self._echo_lost = True
            self._first = self.latest = None
            if self._recovery is not None:
                self._note("reconnect", "invalid_calendar")
                self._recovery = None
            return
        processed_local = datetime.now(ZoneInfo(self.rt.hass.config.time_zone))
        local = (
            processed_local.astimezone(UTC) - timedelta(seconds=processed - now)
        ).astimezone(processed_local.tzinfo)
        current = ClockSample(datetime.fromisoformat(reading.value), local, now)
        previous = self.latest
        self.latest = current
        if (pending := self.rt._clock_pending) is not None:
            self._observation(
                "changed_before_send"
                if self._dispatched is None
                else "pending_confirmation",
                current,
            )
            self._first = None
            self._begin_progress(current, False)
            if self._dispatched is not None and not self._dispatch_current(
                processed_local
            ):
                self.latest = None
                if not pending.done():
                    pending.set_result(False)
                else:
                    self._echo_lost = True
            elif pending.done():
                # The first echo can arrive while drain() is still pending.
                # A later match cannot undo an intervening panel change.
                raw = self.rt.get("uptime")
                if (
                    previous is None
                    or current.device < previous.device
                    or raw is None
                    or not self._matches_dispatch(raw.value)
                ):
                    self._echo_lost = True
            return
        if previous is not None and self._stalled(current):
            # A pause in calendar reports on the same connection cannot
            # turn another copy of a stalled minute into a fresh baseline.
            if current.device == previous.device:
                self._first = self._recovery = None
                self._observation("stalled_calendar", current)
                self._note("receive", "stalled_calendar")
                return
            # The first minute in a rollover batch is also observed now.
            # Its stalled value invalidates the batch, even if the last
            # calendar alone would look like normal progress.
            if rollover and current.device - previous.device == timedelta(minutes=1):
                self.reject_batch("stalled_calendar")
                return
        if previous is None:
            self._first = None
            self._begin_progress(current, rollover)
            self._compare(current)
            return
        if self._stalled(previous) or not current.follows(previous):
            self._first = None
            self._begin_progress(current, rollover)
            self._observation(current.reason or "inconsistent_samples", current)
            if self._recovery is not None:
                self._note("reconnect", current.reason or "inconsistent_samples")
                self._recovery = None
            return
        # Adjacent samples can look plausible while the sequence as a whole
        # is impossible. Older observations may veto, never qualify a pair.
        bounds = MinuteBounds.observed(now, now, rollover=rollover).follow(
            self._minute, current.device - previous.device
        )
        if isinstance(bounds, str):
            self.reject_batch(bounds)
            return
        self._minute = bounds
        self._compare(current)
        # A stale reading cannot qualify a pair, but its minute still
        # constrains progress on this connection. Forget only the pair.
        if now - previous.stamp >= STALE_SECONDS:
            self._first = None
            return
        if (
            self._first is None
            or now - self._first.stamp >= STALE_SECONDS
            or now - previous.stamp >= MIN_SAMPLE_SPACING
        ):
            self._first = previous
        if now - self._first.stamp < MIN_SAMPLE_SPACING:
            return
        decision = check_pair(self._first, current)
        if self.journal.blocked or self.journal.automatic_paused:
            if self._recovery is not None:
                self._note("reconnect", "previous_attempt_not_confirmed")
            self._recovery = None
            if (
                not self.journal.error
                and (self.journal.record.unresolved or self._aligned(current))
                and decision
                in (
                    "already_current",
                    "minute_boundary",
                    "device_ahead",
                    "device_behind",
                )
                and abs(current.difference - self._first.difference) <= 1
            ):
                self._schedule("resolve", current)
            return
        if self._recovery is not None:
            deadline, revision = self._recovery
            self._recovery = None
            self._note("reconnect", decision)
            if decision in ("device_behind", "device_ahead"):
                self._schedule("reconnect", current, deadline, revision)

    def _aligned(self, current):
        """A consistent but still wrong clock cannot rearm automatic writes."""
        return self._first.difference == current.difference == 0

    def _schedule(self, source, sample, deadline=None, revision=None):
        if self._worker or not self._bound():
            return
        self._scheduled_until = deadline
        self._worker = self.entry.async_create_task(
            self.rt.hass,
            self._handle(source, sample, revision),
            "proxon_hesp_clock_check",
            eager_start=False,
        )

    async def _handle(self, source, sample, revision):
        try:
            if not self._bound() or self.latest is not sample:
                return
            if source == "resolve":
                # This task starts later than the qualifying receive. Verify
                # both samples again before lifting the persistent interlock.
                local = datetime.now(ZoneInfo(self.rt.hass.config.time_zone))
                if (
                    self._first is None
                    or not _continuous(
                        self._first.host_time, self._first.stamp, local, STALE_SECONDS
                    )
                    or self._calendar_error(local)
                ):
                    self._first = self.latest = None
                    self._note("passive", "waiting_for_calendar")
                    return
                if self.journal.record.matches(self.entry):
                    await self.journal.resolve(aligned=self._aligned(sample))
                    self._note("passive", "current_state_observed")
                return
            if revision is None or not revision.current(self):
                self._note(source, "state_changed")
                return
            await self.rt.sync_clock(source=source)
        except (ValueError, HomeAssistantError) as err:
            _LOGGER.warning("P2 clock check stopped: %s", err)
        finally:
            self._scheduled_until = None
            self._worker = None
            self.rt._notify_diagnostics()
            self.rt._notify()

    def _current_entry(self):
        entry, rt = self.entry, self.rt
        return (
            entry is not None
            and bool(entry.unique_id)
            and (entry.entry_id, entry.unique_id) == self._identity
            and entry.state is ConfigEntryState.LOADED
            and entry.disabled_by is None
            and entry.data.get(CONF_PROFILE) == rt.profile == PROFILE
            and (entry.data.get(CONF_HOST), entry.data.get(CONF_PORT))
            == (rt.host, rt.port)
            and owns_endpoint(rt.hass, entry)
            and getattr(entry, "runtime_data", None) is rt
            and not rt.hass.is_stopping
        )

    def _bound(self):
        rt = self.rt
        return (
            self._current_entry()
            and rt.connected
            and not rt.receiver_closed
            and rt.writer is not None
            and not rt.writer.is_closing()
        )

    def _in_flight(self):
        # A panel change may have arrived while we saved the journal or
        # drained the writer. Never send or conclude on the superseded data.
        tail = self.rt.decoder.buffer
        return (
            self.rt.pending_input
            or tail.startswith(_CLOCK_HEADERS)
            or tail.endswith(_HEADER_PREFIXES)
        )

    def _calendar_error(self, local):
        if self.last_observation["status"] == "clock_conflict":
            return "clock_conflict"
        if self._in_flight() or socket_input_pending(self.rt.writer):
            return "pending_input"
        reading = self.rt.get("device_datetime")
        current = self.latest
        if (
            current is None
            or reading is None
            or self.rt.get("uptime") is None
            or current.device.isoformat(timespec="minutes") != reading.value
        ):
            return "invalid_calendar"
        if current.reason:
            return current.reason
        if self._stalled(current):
            return "stalled_calendar"
        # A jump starts a new timing baseline. It cannot authorize a manual
        # correction until a subsequent observation confirms its progression.
        if self.last_observation["status"] == "inconsistent_samples":
            return "inconsistent_samples"
        if not _continuous(current.host_time, current.stamp, local, STALE_SECONDS):
            return "host_time_changed"
        return None

    def _check(self, source, local):
        rt = self.rt
        if not self._bound():
            return "connection_changed"
        if not self.reference:
            return "unverified_profile"
        if rt.capture.reason == "recording" or rt.event_capture.status == "recording":
            return "recording"
        if rt._bde_session.pending is not None or rt._bde_session.blocked:
            return "panel_busy"
        if reason := self._calendar_error(local):
            return reason
        current = self.latest
        if source == "manual":
            # Never turn a display jump across a DST boundary into an hour
            # correction. A one-minute difference can be reading resolution.
            minutes_now = local.replace(tzinfo=None, second=0, microsecond=0)
            if self.last_observation["status"] == "offset_transition":
                # A calendar reset months ago can still be unequivocal.
                device_utc = current.device.replace(tzinfo=local.tzinfo).astimezone(UTC)
                for host in (current.host_time, local):
                    utc = host.astimezone(UTC).replace(second=0, microsecond=0)
                    elapsed = (device_utc - utc) // timedelta(minutes=1)
                    if abs(elapsed) <= 1 or elapsed * current.difference <= 0:
                        return "offset_transition"
            if minutes_now != current.device and (
                abs(current.difference) <= 1
                or abs(current.device - minutes_now) <= timedelta(minutes=1)
            ):
                return "minute_boundary"
            return None
        if source == "scheduled_button":
            if self.entry.options.get(CONF_AUTO_CLOCK_SYNC) is True:
                return "builtin_schedule_enabled"
            return self._pair_check(current, local, dst=True)
        if source == "reconnect":
            if (
                not self._armed
                or self.entry.options.get(CONF_RECONNECT_CLOCK_SYNC) is not True
            ):
                return "disabled"
            # The journal reservation yields. Never follow a late disk write
            # or a switch toggled off and back on with a stale correction.
            if (
                self._worker is not asyncio.current_task()
                or self._scheduled_until is None
                or time.monotonic() > self._scheduled_until
            ):
                return "recovery_window_expired"
        elif (
            source not in ("dst", "initial")
            or self.entry.options.get(CONF_AUTO_CLOCK_SYNC) is not True
        ):
            return "disabled"
        return self._pair_check(current, local, dst=source == "dst")

    def _pair_check(self, current, local, *, dst):
        first = self._first
        if (
            first is None
            or time.monotonic() - first.stamp >= STALE_SECONDS
            or current.stamp - first.stamp < MIN_SAMPLE_SPACING
        ):
            return "waiting_for_calendar"
        decision = check_pair(first, current)
        if decision not in ("device_ahead", "device_behind"):
            return decision
        if dst and not matches_dst_shift(first, current, local):
            return "unexpected_dst_offset"
        return None

    def _button_status_ready(self):
        # The last attempt remains unconfirmed after a passive observation.
        # Only a persisted, fully aligned comparison can rearm this trigger.
        status = self.rt.clock_sync_status
        record = self.journal.record
        return not self.journal.automatic_paused and (
            status in _BUTTON_READY
            or (
                status == "unconfirmed"
                and record is not None
                and record.resolved
                and record.matches(self.entry)
            )
        )

    @property
    def blueprint_ready(self):
        """Do not let the optional blueprint compete with the built-in timer."""
        if (
            self.entry is None
            or self.entry.options.get(CONF_AUTO_CLOCK_SYNC) is True
            or self.rt._clock_pending is not None
            or self.journal.blocked
            or not self._button_status_ready()
        ):
            return False
        local = datetime.now(ZoneInfo(self.rt.hass.config.time_zone))
        return (
            not self.journal.automatic_attempted(local)
            and self._check("manual", local) is None
            and self._pair_check(self.latest, local, dst=False) is None
        )

    @property
    def reference(self):
        return (
            self.entry is not None
            and self.entry.options.get(CONF_P2_REFERENCE_DISPLAY) is True
            and self.rt._bde_session.reference
        )

    @property
    def control_available(self):
        """Keep the saved profile visible even when the gateway is ambiguous."""
        return self.reference and owns_endpoint(self.rt.hass, self.entry)

    def _dispatch_current(self, local):
        return _continuous(
            self._dispatched[0],
            self.rt._clock_last_attempt,
            local,
            _CONFIRMATION_SECONDS,
        )

    def confirmable(self, raw):
        return not self._in_flight() and self._matches_dispatch(raw)

    def _matches_dispatch(self, raw):
        if (
            self._dispatched is None
            or raw is None
            or self._echo_lost
            or self.latest is None
            or self.latest.stamp < self.rt._clock_last_attempt
        ):
            return False
        target, before = self._dispatched
        if raw == before:
            return False
        local = datetime.now(ZoneInfo(self.rt.hass.config.time_zone))
        if not self._dispatch_current(local):
            return False
        if raw == int.from_bytes(calendar_payload(target), "little"):
            return True
        following = target.replace(second=0, microsecond=0) + timedelta(minutes=1)
        return (
            following.year <= 2127
            and following <= self.latest.host_time
            and following <= local
            and raw == int.from_bytes(calendar_payload(following), "little")
        )

    def _reject(self, source, reason):
        self._note(source, reason)
        raise HomeAssistantError(f"Device clock check stopped: {reason}")

    def _trigger_entity(self, trigger):
        """Bind a pending HA action to its enabled, immutable registry entry."""
        if self.entry is None:
            return None
        domain, key = trigger
        registry = er.async_get(self.rt.hass)
        entity_id = registry.async_get_entity_id(
            domain, DOMAIN, f"{self.entry.unique_id}_{key}"
        )
        entity = registry.async_get(entity_id) if entity_id else None
        if (
            entity is None
            or entity.disabled_by is not None
            or entity.config_entry_id != self.entry.entry_id
        ):
            return None
        return entity

    def require_trigger(self, source, control):
        """Check the calling HA instance before saving a choice or scheduling I/O."""
        if (
            not self._current_entry()
            or not self.reference
            or control.registry_entry is None
            or self._trigger_entity(_TRIGGER_ENTITIES[source])
            is not control.registry_entry
        ):
            self._reject(source, "state_changed")

    async def sync(self, source):
        rt = self.rt
        trigger = _TRIGGER_ENTITIES.get(source)
        if source == "manual_button":
            source = "manual"
        if rt._clock_pending is not None:
            raise HomeAssistantError("A device time update is already in progress")
        entity = self._trigger_entity(trigger) if trigger else None
        if trigger and entity is None:
            self._reject(source, "state_changed")
        now = time.monotonic()
        local = datetime.now(ZoneInfo(rt.hass.config.time_zone))
        if rt._clock_last_attempt is not None and now - rt._clock_last_attempt < 30:
            raise HomeAssistantError(
                "Please wait 30 seconds before another time update"
            )
        if self.journal.blocked:
            self._reject(source, "unconfirmed_or_unreadable")
        if source == "scheduled_button" and not self._button_status_ready():
            self._reject(source, "previous_attempt_not_confirmed")
        if record := self.journal.record:
            elapsed = local.astimezone(UTC) - datetime.fromisoformat(
                record.target
            ).astimezone(UTC)
            if record.status != "aborted" and elapsed < timedelta(seconds=30):
                raise HomeAssistantError(
                    "Please wait 30 seconds before another time update"
                )
        reason = self._check(source, local)
        if reason and reason not in ("already_current", "waiting_for_calendar"):
            self._reject(source, reason)
        try:
            frame = calendar_frame(local)
        except ValueError as err:
            raise HomeAssistantError("Home Assistant date cannot be encoded") from err
        before = rt.get("uptime").value
        if before == int.from_bytes(calendar_payload(local), "little"):
            rt.clock_sync_status = "already_current"
            self._note(source, "already_current")
            rt._notify_diagnostics()
            return
        if reason:
            self._reject(source, reason)
        if source in DAILY_SOURCES and self.journal.automatic_attempted(local):
            self._reject(source, "already_attempted_today")
        if source != "manual" and self.journal.automatic_paused:
            self._reject(source, "previous_attempt_not_confirmed")
        writer = rt.writer
        sample = self.latest
        revision = P2EntryRevision(self.entry)
        previous = self.journal.record
        pending = rt._clock_pending = asyncio.get_running_loop().create_future()
        self._idle.clear()
        try:
            rt._bde_session.interrupt_timing()
            rt.clock_sync_status = "waiting"
            rt._notify_diagnostics()
            await self.journal.reserve(self.entry, local, source)
            # The disk operation yields to the receiver and to HA option changes.
            check = datetime.now(ZoneInfo(rt.hass.config.time_zone))
            if (
                pending.done()
                or rt.writer is not writer
                or not revision.matches(self.entry)
                # Disabling an entity leaves its saved options untouched.
                # Re-enabling it must not revive the original reservation.
                or (trigger and self._trigger_entity(trigger) is not entity)
                or self.latest is not sample
                or check.tzinfo != local.tzinfo
                or calendar_payload(check) != calendar_payload(local)
                or self._check(source, check)
                or rt.get("uptime").value != before
                or socket_input_pending(writer)
            ):
                await self.journal.finish("aborted")
                rt.clock_sync_status = "aborted"
                self._reject(source, "state_changed")
            rt._clock_last_attempt = time.monotonic()
            rt.clock_sync_target = local.isoformat(timespec="minutes")
            rt.clock_bytes_attempted += len(frame)
            # The next calendar must agree with new seconds, not the old clock.
            self._seconds = None
            self._dispatched = check, before
            writer.write(frame)
            rt.application_bytes_sent += len(frame)
            async with asyncio.timeout(_CONFIRMATION_SECONDS):
                await writer.drain()
                confirmed = await pending
            latest = rt.get("uptime")
            if (
                not confirmed
                or not self._bound()
                or not self.reference
                or not revision.matches(self.entry)
                # The echo can arrive while drain still yields to HA. A
                # revoked trigger leaves the sent attempt unresolved.
                or (trigger and self._trigger_entity(trigger) is not entity)
                or self.latest is None
                or rt.writer is not writer
                or not rt.decoder.last_calendar_valid
                or latest is None
                or not self.confirmable(latest.value)
                # Keep the first echo observable while draining. Unread
                # input can veto final acceptance, never erase that echo.
                or socket_input_pending(writer)
            ):
                raise HomeAssistantError("Expected device time not confirmed")
            await self.journal.finish("confirmed")
        except asyncio.CancelledError:
            # Cancellation can reach reserve() while the filesystem write
            # is in progress. Only a known pre-dispatch cancellation can
            # close that reservation. A process crash leaves it unresolved.
            if (
                self._dispatched is None
                and self.journal.record is not previous
                and not self.journal.error
                and self.journal.blocked
            ):
                try:
                    await self.journal.finish("aborted")
                except ValueError:
                    # Preserve cancellation and the unresolved interlock.
                    pass
            raise
        except (OSError, TimeoutError, ValueError, HomeAssistantError) as err:
            if rt.clock_sync_status == "aborted":
                raise
            rt.clock_sync_status = "unconfirmed" if self._dispatched else "not_sent"
            self._note(source, rt.clock_sync_status)
            raise HomeAssistantError(
                "Device time update unconfirmed; check the BDE before retrying"
                if self._dispatched
                else "Could not secure the device time update"
            ) from err
        finally:
            if rt.clock_sync_status == "waiting":
                # The journal drains executor work before propagating even
                # repeated cancellations. Its settled outcome is authoritative.
                saved = self.journal.record
                if saved is None or saved is previous:
                    rt.clock_sync_status = "not_sent"
                elif self.journal.error:
                    rt.clock_sync_status = "unconfirmed"
                else:
                    rt.clock_sync_status = saved.status
                    if saved.status == "confirmed":
                        rt.clock_bytes_confirmed += len(frame)
                self._note(source, rt.clock_sync_status)
            if not pending.done():
                pending.cancel()
            if self.last_observation["status"] == "pending_confirmation":
                if (
                    rt.clock_sync_status == "confirmed"
                    and self.latest
                    and not self._echo_lost
                ):
                    self._compare(self.latest)
                else:
                    self.last_observation = {
                        **self.last_observation,
                        "status": "unconfirmed",
                    }
            self._dispatched = None
            self._echo_lost = False
            rt._clock_pending = None
            self._first = None
            if rt.clock_sync_status != "confirmed":
                self.latest = None
            self._idle.set()
            rt._notify_diagnostics()
            rt._notify()

    def diagnostics(self):
        # A previous release can leave a true option behind an unavailable
        # switch. Report the stored choices independently of current access.
        options = self.entry.options if self.entry is not None else {}
        saved = {}
        for key in (CONF_AUTO_CLOCK_SYNC, CONF_RECONNECT_CLOCK_SYNC):
            value = options.get(key, False)
            saved[key] = value if type(value) is bool else None
        return {
            "reference_selected": self.reference,
            "saved_options": saved,
            "last_comparison": self.last_comparison,
            "last_observation": self.last_observation,
            "last_check": self.last_check,
            "journal_error": self.journal.error,
            "automatic_paused": self.journal.automatic_paused,
            "unresolved": self.journal.blocked and not self.journal.error,
            "resolved_passively": bool(
                self.journal.record and self.journal.record.resolved
            ),
        }
