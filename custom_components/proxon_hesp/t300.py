"""Read-only polling for the explicitly selected T300 V3.8 profile.

Software 0038 is a compatibility check for that selection, not a hardware ID.
The supplied unit owns framing, addressing, timeouts and connection lifecycle.
"""

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError, ModbusUnit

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

    async def _async_update_data(self) -> dict:
        values = {}
        for index, (function, address, key, interpretation) in enumerate(READ_PLAN):
            if index:
                await asyncio.sleep(INTER_READ_DELAY)
            read = (
                self.unit.read_input_registers
                if function == 4
                else self.unit.read_holding_registers
            )
            try:
                words = await read(address, 1)
            except (ModbusError, OSError, ValueError) as error:
                raise UpdateFailed("T300 Modbus read failed") from error
            values[key] = _value(_single_word(words), interpretation)
        return values
