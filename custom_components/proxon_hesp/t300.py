"""Read-only polling for the explicitly selected T300 V3.8 profile.

Software 0038 is a compatibility check for that selection, not a hardware ID.
The supplied unit owns framing, addressing, timeouts and connection lifecycle.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError, ModbusUnit

from .const import CONF_UNIT_ID, DEFAULT_T300_UNIT_ID
from .t300_acquisition import T300Acquisition
from .t300_clock import decode_clock

_LOGGER = logging.getLogger(__name__)
POLL_INTERVAL = timedelta(seconds=30)
INTER_READ_DELAY = 0.1
_INVALID_WORDS = frozenset((0xFFFE, 0xFFFF))

# Function, zero-based address, public data key, interpretation.
# Read software first so an unsupported firmware never receives the full poll.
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


def _single_word(words: list[int]) -> int:
    """Reject malformed transport responses instead of reporting stale success."""
    if (
        not isinstance(words, list)
        or len(words) != 1
        or type(words[0]) is not int
        or not 0 <= words[0] <= 0xFFFF
    ):
        raise UpdateFailed("invalid_single_register_response")
    return words[0]


def _value(word: int, interpretation: str) -> str | float | int | bool | None:
    if interpretation == "software":
        if word != 38:
            raise UpdateFailed("unsupported_firmware")
        return f"{word:04d}"
    if word in _INVALID_WORDS:
        return None
    if interpretation == "temperature":
        value = (word - 1000) / 10
        return value if -50 <= value <= 160 else None
    if interpretation == "target":
        value = word / 10
        return value if 5 <= value <= 80 else None
    if interpretation == "percent":
        return word if word <= 100 else None
    return bool(word) if word in (0, 1) else None


class T300Coordinator(DataUpdateCoordinator[dict]):
    """Publish a complete successful poll; no writes, scans, blocks or retries."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, unit: ModbusUnit
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="T300",
            update_interval=POLL_INTERVAL,
        )
        self.unit = unit
        self.closing = False
        self.operation_lock = asyncio.Lock()
        self.acquisition = T300Acquisition(
            hass,
            operation_lock=self.operation_lock,
            unit_id=(entry.data if entry is not None else {}).get(
                CONF_UNIT_ID, DEFAULT_T300_UNIT_ID
            ),
        )
        self.last_poll: dict = {}
        self._poll_id = 0
        self._timezone = ZoneInfo(hass.config.time_zone)

    async def _read_word(self, function: int, address: int) -> int:
        recording_at_start = self.acquisition.recording
        started_utc = datetime.now(UTC)
        started_mono = time.monotonic_ns()
        words = None
        error = None
        try:
            read = (
                self.unit.read_input_registers
                if function == 4
                else self.unit.read_holding_registers
            )
            response = await read(address, 1)
            word = _single_word(response)
            words = [word]
            return word
        except asyncio.CancelledError:
            error = "cancelled"
            raise
        except (ModbusError, OSError, ValueError, UpdateFailed) as err:
            error = (
                "invalid_single_register_response"
                if isinstance(err, UpdateFailed)
                else type(err).__name__
            )
            raise
        finally:
            if recording_at_start:
                self.acquisition.recorder.record(
                    function=function,
                    address=address,
                    count=1,
                    words=words,
                    poll_id=self._poll_id,
                    request_start_utc=started_utc,
                    request_end_utc=datetime.now(UTC),
                    request_start_monotonic_ns=started_mono,
                    request_end_monotonic_ns=time.monotonic_ns(),
                    error=error,
                )

    async def _read_candidates(self) -> None:
        for key, reads in self.acquisition.due():
            words = []
            error = None
            started = time.monotonic()
            try:
                for function, address in reads:
                    if not self.acquisition.recording:
                        error = "capture_ended_during_candidate"
                        break
                    await asyncio.sleep(INTER_READ_DELAY)
                    if not self.acquisition.recording:
                        error = "capture_ended_during_candidate"
                        break
                    words.append(await self._read_word(function, address))
                if error is None and key == "clock":
                    if words[:7] != words[7:] or time.monotonic() - started >= 60:
                        error = "clock_changed_during_read"
                    else:
                        # The codec rejects ambiguous 12h/DST representations.
                        try:
                            decode_clock(
                                words[:7],
                                timezone=self._timezone,
                                observed_at=datetime.now(UTC),
                            )
                        except ValueError as err:
                            error = str(err)
                if error is None and key == "legionella_elapsed":
                    if (
                        not 0 <= words[0] <= words[2] < 7200
                        or words[1] != words[3]
                        or time.monotonic() - started >= 60
                    ):
                        error = "counter_changed_during_read"
            except ModbusError, OSError, UpdateFailed:
                error = "candidate_read_failed"
            except ValueError:
                error = "candidate_read_failed"
            self.acquisition.candidate_result(key, words, error)

    async def _poll(self) -> dict:
        values = {}
        for index, (function, address, key, interpretation) in enumerate(READ_PLAN):
            if index:
                await asyncio.sleep(INTER_READ_DELAY)
            try:
                word = await self._read_word(function, address)
            except (ModbusError, OSError, ValueError) as error:
                raise UpdateFailed("T300 Modbus read failed") from error
            values[key] = _value(word, interpretation)
        await self._read_candidates()
        return values

    async def _async_update_data(self) -> dict:
        # Also reserved for the complete future pre-read/write/readback operation.
        async with self.operation_lock:
            if self.closing:
                raise UpdateFailed("entry_unloading")
            self._poll_id += 1
            started = datetime.now(UTC)
            mono = time.monotonic_ns()
            successful = False
            try:
                values = await self._poll()
                successful = True
                return values
            finally:
                self.last_poll = {
                    "poll_id": self._poll_id,
                    "started_at_utc": started.isoformat(),
                    "finished_at_utc": datetime.now(UTC).isoformat(),
                    "duration_ns": time.monotonic_ns() - mono,
                    "success": successful,
                }
                await self.acquisition.flush()
