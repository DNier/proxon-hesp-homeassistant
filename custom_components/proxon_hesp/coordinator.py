"""One connection, per-value freshness and explicit calendar correction."""

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from math import isclose
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .bde_display import BdeDisplay
from .bde_session import BdeSession
from .capture import DURATION, Capture
from .const import FAN_CURVE_TOLERANCE, PROFILE, STALE_SECONDS
from .event_capture import EventCapture
from .heat_recovery import HeatRecoveryEstimate
from .hesp.calendar import calendar_frame, calendar_payload
from .hesp.decoder import BDE_BOOST_KEY, BDE_FAN_LEVELS, Decoder, Reading, Statistics
from .hesp.transport import NoSupportedData, open_receiver, receive

_LOGGER = logging.getLogger(__name__)
# Schedule just beyond the inclusive six-second receipt bound. This also avoids
# immediate rescheduling if the event loop wakes a timer slightly early.
_BDE_EXPIRY_MARGIN = 0.001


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
        self._rejected_outdoor_inputs: set[str] = set()
        self.listeners: set[Callable[[], None]] = set()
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
        self.decoder = Decoder(self._observe_validated_frame)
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
        self._clock_expected: set[int] = set()
        self._clock_last_attempt: float | None = None
        self._bde_session = BdeSession(self, p2_reference_display)

    @property
    def bde_permissions(self) -> frozenset[str]:
        return self._bde_session.permissions

    def configure_bde_controls(self, permissions: frozenset[str]) -> None:
        self._bde_session.configure(permissions)

    async def async_bde_control(
        self, key: str, value: str | int | bool | float
    ) -> None:
        await self._bde_session.execute(key, value)

    async def start(self, entry) -> None:
        self._bde_session.entry = entry
        self.task = entry.async_create_background_task(
            self.hass, self._run(), "proxon_hesp_receiver"
        )
        self._schedule_expiry()
        try:
            async with asyncio.timeout(25):
                await self.ready.wait()
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        self._bde_session.configure(frozenset())
        self._bde_session.entry = None
        self.event_capture.clear()
        self.capture.clear()
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self._next_general_expiry = None
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            self.task = None
        self.connected = False
        self.bde_display.reset()
        self.heat_recovery.reset()
        self.values.clear()
        self._rejected_outdoor_inputs.clear()
        self.listeners.clear()
        self.diagnostic_listeners.clear()

    async def _run(self) -> None:
        delay = 1
        while True:
            try:
                async with open_receiver(
                    self.host, self.port, self._set_writer
                ) as reader:
                    self.connected = True
                    self._notify()
                    self._notify_diagnostics()
                    async for readings in receive(
                        reader,
                        self.decoder,
                        on_data=self._capture_data,
                        include_rejected=True,
                    ):
                        observation_changed = self._observation_changed
                        self._observation_changed = False
                        if not readings:
                            if observation_changed:
                                self._notify()
                            continue
                        now = time.monotonic()
                        self.last_valid_received = datetime.now(UTC)
                        self.values.update(
                            (reading.key, (reading, now)) for reading in readings
                        )
                        for reading in readings:
                            if reading.key == "compressor_rpm":
                                self.event_capture.observe_rpm(reading.value)
                            elif reading.key == "experimental_status_0208":
                                self.event_capture.observe_status(reading.value)
                            else:
                                self.event_capture.observe_raw_bit(
                                    reading.key, reading.value
                                )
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
                                self.decoder.last_calendar_valid
                                and latest_calendar in self._clock_expected
                            ):
                                pending.set_result(True)
                        delay = 1
                        self.last_error = None
                        self.ready.set()
                        self._notify()
            except (OSError, TimeoutError, NoSupportedData) as err:
                # Do not expose endpoint or raw traffic through diagnostics/logs.
                self.last_error = type(err).__name__
                _LOGGER.debug("Receiver reconnect: %s", self.last_error)
            finally:
                self._set_writer(None)
                self.connected = False
                self.bde_display.reset()
                self.heat_recovery.reset()
                self.values.clear()
                self._rejected_outdoor_inputs.clear()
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
            self.decoder = Decoder(self._observe_validated_frame)
            self.reconnects += 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    def _observe_validated_frame(self, source: str, readings: list[Reading]) -> None:
        # A rejected field can leave a normally fresh cached value behind.
        # Exclude it from the T3 comparison, even within a single TCP batch.
        if source in ("temperatures", "fan_speeds"):
            key = "temperature_fresh" if source == "temperatures" else "fan_supply_rpm"
            if any(reading.key == key for reading in readings):
                self._rejected_outdoor_inputs.discard(key)
            else:
                self._rejected_outdoor_inputs.add(key)
                self._observation_changed = True
        previous_deadlines = (
            self.bde_display.expires_at,
            self.bde_display.green_led_expires_at,
            self.bde_display.fan_level_expires_at,
            self.bde_display.post_defrost_fan_expires_at,
            self.bde_display.comfort_fan_expires_at,
            self.heat_recovery.expires_at,
        )
        # Publish only after the receive loop has cached this batch's readings.
        now = time.monotonic()
        self._observation_changed |= self.bde_display.observe(source, readings, now)
        self._observation_changed |= self.heat_recovery.observe(source, readings, now)
        deadlines = (
            self.bde_display.expires_at,
            self.bde_display.green_led_expires_at,
            self.bde_display.fan_level_expires_at,
            self.bde_display.post_defrost_fan_expires_at,
            self.bde_display.comfort_fan_expires_at,
            self.heat_recovery.expires_at,
        )
        if self.timer is not None and previous_deadlines != deadlines:
            self._schedule_expiry()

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
        self._bde_session.reference = enabled
        if not enabled:
            self._bde_session.configure(frozenset())
        if self.bde_display.configure_p2_reference(enabled):
            self.heat_recovery.enabled = enabled
            self.heat_recovery.reset()
            if self.timer is not None:
                self._schedule_expiry()
            self._notify()

    @callback
    def _set_writer(self, writer) -> None:
        if self.writer is not writer:
            self._bde_session.abort()
        self.writer = writer
        if writer is None and self._clock_pending is not None:
            if not self._clock_pending.done():
                self._clock_pending.set_result(False)

    async def sync_clock(self) -> None:
        """One explicit write on the existing connection, never retry on failure."""
        if self._bde_session.pending is not None:
            raise HomeAssistantError("A P2 panel action is in progress")
        if self._clock_pending is not None:
            raise HomeAssistantError("A device time update is already in progress")
        writer = self.writer
        current = self.get("uptime")
        if writer is None or writer.is_closing() or current is None:
            raise HomeAssistantError("Fresh device calendar data is required")
        now = time.monotonic()
        if self._clock_last_attempt is not None and now - self._clock_last_attempt < 30:
            raise HomeAssistantError(
                "Please wait 30 seconds before another time update"
            )
        local = datetime.now(ZoneInfo(self.hass.config.time_zone))
        try:
            frame = calendar_frame(local)
        except ValueError as err:
            raise HomeAssistantError("Home Assistant date cannot be encoded") from err
        self.clock_sync_target = local.isoformat(timespec="minutes")
        expected = int.from_bytes(calendar_payload(local), "little")
        if current.value == expected:
            self.clock_sync_status = "already_current"
            self._notify_diagnostics()
            return
        self._clock_last_attempt = now
        self._clock_expected = {expected}
        following = local + timedelta(minutes=1)
        if following.year <= 2127:
            self._clock_expected.add(
                int.from_bytes(calendar_payload(following), "little")
            )
        pending = self._clock_pending = asyncio.get_running_loop().create_future()
        self.clock_sync_status = "waiting"
        self._notify_diagnostics()
        try:
            # No await between checking the connection and the single write.
            self.clock_bytes_attempted += len(frame)
            writer.write(frame)
            self.application_bytes_sent += len(frame)
            async with asyncio.timeout(20):
                await writer.drain()
                confirmed = await pending
            latest = self.get("uptime")
            if (
                not confirmed
                or self.writer is not writer
                or not self.decoder.last_calendar_valid
                or latest is None
                or latest.value not in self._clock_expected
            ):
                raise HomeAssistantError(
                    "Expected device time was not retained on the same connection"
                )
            self.clock_bytes_confirmed += len(frame)
            self.clock_sync_status = "confirmed"
        except asyncio.CancelledError:
            self.clock_sync_status = "unconfirmed"
            raise
        except (OSError, TimeoutError, HomeAssistantError) as err:
            self.clock_sync_status = "unconfirmed"
            raise HomeAssistantError(
                "Device time update unconfirmed; check the BDE before retrying"
            ) from err
        finally:
            if not pending.done():
                pending.cancel()
            self._clock_pending = None
            self._clock_expected.clear()
            self._notify_diagnostics()

    @callback
    def _capture_data(self, data: bytes) -> None:
        self._bde_session.feed(data)
        self.capture.feed(data)
        self.event_capture.feed(data)

    @callback
    def listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        self.listeners.add(listener)
        return lambda: self.listeners.discard(listener)

    @callback
    def _notify(self) -> None:
        for listener in tuple(self.listeners):
            listener()

    @callback
    def listen_diagnostics(self, listener: Callable[[], None]) -> Callable[[], None]:
        self.diagnostic_listeners.add(listener)
        return lambda: self.diagnostic_listeners.discard(listener)

    @callback
    def _notify_diagnostics(self) -> None:
        for listener in tuple(self.diagnostic_listeners):
            listener()

    def _schedule_expiry(self) -> None:
        now = time.monotonic()
        if self._next_general_expiry is None:
            self._next_general_expiry = now + 5
        deadline = self._next_general_expiry
        for expiry in (
            self.bde_display.expires_at,
            self.bde_display.green_led_expires_at,
            self.bde_display.fan_level_expires_at,
            self.bde_display.post_defrost_fan_expires_at,
            self.bde_display.comfort_fan_expires_at,
            self.heat_recovery.expires_at,
        ):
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
        if expired or display_expired or heat_recovery_expired:
            self._notify()
        if general_due:
            self._notify_diagnostics()
        self._schedule_expiry()

    def get(self, key: str) -> Reading | None:
        if not self.connected:
            return None
        if key == "heat_recovery_estimate":
            estimate = self.get_heat_recovery_estimate()
            return Reading(key, estimate) if estimate is not None else None
        now = time.monotonic()
        if key == "controller_fan_level" and self.profile == PROFILE:
            level, _ = self.controller_fan_level(now)
            return Reading(key, level) if level is not None else None
        return self._reading_at(key, now)

    def outdoor_input(self, key: str) -> Reading | None:
        """Only use a field when its latest validated source frame supplied it."""
        return None if key in self._rejected_outdoor_inputs else self.get(key)

    def get_heat_recovery_estimate(self) -> int | None:
        """Read the passive estimate within the currently connected session."""
        if not self.connected:
            return None
        return self.heat_recovery.value(time.monotonic())

    def _reading_at(self, key: str, now: float) -> Reading | None:
        item = self.values.get(key)
        return item[0] if item is not None and now - item[1] < STALE_SECONDS else None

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
            **{
                key: self.bde_display.fan_readback(key, now) if self.connected else None
                for key in BDE_FAN_LEVELS
            },
            "fresh_keys": sorted(key for key in self.values if self.get(key)),
            "fan_control": {
                direction: self.fan_control(direction)
                for direction in ("supply", "extract")
            },
            "bde_controls": self._bde_session.diagnostics(),
            "application_bytes_sent": self.application_bytes_sent,
            "clock_bytes_attempted": self.clock_bytes_attempted,
            "clock_bytes_confirmed": self.clock_bytes_confirmed,
            "clock_sync_status": self.clock_sync_status,
            "clock_sync_target": self.clock_sync_target,
        }
