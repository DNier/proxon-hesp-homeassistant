"""One connection, per-value freshness and explicit calendar correction."""

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from math import isclose

from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .bde_display import SETTING_READBACKS, BdeDisplay
from .bde_session import BdeSession
from .boost_response import BoostFanResponse
from .boost_timing import BoostTiming
from .capture import DURATION, Capture
from .const import DOMAIN, FAN_CURVE_TOLERANCE, PROFILE, STALE_SECONDS
from .event_capture import EventCapture
from .fan_observation import FanObservation
from .heat_recovery import HeatRecoveryEstimate
from .hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_LEVELS,
    Decoder,
    Reading,
    Statistics,
)
from .hesp.transport import NoSupportedData, ReceiptReader, open_receiver, receive
from .p2_capture_retention import restore_captures, retain_captures
from .p2_clock import P2Clock

_LOGGER = logging.getLogger(__name__)
# Schedule just beyond the inclusive six-second receipt bound. This also avoids
# immediate rescheduling if the event loop wakes a timer slightly early.
_BDE_EXPIRY_MARGIN = 0.001
_DIRECT_REPLIES = frozenset({BDE_BOOST_KEY, *SETTING_READBACKS, *BDE_FAN_LEVELS})

# These consumers need the most recent validated sample of each input.
# An older, still fresh sensor value cannot replace a rejected measurement.
_INPUT_BY_SOURCE = {
    "temperatures": "temperature_fresh",
    "fan_speeds": "fan_supply_rpm",
    "raw_051c": "compressor_rpm",
    "target_temperature": "target_temperature",
    "room_temperature": "room_temperature",
    "operating_mode": "operating_mode",
    "fan_level": "fan_level",
    "intensive_ventilation": "intensive_ventilation",
}


class ProxonRuntime:
    """Own network lifecycle; all UI properties read cached values only."""

    def __init__(
        self,
        hass: HomeAssistant,
        host: str,
        port: int,
        *,
        capture_duration: int = DURATION,
        event_capture_enabled: bool = False,
        integration_version: str | None = None,
        profile: str = PROFILE,
        p2_reference_display: bool = False,
    ) -> None:
        self.config_update_lock = asyncio.Lock()
        self.p2_binding: str | None = None
        self.room_updates = []
        self.room_config = []
        self.diagnostic_listeners: set[Callable[[], None]] = set()
        self.capture = Capture(capture_duration, self._notify_diagnostics)
        self.event_capture = EventCapture(
            event_capture_enabled, self._notify_diagnostics
        )
        self.integration_version = integration_version
        self.profile = profile
        self.last_valid_received: datetime | None = None
        self.hass = hass
        self.host = host
        self.port = port
        self.connected = False
        self.values: dict[str, tuple[Reading, float]] = {}
        self._rejected_inputs: set[str] = set()
        self.listeners: dict[Callable[[], None], str | None] = {}
        self._failed_listeners: set[Callable[[], None]] = set()
        self.ready = asyncio.Event()
        self.last_error: str | None = None
        self.reconnects = 0
        self.bde_display = BdeDisplay(
            supports_green_led=profile == PROFILE,
            p2_reference=p2_reference_display and profile == PROFILE,
        )
        self.heat_recovery = HeatRecoveryEstimate(
            enabled=p2_reference_display and profile == PROFILE
        )
        self._observation_changed = False
        self.previous_stats = Statistics()
        self.task: asyncio.Task | None = None
        self.timer: asyncio.TimerHandle | None = None
        self._next_general_expiry: float | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.application_bytes_sent = 0
        self.clock_bytes_attempted = 0
        self.clock_bytes_confirmed = 0
        self.clock_sync_status = "idle"
        self.clock_sync_target: str | None = None
        self._clock_pending: asyncio.Future | None = None
        self._calendar_seen = False
        self._bad_calendar_batch = False
        self.clock = P2Clock(self)
        self._clock_last_attempt: float | None = None
        self._bde_session = BdeSession(self, p2_reference_display)
        self.decoder = self._new_decoder()
        self.boost_timing = BoostTiming()
        self.boost_response = BoostFanResponse()
        self._received_at: float | None = None
        self._delivery_size = 0
        self._batch_since: float | None = None
        self._tail_times: list[float | None] = []
        self._fragment_times: list[float | None] = []
        self._split_calendar = False
        self._reader: ReceiptReader | None = None
        self.fan_observation = FanObservation(self._bde_session.invalidate_eco_evidence)

    def _new_decoder(self) -> Decoder:
        return Decoder(
            self._observe_validated_frame,
            on_validated_packet=self._bde_session.observe_reservation,
        )

    @property
    def bde_permissions(self) -> frozenset[str]:
        return self._bde_session.permissions

    def configure_bde_controls(self, permissions: frozenset[str]) -> None:
        self._bde_session.configure(permissions)

    async def async_bde_control(
        self,
        key: str,
        value: str | int | bool | float,
        *,
        context: Context | None = None,
    ) -> None:
        await self._bde_session.execute(key, value, context=context)

    async def start(self, entry) -> None:
        await self._bde_session.open(entry)
        await self.clock.open(entry)
        try:
            restore_captures(self, entry)
            self.task = entry.async_create_background_task(
                self.hass, self._run(), "proxon_hesp_receiver"
            )
            self._schedule_expiry()
            async with asyncio.timeout(25):
                await self.ready.wait()
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        entry = self._bde_session.entry
        await self.clock.close()
        await self._bde_session.close()
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self._next_general_expiry = None
        try:
            if self.task:
                self.task.cancel()
                with suppress(asyncio.CancelledError):
                    await self.task
        finally:
            self.task = None
            retain_captures(self, entry)
        self.connected = False
        self.bde_display.reset()
        self.boost_timing.reset()
        self.boost_response.reset()
        self.fan_observation.reset()
        self.heat_recovery.reset()
        self.values.clear()
        self._rejected_inputs.clear()
        self.listeners.clear()
        self.diagnostic_listeners.clear()
        self._failed_listeners.clear()

    async def _run(self) -> None:
        delay = 1
        while True:
            try:
                async with open_receiver(
                    self.host, self.port, self._set_writer
                ) as reader:
                    self._reader = reader if isinstance(reader, ReceiptReader) else None
                    self.connected = True
                    self._notify()
                    self._notify_diagnostics()
                    async for readings in receive(
                        reader,
                        self.decoder,
                        on_data=partial(self._capture_data, reader=reader),
                        include_rejected=True,
                        on_processed=self._bde_session.processed,
                    ):
                        observation_changed = self._observation_changed
                        self._observation_changed = False
                        if not readings:
                            if self._calendar_seen:
                                self.clock.reject_batch()
                                self._calendar_seen = self._bad_calendar_batch = False
                            if observation_changed:
                                # Direct BDE replies may update derived values.
                                # Do not re-report unrelated regular telemetry.
                                self._notify(readings)
                            continue
                        now = time.monotonic()
                        self.last_valid_received = datetime.now(UTC)
                        for index, reading in enumerate(readings):
                            self.values[reading.key] = (
                                reading,
                                self._sample_time(index, now),
                            )
                        # A valid flag earlier in this same receive can still
                        # be superseded by a raw-only 01F8 at the end.
                        if "intensive_ventilation" in self._rejected_inputs:
                            self.values.pop("intensive_ventilation", None)
                        # The cache only retains the last value for each key.
                        # Process each edge with its own first-byte timestamp.
                        for index, reading in enumerate(readings):
                            since = self._sample_time(index, now)
                            if reading.key == "compressor_rpm":
                                self.event_capture.observe_rpm(
                                    reading.value, since=since
                                )
                            elif reading.key == "experimental_status_0208":
                                self.event_capture.observe_status(
                                    reading.value, since=since
                                )
                            else:
                                self.event_capture.observe_raw_bit(
                                    reading.key, reading.value, since=since
                                )
                        if self._calendar_seen and not self._bad_calendar_batch:
                            self._bad_calendar_batch = not self.clock.consistent_batch(
                                readings, now
                            )
                        self.clock.received(
                            None if self._split_calendar else self._received_at,
                            True,
                            self._calendar_seen and not self._bad_calendar_batch,
                        )
                        if self._bad_calendar_batch:
                            self.clock.reject_batch()
                        self._calendar_seen = self._bad_calendar_batch = False
                        pending = self._clock_pending
                        if pending is not None and not pending.done():
                            latest_calendar = next(
                                (
                                    reading.value
                                    for reading in reversed(readings)
                                    if reading.key == "uptime"
                                ),
                                None,
                            )
                            if (
                                self.clock.latest is not None
                                and self.decoder.last_calendar_valid
                                and self.clock.confirmable(latest_calendar)
                            ):
                                pending.set_result(True)
                        delay = 1
                        self.last_error = None
                        self.ready.set()
                        self._notify(readings)
            except (OSError, TimeoutError, NoSupportedData) as err:
                # Do not expose endpoint or raw traffic through diagnostics/logs.
                self.last_error = type(err).__name__
                _LOGGER.debug("Receiver reconnect: %s", self.last_error)
            finally:
                self._reader = None
                self._set_writer(None)
                self.connected = False
                self.bde_display.reset()
                self.boost_timing.reset()
                self.boost_response.reset()
                self.fan_observation.reset()
                self.heat_recovery.reset()
                self.values.clear()
                self._rejected_inputs.clear()
                self.event_capture.disconnect()
                self.capture.stop("disconnected")
                self._notify()
                self._notify_diagnostics()
            for name, value in asdict(self.decoder.stats).items():
                setattr(
                    self.previous_stats,
                    name,
                    getattr(self.previous_stats, name) + value,
                )
            self.decoder = self._new_decoder()
            self.reconnects += 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    def _sample_time(self, index: int, now: float) -> float:
        # Waiting for the event loop must not extend a sample's lifetime.
        # Only the leading readings can span reads.
        since = (
            self._fragment_times[index]
            if index < len(self._fragment_times)
            else self._batch_since
        )
        return now if since is None else since

    def _observe_validated_frame(self, source: str, readings: list[Reading]) -> None:
        # The decoder notifies before consuming this frame. If it holds
        # more bytes than this read supplied, the frame began earlier.
        retained = len(self.decoder.buffer) - self._delivery_size
        split_frame = retained > 0
        if 0 < retained <= len(self._tail_times) and source not in _DIRECT_REPLIES:
            # Direct panel replies are observed but never enter receive()'s
            # list of periodic readings. One packet can yield several values.
            self._fragment_times.extend([self._tail_times[-retained]] * len(readings))
        if source == "uptime":
            self._calendar_seen = True
            self._split_calendar |= split_frame
            self._bad_calendar_batch |= not self.decoder.last_calendar_valid
            self._observation_changed = True
        # Inspect in wire order, including empty results in a multi-frame read.
        if key := _INPUT_BY_SOURCE.get(source):
            if any(reading.key == key for reading in readings):
                self._rejected_inputs.discard(key)
            else:
                self._rejected_inputs.add(key)
                self._observation_changed = True
        previous_deadlines = self._observation_deadlines()
        # Publish only after the receive loop has cached this batch's readings.
        now = time.monotonic()
        # A checksum completed in a later read does not date the whole frame.
        received = None if split_frame else self._received_at
        if self._bde_session.reference:
            self._bde_session.observe_setting(source, readings, received, now)
            self.boost_response.observe(source, readings, received, now)
            self.boost_timing.observe(source, readings, received, processed_at=now)
            # An unmapped preset can cancel the estimate while leaving
            # both the flag deadline and the confirmed start duration intact.
            self._observation_changed |= source == BDE_DURATION_KEY
            self._observation_changed |= self.fan_observation.observe(
                source, readings, received, processed_at=now
            )
        if source in _DIRECT_REPLIES:
            # Clear just this reply if its transport time is ambiguous. The
            # direct diagnostics must expire even when HA resumes late.
            if received is None or not 0 <= now - received < STALE_SECONDS:
                self.bde_display.observe(source, [], now)
            else:
                self.bde_display.observe(source, readings, received)
        else:
            self._observation_changed |= self.bde_display.observe(source, readings, now)
        self._observation_changed |= self.heat_recovery.observe(source, readings, now)
        if (
            self.timer is not None
            and previous_deadlines != self._observation_deadlines()
        ):
            self._observation_changed = True
            self._schedule_expiry()

    def _observation_deadlines(self) -> tuple[float | None, ...]:
        return (
            self.fan_observation.expires_at,
            self.boost_timing.expires_at,
            self.bde_display.preset_expires_at,
            self.bde_display.expires_at,
            self.bde_display.green_led_expires_at,
            self.bde_display.fan_level_expires_at,
            self.bde_display.post_defrost_fan_expires_at,
            self.bde_display.comfort_fan_expires_at,
            self.heat_recovery.expires_at,
        )

    def eco_observable(self) -> bool:
        return (
            self.connected
            and self._bde_session.reference
            and self.fan_observation.mode(time.monotonic())
            in ("eco_winter", "eco_summer")
        )

    def eco_selection(self) -> int | None:
        if self.connected and self._bde_session.reference:
            return self.fan_observation.selection(time.monotonic())
        return None

    def fan_comparison(self) -> dict | None:
        if self.connected and self._bde_session.reference:
            return self.fan_observation.comparison(time.monotonic(), self.bde_display)
        return None

    def confirm_boost_start(self, sent: float, confirmed: float, minutes: int) -> None:
        if self.connected and self._bde_session.reference:
            self.boost_timing.confirm(sent, confirmed, minutes, time.monotonic())
            if self.timer is not None:
                self._schedule_expiry()

    def boost_status(self) -> dict | None:
        active = self.get("intensive_ventilation")
        if not self._bde_session.reference or active is None:
            return None
        now = time.monotonic()
        status = self.boost_timing.snapshot(active.value, now)
        if preset := self.bde_display.setting_readback(BDE_DURATION_KEY, now):
            status["preset_readback_minutes"] = preset["minutes"]
        return status

    def get_bde_operating_display(self) -> str | None:
        if not self.connected:
            return None
        return self.bde_display.value(time.monotonic())

    def get_bde_operating_display_state(self) -> str | None:
        if not self.connected:
            return None
        return self.bde_display.operating_state(time.monotonic())

    def get_bde_green_led(self) -> bool | None:
        if not self.connected or self.profile != PROFILE:
            return None
        return self.bde_display.green_led(time.monotonic())

    @callback
    def configure_p2_reference_display(self, enabled: bool) -> None:
        """Apply the confirmed BDE selection without replacing the receiver."""
        enabled = enabled and self.profile == PROFILE
        if self._bde_session.reference != enabled:
            self._bde_session.disconnect()
        self._bde_session.reference = enabled
        if not enabled:
            self._bde_session.configure(frozenset())
        if self.bde_display.configure_p2_reference(enabled):
            self.boost_timing.reset()
            self.boost_response.reset()
            self.fan_observation.reset()
            self.heat_recovery.enabled = enabled
            self.heat_recovery.reset()
            if self.timer is not None:
                self._schedule_expiry()
            self._notify()

    @callback
    def _set_writer(self, writer) -> None:
        if self.writer is not writer:
            self._bde_session.disconnect()
            self.boost_timing.reset()
            self.boost_response.reset()
            self.fan_observation.reset()
            self.clock.disconnect()
        self.writer = writer

    @property
    def pending_input(self) -> bool:
        return self._reader is not None and self._reader.has_pending_data

    @property
    def receiver_closed(self) -> bool:
        # A half-close can reach the reader before the receiver task resumes.
        return self._reader is not None and (
            self._reader.at_eof() or self._reader.exception() is not None
        )

    async def sync_clock(self, *, source: str = "manual") -> None:
        """All calendar triggers use the same one-shot interlock."""
        if self._bde_session.blocked:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bde_control_blocked"
            )
        await self.clock.sync(source)

    @callback
    def _capture_data(
        self,
        data: bytes,
        received_at: float | None = None,
        *,
        reader: asyncio.StreamReader | None = None,
    ) -> None:
        # A queued or merged read cannot establish a new receipt timestamp.
        self._received_at = received_at
        # Keep one timestamp per byte only for the decoder's short suffix.
        # It can span many reads and contain discarded bytes before a header.
        tail = len(self.decoder.buffer)
        older = max(0, tail - self._delivery_size)
        self._tail_times = self._tail_times[-older:] if older else []
        self._tail_times.extend([self._batch_since] * (tail - older))
        self._batch_since = (
            reader.oldest_received_at
            if isinstance(reader, ReceiptReader)
            else received_at
        )
        self._fragment_times.clear()
        self._delivery_size = len(data)
        self._split_calendar = False
        if received_at is None and isinstance(reader, ReceiptReader):
            self._bde_session.feed(data, None, batch=reader.batch)
        else:
            self._bde_session.feed(data, received_at)
        self.capture.feed(data)
        self.event_capture.feed(data)

    @callback
    def listen(
        self, listener: Callable[[], None], *, source: str | None = None
    ) -> Callable[[], None]:
        """Subscribe to one directly measured field or every derived-state update."""
        self.listeners[listener] = source

        def remove() -> None:
            self.listeners.pop(listener, None)
            self._failed_listeners.discard(listener)

        return remove

    def _notify_listener(self, listener: Callable[[], None]) -> None:
        # A failed HA entity must not stop telemetry, recording or expiry.
        # Keep the error local to UI callbacks, never catch receiver errors.
        try:
            listener()
        except Exception as err:
            if listener not in self._failed_listeners:
                _LOGGER.warning("Entity update failed (%s)", type(err).__name__)
                if listener in self.listeners or listener in self.diagnostic_listeners:
                    self._failed_listeners.add(listener)
        else:
            self._failed_listeners.discard(listener)

    @callback
    def _notify(self, readings: list[Reading] | None = None) -> None:
        # A new sample reports its own value even if identical. Avoid asking
        # HA to report every unrelated sensor in the time before the next
        # frame. Also invalidate stale fields between the regular sweeps.
        # Disconnect, expiry and configuration still update all.
        sources = None
        if readings is not None:
            sources = {r.key for r in readings}
            if "raw_118000_01f8" in sources:
                sources.add("intensive_ventilation")
            cutoff = time.monotonic() - STALE_SECONDS
            sources.update(
                k for k, (_, stamp) in self.values.items() if stamp <= cutoff
            )
        for listener, source in tuple(self.listeners.items()):
            if sources is None or source is None or source in sources:
                self._notify_listener(listener)

    @callback
    def listen_diagnostics(self, listener: Callable[[], None]) -> Callable[[], None]:
        self.diagnostic_listeners.add(listener)

        def remove() -> None:
            self.diagnostic_listeners.discard(listener)
            self._failed_listeners.discard(listener)

        return remove

    @callback
    def _notify_diagnostics(self) -> None:
        for listener in tuple(self.diagnostic_listeners):
            self._notify_listener(listener)

    def _schedule_expiry(self) -> None:
        now = time.monotonic()
        if self._next_general_expiry is None:
            self._next_general_expiry = now + 5
        deadline = self._next_general_expiry
        for expiry in self._observation_deadlines():
            if expiry is not None:
                deadline = min(deadline, expiry + _BDE_EXPIRY_MARGIN)
        if self.timer is not None:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(
            max(_BDE_EXPIRY_MARGIN, deadline - now), self._expire
        )

    @callback
    def _expire(self) -> None:
        self.timer = None
        now = time.monotonic()
        expired = []
        general_due = (
            self._next_general_expiry is None or now >= self._next_general_expiry
        )
        if general_due:
            # Earlier display deadlines must not move the general sweep or
            # diagnostics notifications away from their five-second cadence.
            expired = [
                key
                for key, (_, stamp) in self.values.items()
                if not self.connected or now - stamp >= STALE_SECONDS
            ]
            for key in expired:
                del self.values[key]
            self._next_general_expiry = now + 5
        display_expired = self.bde_display.expire(now)
        heat_recovery_expired = self.heat_recovery.expire(now)
        boost_expired = self.boost_timing.expire(now)
        fan_expired = self.fan_observation.expire(now)
        if (
            expired
            or display_expired
            or heat_recovery_expired
            or boost_expired
            or fan_expired
        ):
            self._notify()
        if general_due:
            self._notify_diagnostics()
        self._schedule_expiry()

    def get(self, key: str) -> Reading | None:
        if not self.connected:
            return None
        if key == "device_datetime" and not self.decoder.last_calendar_valid:
            return None
        if key == "heat_recovery_estimate":
            estimate = self.get_heat_recovery_estimate()
            return Reading(key, estimate) if estimate is not None else None
        now = time.monotonic()
        if key == "controller_fan_level" and self.profile == PROFILE:
            level, _ = self.controller_fan_level(now)
            return Reading(key, level) if level is not None else None
        return self._reading_at(key, now)

    def validated_input(self, key: str) -> Reading | None:
        """Only use a field when its latest validated source frame supplied it."""
        return None if key in self._rejected_inputs else self.get(key)

    def get_heat_recovery_estimate(self) -> int | None:
        """Read the passive estimate within the currently connected session."""
        if not self.connected:
            return None
        return self.heat_recovery.value(time.monotonic())

    def _reading_at(self, key: str, now: float) -> Reading | None:
        item = self.values.get(key)
        return (
            item[0] if item is not None and 0 <= now - item[1] < STALE_SECONDS else None
        )

    def controller_fan_level(self, now: float) -> tuple[int | None, str | None]:
        """Report the stage with its source basis."""
        if not self.connected:
            return None, None
        status = self.values.get("raw_0208")
        if (
            self.profile == PROFILE
            and status is not None
            and self.bde_display.uses_fan_level_context(status[0].value)
        ):
            level = self.bde_display.fan_level(now)
            if level is not None:
                return level, "reported_status_word"
            level = self.bde_display.post_defrost_fan_level(now)
            if level is not None:
                return level, "derived_status_word"
            return self.bde_display.comfort_fan_level(now)
        reading = self._reading_at("controller_fan_level", now)
        if reading is not None:
            return reading.value, "reported_status_word"
        return None, None

    def fan_control(self, direction: str) -> dict:
        """Describe a received control and how it matches its curve."""
        control = self.get(f"fan_{direction}_control")
        raw = control.value if control is not None else None
        stages = [
            reading.value if reading is not None else None
            for reading in (
                self.get(f"fan_{direction}_stage_{stage}") for stage in range(1, 5)
            )
        ]
        matched = None
        if raw is not None:
            matched = next(
                (
                    value
                    for value in stages
                    if value is not None
                    and isclose(
                        raw / 100, value, rel_tol=0, abs_tol=FAN_CURVE_TOLERANCE
                    )
                ),
                None,
            )
        if not self.connected:
            status = "disconnected"
        elif raw is None:
            status = "control_not_fresh"
        elif matched is not None:
            status = "matched_stage"
        elif None in stages:
            status = "incomplete_curve"
        else:
            status = "no_matching_stage"
        return {
            "raw_control": raw,
            "configured_stages_percent": stages,
            "matched_percent": matched,
            "status": status,
        }

    def diagnostics(self) -> dict:
        now = time.monotonic()
        counters = {
            name: value + getattr(self.previous_stats, name)
            for name, value in asdict(self.decoder.stats).items()
        }
        controls = self._bde_session.diagnostics()
        rejected = self._rejected_inputs - {"temperature_fresh", "fan_supply_rpm"}
        if rejected:
            controls["rejected_inputs"] = sorted(rejected)
        return {
            "integration_version": self.integration_version,
            "profile": self.profile,
            "capture": {
                **self.capture.export(),
                "integration_version": self.integration_version,
                "profile": self.profile,
            },
            "event_capture": {
                **self.event_capture.export(),
                "passive_capture": self.event_capture.export_recent_received(),
                "integration_version": self.integration_version,
                "profile": self.profile,
            },
            "last_valid_received_utc": (
                self.last_valid_received.isoformat()
                if self.last_valid_received
                else None
            ),
            "connected": self.connected,
            "last_error": self.last_error,
            "reconnects": self.reconnects,
            "statistics": counters,
            BDE_BOOST_KEY: (
                self.bde_display.boost_readback(now) if self.connected else None
            ),
            "bde_boost_timer": self.boost_status(),
            "bde_boost_series": (
                self.boost_response.series(now)
                if self.connected and self._bde_session.reference
                else None
            ),
            "bde_boost_fan_response": (
                self.boost_response.snapshot(now)
                if self.connected and self._bde_session.reference
                else None
            ),
            "bde_boost_operations": (
                self.boost_response.operations(now)
                if self.connected and self._bde_session.reference
                else None
            ),
            "bde_boost_last_run": (
                self.boost_timing.last_run(now)
                if self.connected and self._bde_session.reference
                else None
            ),
            **{
                key: self.bde_display.setting_readback(key, now)
                if self.connected
                else None
                for key in SETTING_READBACKS
            },
            **{
                key: self.bde_display.fan_readback(key, now) if self.connected else None
                for key in BDE_FAN_LEVELS
            },
            "fresh_keys": sorted(key for key in self.values if self.get(key)),
            "fan_control": {
                direction: self.fan_control(direction)
                for direction in ("supply", "extract")
            },
            "bde_controls": controls,
            "application_bytes_sent": self.application_bytes_sent,
            "clock_bytes_attempted": self.clock_bytes_attempted,
            "clock_bytes_confirmed": self.clock_bytes_confirmed,
            "clock_sync_status": self.clock_sync_status,
            "clock": self.clock.diagnostics(),
            "clock_sync_target": self.clock_sync_target,
        }
