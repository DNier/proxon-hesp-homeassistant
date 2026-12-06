"""Read-only default polling with unreleased T300 control preparation.

Software 0038 is a compatibility check for that selection, not a hardware ID.
The supplied unit owns framing, addressing, timeouts and connection lifecycle.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError, ModbusUnit

from .const import (
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_UNIT_ID,
    DEFAULT_T300_UNIT_ID,
)
from .t300_acquisition import INDEPENDENT_GROUPS, T300Acquisition
from .t300_clock import decode_clock
from .t300_clock_qualification import ClockMinuteResult
from .t300_commands import CommandRejected, CommandResult, T300Commands, WritePolicy
from .t300_write_plan import propose_d04, propose_target_temperature

if TYPE_CHECKING:
    from .t300_write_guard import T300WriteGuard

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
    """Publish complete polls; controls need a separate explicit owner binding."""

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
        self._entry = entry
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
        # The default remains the same 17 reads. An explicitly opted-in setup
        # can bind one strict owner and its durable guard below.
        self.commands: T300Commands | None = None
        self.control_capabilities: frozenset[str] = frozenset()
        self.control_state: dict = {
            "legionella_config": None,
            "device_datetime": None,
            "clock_words": None,
            "clock_observation": None,
        }
        self._target_raw: int | None = None
        self._bound_control_binding: dict | None = None
        self._readonly_reconciliation = False

    def prepare_readonly_reconciliation(self, write_guard: T300WriteGuard) -> None:
        """Use existing history and the current reader; never acquire a writer."""
        from .t300_connection import command_guard_binding

        if (
            self.commands is not None
            or self.closing
            or self._entry is None
            or not write_guard.ready
            or write_guard.entry_id != self._entry.entry_id
            or write_guard.binding != command_guard_binding(self._entry)
        ):
            raise ValueError("t300_write_guard_binding_mismatch")
        self._readonly_reconciliation = True
        self._bound_control_binding = write_guard.binding
        self.commands = T300Commands(
            self.unit,
            self.operation_lock,
            WritePolicy(),
            write_guard=write_guard,
            is_current=self._control_owner_current,
            can_write=lambda: False,
            on_result=self._control_result,
        )

    def prepare_controls(
        self, write_guard: T300WriteGuard, policy: WritePolicy
    ) -> None:
        """Bind only to this existing owner's independently verified port.

        Explicit control setup calls this after its strict port is open. It
        neither connects nor writes; the calendar procedure remains unverified.
        """
        if self.commands is not None or self.closing:
            raise ValueError("t300_controls_already_bound_or_closing")
        if getattr(
            self.unit, "single_frame_writes_verified", False
        ) is not True or not callable(getattr(self.unit, "write_register_once", None)):
            raise ValueError("t300_single_frame_transport_unverified")
        if not write_guard.ready:
            raise ValueError("t300_write_guard_not_initialized")
        from .t300_connection import command_guard_binding

        port_config = getattr(self.unit, "config", None)
        if (
            self._entry is None
            or port_config is None
            or write_guard.entry_id != self._entry.entry_id
            or write_guard.binding != command_guard_binding(self._entry)
            or write_guard.binding
            != command_guard_binding(self._entry, port_config=port_config)
        ):
            raise ValueError("t300_write_guard_binding_mismatch")
        self.commands = T300Commands(
            self.unit,
            self.operation_lock,
            policy,
            write_guard=write_guard,
            is_current=self._control_owner_current,
            can_write=self._control_write_ready,
            on_result=self._control_result,
        )
        self._bound_control_binding = write_guard.binding
        self.control_capabilities = (
            policy.allowed_capabilities if policy.enabled else frozenset()
        )

    def _control_owner_current(self) -> bool:
        if not (
            not self.closing
            and not self.hass.is_stopping
            and self._entry is not None
            and getattr(self._entry, "runtime_data", None) is self
            and self._control_options_current()
        ):
            return False
        from .t300_connection import command_guard_binding

        try:
            binding = command_guard_binding(self._entry)
            if self._readonly_reconciliation:
                return self._bound_control_binding == binding
            port_config = getattr(self.unit, "config", None)
            return (
                port_config is not None
                and self._bound_control_binding == binding
                and self._bound_control_binding
                == command_guard_binding(self._entry, port_config=port_config)
            )
        except AttributeError, KeyError, TypeError, ValueError:
            return False

    def _control_options_current(self) -> bool:
        if getattr(self, "control_owner", None) is None:
            return True
        return all(
            self._entry.options.get(option) is True
            for capability, option in (
                ("legionella_config", CONF_T300_LEGIONELLA_CONTROL),
                ("clock_minute_qualification", CONF_T300_CLOCK_MINUTE_QUALIFICATION),
            )
            if capability in self.control_capabilities
        )

    def _control_write_ready(self) -> bool:
        return (
            self.last_update_success
            and not self.acquisition.recording
            and (self.data or {}).get("software") == "0038"
            and (self.data or {}).get("modbus_write_enabled") is True
        )

    def _control_result(self, result: CommandResult | ClockMinuteResult) -> None:
        # Called while the same operation lock still serializes polls and the
        # full command. A later poll can never be overwritten by this readback.
        if result.capability == "clock_minute_qualification":
            self.control_state["clock_words"] = None
            self.control_state["clock_observation"] = None
            words = getattr(result, "after_words", None)
            observations = getattr(result, "after_observations", ())
            if (
                result.status in ("readback_verified", "explicitly_reconciled")
                and words is not None
                and observations
                and observations[-1].words == words
                and len(observations[-1].requests) == 14
            ):
                observation = observations[-1]
                first, last = observation.requests[0], observation.requests[-1]
                self.control_state["clock_words"] = list(words)
                self.control_state["clock_observation"] = {
                    "words": list(words),
                    "request_start_utc": first.start_utc,
                    "request_end_utc": last.end_utc,
                    "request_start_monotonic_ns": first.start_monotonic_ns,
                    "request_end_monotonic_ns": last.end_monotonic_ns,
                    "semantics": "last_confirmed_observation_not_a_ticking_clock",
                }
            self.async_update_listeners()
            return
        if result.after_raw is None:
            return
        if result.capability == "legionella_config":
            self.control_state["legionella_config"] = bool(result.after_raw)
            self.async_update_listeners()
        elif result.capability == "target_temperature":
            self._target_raw = result.after_raw
            data = dict(self.data or {})
            data["target_temperature"] = result.after_raw / 10
            # A targeted readback is not a successful full 17-word poll. Keep
            # its availability and timer unchanged, including after reconcile.
            self.data = data
            self.async_update_listeners()

    async def async_set_legionella(self, desired: bool) -> CommandResult:
        if self.commands is None:
            raise CommandRejected("t300_writes_disabled")
        before = self.control_state["legionella_config"]
        if type(before) is not bool:
            raise CommandRejected("t300_configuration_not_observed")
        return await self.commands.apply(
            propose_d04(desired), expected_before_raw=int(before)
        )

    async def async_set_target_temperature(self, desired: float) -> CommandResult:
        if self.commands is None or self.commands.policy.temperature_range is None:
            raise CommandRejected("t300_temperature_write_range_unverified")
        if self._target_raw is None:
            raise CommandRejected("t300_configuration_not_observed")
        return await self.commands.apply(
            propose_target_temperature(
                desired, write_range=self.commands.policy.temperature_range
            ),
            expected_before_raw=self._target_raw,
        )

    async def async_set_device_datetime(self, desired: datetime) -> None:
        # Native entity preparation is not evidence for a writable calendar.
        raise CommandRejected("t300_clock_write_procedure_unverified")

    async def async_qualify_clock_minute(self, *, expected_words, target_minute):
        """One explicitly requested experiment; never expose a DateTime control."""
        if self.commands is None:
            raise CommandRejected("t300_writes_disabled")
        self.control_state["clock_words"] = None
        self.control_state["clock_observation"] = None
        self.async_update_listeners()
        return await self.commands.qualify_clock_minute(
            expected_words=expected_words, target_minute=target_minute
        )

    async def async_reconcile_clock_minute(self, *, expected_words, operation_id):
        """Read and retain a complete calendar without a write or rollback."""
        if self.commands is None:
            raise CommandRejected("t300_durable_write_guard_unavailable")
        return await self.commands.reconcile_clock_minute(
            expected_words=expected_words, expected_operation_id=operation_id
        )

    async def _read_controls(self) -> None:
        self.control_state["legionella_config"] = None
        if (
            self.commands is None
            or not self.commands.policy.enabled
            or "legionella_config" not in self.commands.policy.allowed_capabilities
        ):
            return
        try:
            await asyncio.sleep(INTER_READ_DELAY)
            word = await self._read_word(3, 25)
        except ModbusError, OSError, ValueError, UpdateFailed:
            return
        if word in (0, 1):
            self.control_state["legionella_config"] = bool(word)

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
                    try:
                        word = await self._read_word(function, address)
                    except ModbusError, OSError, UpdateFailed, ValueError:
                        error = "candidate_read_failed"
                        if key not in INDEPENDENT_GROUPS:
                            break
                        continue
                    # Preserve the summary's ordered success prefix. Every later
                    # attempt still has its own function/address/raw/error receipt.
                    if error is None:
                        words.append(word)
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
            if key == "target_temperature":
                self._target_raw = word if values[key] is not None else None
        await self._read_controls()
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
