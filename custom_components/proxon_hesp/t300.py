"""Read-only default polling with unreleased T300 control preparation.

Software 0038 is a compatibility check for that selection, not a hardware ID.
The supplied unit owns framing, addressing, timeouts and connection lifecycle.
"""

import asyncio
import copy
import json
import logging
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from time import monotonic as _snapshot_time
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError, ModbusUnit

from .clock_observation import dst_shift_minutes
from .const import (
    CONF_T300_CLOCK_AFTER_GAP,
    CONF_T300_CLOCK_DST,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_REFERENCE_STOPPED,
    CONF_UNIT_ID,
    DEFAULT_T300_UNIT_ID,
    T300_BLOCK_CONTROLS,
    T300_BLOCK_STRATEGIES,
    T300_CLOCK_CHECKS,
    T300_READ_ESPHOME_COMBINED,
    T300_READ_ESPHOME_REFERENCE,
)
from .endpoint import owns_endpoint
from .t300_acquisition import INDEPENDENT_GROUPS, T300Acquisition
from .t300_clock import ClockDisplayError, decode_clock, describe_observation
from .t300_clock_pair import (
    MAX_SPAN,
    MIN_SEPARATION,
    ClockReading,
    HostTimeline,
    PairMinute,
    SnapshotInterval,
)
from .t300_clock_qualification import (
    ClockCheck,
    ClockMinuteResult,
    before_deadline,
    read_block_calendar,
)
from .t300_clock_return import ClockReturn, GapTimeline
from .t300_commands import (
    CommandRejected,
    CommandResult,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
    pending_register,
    readback_source_check,
    reconcile_clock_readback,
    reconcile_register_readback,
    validate_register_expectation,
)
from .t300_minute_guard import GUARD_END_SECOND, GUARD_START_SECOND, minute_edge_delay
from .t300_permissions import (
    configured_permissions,
    counter_snapshot_allowed,
    reference_recovery_enabled,
    runtime_strategy,
)
from .t300_read_diagnostics import (
    BACKEND_INVOKED,
    LOCAL_REFUSAL,
    UNKNOWN_IO,
    ReadDiagnostics,
    begin_read,
    error_code,
)
from .t300_read_recovery import ReadRecovery
from .t300_reference import (
    CLOCK_SNAPSHOT,
    COUNTER_SNAPSHOT,
    REFERENCE_ESPHOME_VERSION,
    REFERENCE_RANGES,
    REFERENCE_SLOW_RESPONSE_SECONDS,
    REFERENCE_SOURCE_COMMIT,
    REFERENCE_STOP_AFTER_FAILED_CYCLES,
    REFERENCE_TIMEOUT_SECONDS,
    read_strategy,
)
from .t300_settings import SETTINGS
from .t300_write_plan import (
    ClockProposal,
    propose_d04,
    propose_setting,
    propose_target_temperature,
)

if TYPE_CHECKING:
    from .t300_write_guard import T300WriteGuard

_LOGGER = logging.getLogger(__name__)
POLL_INTERVAL = timedelta(seconds=30)
INTER_READ_DELAY = 0.1
_INVALID_WORDS = frozenset((0xFFFE, 0xFFFF))
# These reference errors are local refusals or lifecycle/validation faults.
# They latch the stop at once instead of counting as a silent controller.
_REFERENCE_FATAL_CODES = frozenset(
    (
        "disconnect_incomplete",
        "endpoint_already_owned",
        "explicit_reconnect_required",
        "invalid_register_response",
        "invalid_response",
        "port_closing",
        "port_not_started",
        "read_reconnect_not_allowed",
        "reference_firmware_already_read",
        "reference_read_not_allowed",
        "reference_read_only",
        "reference_reopen_not_allowed",
        "unsupported_client_api",
        "unsupported_factory_api",
        "unsupported_runtime_version",
    )
)


class _ReadingNotAllowed(UpdateFailed):
    """A local lifecycle refusal: no request was sent, nothing to count."""


def _utcnow() -> datetime:
    """Wall clock for the minute guard; tests replace it."""
    return datetime.now(UTC)


async def _guard_sleep(delay: float) -> None:
    await asyncio.sleep(delay)


def _countable_reference_error(error: BaseException) -> bool:
    """Only transport I/O without a usable answer uses the failed-cycle budget."""
    if not isinstance(error, (ModbusError, OSError)):
        return False
    try:
        code = getattr(error, "error_code", None)
    except Exception:
        return False
    return code is None or (type(code) is str and code not in _REFERENCE_FATAL_CODES)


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

# Decode existing block contents only. These rows never schedule requests.
_REFERENCE_FIELDS = READ_PLAN + (
    (3, 3, "heat_rod_target", "target"),
    (3, 9, "display_standby", "standby_minutes"),
    (3, 10, "pv_priority_configured", "flag"),
    (3, 25, "legionella_configured", "flag"),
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
    if interpretation == "standby_minutes":
        # Upstream raw bounds only. The 0038 panel shows minutes, not seconds.
        return word if 1 <= word <= 300 else None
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
        options = entry.options if entry is not None else {}
        self.read_profile = read_strategy(options)
        self.strategy = runtime_strategy(options)
        self.reference_read_only = self.strategy == T300_READ_ESPHOME_REFERENCE
        self.uses_reference_blocks = self.strategy in T300_BLOCK_STRATEGIES
        self.reference_recovery_enabled = reference_recovery_enabled(options)
        self.reference_guard = None
        self._reference_software = None
        self._reference_firmware_observation = None
        self._reference_failure = None
        self._reference_cleanup_failed = False
        self._reference_current_reads = []
        self._reference_complete_reads = []
        self._reference_raw = {}
        self._reference_relay_observations: dict[tuple[int, ...], dict] = {}
        self._reference_consecutive_failed_cycles = 0
        self._reference_failed_cycles_total = 0
        self._reference_cycle_failures = []
        self._reference_open_gap = None
        self._reference_gap_timeline: GapTimeline | None = None
        self._reference_last_gap = None
        self._clock_return = ClockReturn(POLL_INTERVAL)
        self._last_manual_clock_reply = None
        self._manual_clock_status = self._manual_clock_utc = None
        self._manual_clock_revision = 0
        self._automatic_clock = None
        self._dst_day = None
        self._stable_poll = None
        self._clock_firmware_epoch: object | None = None
        self._previous_clock_reading: ClockReading | None = None
        self._last_clock_pair = None
        self._pair_minute: PairMinute | None = None
        self._last_ha_minute_comparison = None
        self.last_clock_comparison = None
        self.last_clock_status = None
        self.last_clock_attempt_utc: str | None = None
        self._reader_clock_check: ClockCheck | None = None
        self._last_manual_counter_reply = None
        self._reference_reopens = 0
        self._reference_slow = {"count": 0, "max_duration_ms": None, "recent": []}
        self._minute_edge_waits = 0
        self._minute_edge_wait_seconds = 0.0
        self.closing = False
        self.operation_lock = asyncio.Lock()
        self._poll_finished = asyncio.Condition(self.operation_lock)
        self._readback_generation = 0
        self.acquisition = T300Acquisition(
            hass,
            operation_lock=self.operation_lock,
            unit_id=(entry.data if entry is not None else {}).get(
                CONF_UNIT_ID, DEFAULT_T300_UNIT_ID
            ),
            reference_read_only=self.reference_read_only,
            control_strategy=self.strategy
            if self.strategy in T300_BLOCK_CONTROLS
            else None,
        )
        self.last_poll: dict = {}
        self.published_poll: dict = {}
        self._poll_id = 0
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
        self._stale_settings: set[str] = set()
        self._settings_changed = False
        self._bound_control_binding: dict | None = None
        # HA replaces these immutable mappings before scheduling the update
        # listener. An off/on change still revokes the previous generation.
        self._control_data = entry.data if entry is not None else None
        self._control_options = entry.options if entry is not None else None
        self._bound_control_owner = None
        self._readonly_reconciliation = False
        self._read_observations = ReadDiagnostics()
        self._last_successful_poll = None
        self._read_failure_logged = False
        self._read_recovery = ReadRecovery()
        self._read_recovery_supported = not self.uses_reference_blocks and (
            callable(getattr(unit, "reconnect_for_read", None))
            or callable(getattr(unit, "disconnect", None))
        )
        self._read_entry_configuration = (
            (dict(entry.data), copy.deepcopy(dict(entry.options)))
            if entry is not None
            else None
        )

    @property
    def reference_stopped(self) -> bool:
        return self.uses_reference_blocks and (
            self._reference_failure is not None
            or (
                self._entry is not None
                and self._entry.options.get(CONF_T300_REFERENCE_STOPPED) is True
            )
        )

    def _reference_counter_seconds(self) -> int | None:
        """Decode I59/I60 only for the current, complete reference cycle."""
        # A failed manual snapshot can close the link without failing a poll.
        # Keep the raw history, but expose a current value only on its reader.
        if (
            self.reference_stopped
            or not self._read_recovery_current()
            or getattr(self.unit, "connected", False) is not True
            or not self.last_update_success
            or self.last_poll.get("success") is not True
            or self.last_poll.get("poll_id") != self._poll_id
        ):
            return None
        sample = self._reference_counter_sample(self._poll_id)
        return sample["seconds"] if sample else None

    def _reference_counter_sample(self, poll_id: int) -> dict | None:
        """Bind both words and host timestamps to one complete block response."""
        if len(self._reference_complete_reads) < len(REFERENCE_RANGES):
            return None
        block = self._reference_complete_reads[-1]
        low = self._reference_raw.get("4:59")
        high = self._reference_raw.get("4:60")
        if (
            block["poll_id"] != poll_id
            or (block["function"], block["address"], block["count"]) != (4, 59, 2)
            or block["error"] is not None
            or block["words"] != [low, high]
            or type(low) is not int
            or type(high) is not int
        ):
            return None
        valid = 0 <= low < 7200 and 0 <= high <= 0xFFFF and high not in _INVALID_WORDS
        return {
            "poll_id": poll_id,
            "request_end_utc": block["request_end_utc"],
            "request_end_monotonic_ns": block["request_end_monotonic_ns"],
            "words": [low, high],
            "seconds": 7200 * high + low if valid else None,
        }

    def _record_reference_relays(self) -> None:
        """Keep bounded I23 evidence for each of the 32 binary I24–28 patterns."""
        for block in self._reference_complete_reads:
            if (block["function"], block["address"], block["count"]) != (4, 23, 6):
                continue
            if block["poll_id"] != self._poll_id or block["error"] is not None:
                return
            words = block["words"]
            relays = tuple(words[1:])
            if words[0] in _INVALID_WORDS or any(bit not in (0, 1) for bit in relays):
                return
            sample = {
                "poll_id": self._poll_id,
                "request_end_utc": block["request_end_utc"],
                "words": list(words),
            }
            group = self._reference_relay_observations.setdefault(
                relays, {"samples": 0, "first": sample, "first_different_i23": None}
            )
            group["samples"] += 1
            group["last"] = sample
            if (
                group["first_different_i23"] is None
                and words[0] != group["first"]["words"][0]
            ):
                group["first_different_i23"] = sample
            return

    def _track_clock_firmware(self, firmware: object | None) -> None:
        """Bind polls and manual D06 readings to the same I81 confirmation."""
        if firmware is not self._clock_firmware_epoch:
            self._previous_clock_reading = None
            self._pair_minute = None
            self._clock_return.stop("firmware_changed")
            self._clock_firmware_epoch = firmware

    def _finish_reference_gap(self) -> None:
        """Keep the first complete result after a gap, even if I59/I60 is invalid."""
        # A combined-mode preflight can contradict and later confirm 0038
        # on the same connection, even before the first manual D06 reading.
        self._track_clock_firmware(getattr(self.unit, "clock_firmware_epoch", None))
        gap = self._reference_open_gap
        generation = getattr(self.unit, "generation", None)
        if gap is None:
            if self._reference_complete_reads:
                self._clock_return.poll(self._reference_complete_reads, generation)
            return
        before = gap["before"]
        after = self._reference_counter_sample(self._poll_id)
        elapsed = delta = None
        if before and after:
            elapsed = (
                after["request_end_monotonic_ns"] - before["request_end_monotonic_ns"]
            )
            if before["seconds"] is not None and after["seconds"] is not None:
                delta = after["seconds"] - before["seconds"]
        self._reference_last_gap = {
            **gap,
            "after": after,
            "sample_interval_ns": elapsed,
            "counter_delta_seconds": delta,
        }
        self._reference_open_gap = None
        timeline, self._reference_gap_timeline = self._reference_gap_timeline, None
        if self._reference_software == "0038":
            self._clock_return.returned(
                self._reference_last_gap,
                generation,
                blocks=self._reference_complete_reads,
                timeline=timeline,
            )
            if self._clock_firmware_epoch is None:
                self._clock_return.stop("firmware_changed")

    @property
    def read_diagnostics(self) -> dict:
        """Expose observations without polling or altering connection state."""
        clock_check = getattr(
            self.commands, "last_clock_check", self._reader_clock_check
        )
        result = {
            "last_clock_check": clock_check.snapshot()
            if clock_check is not None
            else None,
            "poll_reads": self._read_observations.snapshot(),
            "transport": getattr(self.unit, "read_diagnostics", None),
            "last_successful_poll": copy.deepcopy(self._last_successful_poll),
            "recovery": self._read_recovery.snapshot(),
            "minute_edge_guard": {
                "no_request_start_from_second": GUARD_START_SECOND,
                "until_second": GUARD_END_SECOND,
                "clock": "host_utc",
                "waits": self._minute_edge_waits,
                "wait_seconds_total": round(self._minute_edge_wait_seconds, 3),
            },
        }
        if self.uses_reference_blocks:
            guard = self.reference_guard
            result["reference"] = {
                "strategy": self.read_profile,
                "source_commit": REFERENCE_SOURCE_COMMIT,
                "esphome_version": REFERENCE_ESPHOME_VERSION,
                "ranges": [list(item) for item in REFERENCE_RANGES],
                "initial_firmware_check": copy.deepcopy(
                    self._reference_firmware_observation
                ),
                "first_failure": copy.deepcopy(self._reference_failure),
                "stopped": self.reference_stopped,
                "saved_stop": (
                    self._entry is not None
                    and self._entry.options.get(CONF_T300_REFERENCE_STOPPED) is True
                ),
                "cleanup_failed": self._reference_cleanup_failed,
                # Even when opted in, never retry a request inside a cycle.
                "automatic_reconnect": self.reference_recovery_enabled,
                "reopen_after_failed_cycle": True,
                "stop_rule": {
                    "timeout_seconds": REFERENCE_TIMEOUT_SECONDS,
                    "stop_after_consecutive_failed_cycles": (
                        REFERENCE_STOP_AFTER_FAILED_CYCLES
                    ),
                    "consecutive_failed_cycles": (
                        self._reference_consecutive_failed_cycles
                    ),
                    "failed_cycles_total": self._reference_failed_cycles_total,
                    "reopens": self._reference_reopens,
                    "recent_cycle_failures": copy.deepcopy(
                        self._reference_cycle_failures
                    ),
                },
                "slow_responses": {
                    "threshold_seconds": REFERENCE_SLOW_RESPONSE_SECONDS,
                    **copy.deepcopy(self._reference_slow),
                },
                "last_attempt_reads": copy.deepcopy(self._reference_current_reads),
                "last_complete_poll_reads": copy.deepcopy(
                    self._reference_complete_reads
                ),
                "last_complete_raw_words": dict(self._reference_raw),
                "relay_observations": copy.deepcopy(
                    list(self._reference_relay_observations.values())
                ),
                "counter_59_60_seconds": self._reference_counter_seconds(),
                "current_read_gap": copy.deepcopy(self._reference_open_gap),
                "last_completed_read_gap": copy.deepcopy(self._reference_last_gap),
                "clock_after_read_gap": self._clock_return.snapshot(),
                "last_manual_clock_reply": copy.deepcopy(self._last_manual_clock_reply),
                "last_clock_comparison": copy.deepcopy(self.last_clock_comparison),
                "last_manual_clock_status": self._manual_clock_status,
                "last_manual_clock_attempt_utc": self._manual_clock_utc,
                "last_automatic_clock_check": copy.deepcopy(self._automatic_clock),
                "last_manual_clock_pair": copy.deepcopy(self._last_clock_pair),
                "last_ha_minute_comparison": copy.deepcopy(
                    self._last_ha_minute_comparison
                ),
                "last_manual_counter_reply": copy.deepcopy(
                    self._last_manual_counter_reply
                ),
                "guard_history_present": guard is not None,
                "guard_ready": guard.ready if guard is not None else None,
                "pending": copy.deepcopy(guard.pending) if guard is not None else None,
                "timing_semantics": "host_API_observations_not_electrical_timestamps",
            }
        return result

    def prepare_readonly_reconciliation(self, write_guard: T300WriteGuard) -> None:
        """Use existing history and the current reader; never acquire a writer."""
        from .t300_connection import command_guard_binding

        if (
            self.reference_read_only
            or self.commands is not None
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
            check_clock_request=self._check_clock_request,
            on_result=self._control_result,
        )

    def prepare_controls(
        self, write_guard: T300WriteGuard, policy: WritePolicy
    ) -> None:
        """Bind only to this existing owner's independently verified port.

        Explicit control setup calls this after its strict port is open. It
        neither connects nor writes; the calendar procedure remains unverified.
        """
        if self.reference_read_only or self.commands is not None or self.closing:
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
            check_clock_request=self._check_clock_request,
            on_result=self._control_result,
            on_uncertain_register=self._invalidate_setting,
            on_before_change=self._observe_setting,
            on_shared_setting=self._store_setting,
            require_control=True,
        )
        self._bound_control_binding = write_guard.binding
        self._bound_control_owner = getattr(self, "control_owner", None)
        self.control_capabilities = (
            policy.allowed_capabilities if policy.enabled else frozenset()
        )

    def _control_owner_current(self) -> bool:
        entry = self._entry
        owner = self._bound_control_owner
        if (
            self.reference_read_only
            or (self.uses_reference_blocks and self.acquisition.recording)
            or not self._read_recovery_current()
            or self.hass.config_entries.async_get_entry(entry.entry_id) is not entry
            or entry.options.get(CONF_T300_REFERENCE_STOPPED, False) is not False
            or entry.data is not self._control_data
            or entry.options is not self._control_options
            or getattr(self, "control_owner", None) is not owner
            or self.commands is None
            or self.commands.port is not self.unit
            or (
                owner is not None
                and (
                    owner.port is not self.unit
                    or owner.guard is not self.commands.write_guard
                )
            )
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
        if self.strategy == T300_READ_ESPHOME_COMBINED:
            try:
                grants = configured_permissions(self._entry.options)
            except ValueError:
                return False
            return (
                bool(grants.settings) and self.control_capabilities == grants.settings
            )
        if getattr(self, "control_owner", None) is None:
            return True
        return (
            "legionella_config" not in self.control_capabilities
            or self._entry.options.get(CONF_T300_LEGIONELLA_CONTROL) is True
        )

    def _control_write_ready(self) -> bool:
        # A detached or disabled entry may still own an unresolved journal.
        # Check endpoint ownership on dispatch, not on read-only reconciliation.
        return (
            not self.reference_read_only
            and self._entry is not None
            and owns_endpoint(self.hass, self._entry)
            and self.last_update_success
            and getattr(self.unit, "connected", True) is True
            and not self._read_recovery.pending
            and not self._read_recovery.in_progress
            and not self.acquisition.recording
            and (self.data or {}).get("software") == "0038"
            and not self.reference_stopped
            and (
                self.strategy in T300_BLOCK_CONTROLS
                or (self.data or {}).get("modbus_write_enabled") is True
            )
        )

    def _invalidate_setting(self, capability: str) -> None:
        # Unchanged requests have no pending write, so several preflight reads
        # can fail independently. Retain the last full sample for diagnostics.
        if self.commands is not None:
            self.commands.observe_setting(capability, None)
        self._stale_settings.add(SETTINGS[capability].data_key)
        self._publish_settings()

    def _publish_settings(self) -> None:
        self._settings_changed = False
        self.async_update_listeners()

    @property
    def reported_values(self) -> dict | None:
        """Only a fresh observation can restore each hidden setting."""
        hidden = self._stale_settings
        if self._firmware_unconfirmed:
            hidden = hidden | {"software"}
        if hidden and self.data:
            return self.data | dict.fromkeys(hidden & self.data.keys())
        return self.data

    @property
    def _firmware_unconfirmed(self) -> bool:
        # A regular seven-block poll reuses the setup identity. Only an
        # explicit I81 observation can supersede a later contradiction.
        return (
            self.uses_reference_blocks
            and hasattr(self.unit, "clock_firmware_epoch")
            and self.unit.clock_firmware_epoch is None
        )

    @contextmanager
    def _watch_command(self):
        """Publish changes even when preflight refused the operation."""
        unit = self.unit
        before = self._firmware_unconfirmed
        try:
            yield
        finally:
            # Usual result callbacks publish the entire block. A preflight
            # can expire before those run. A cancelled waiter must not flush
            # another command's intermediate observation under its lock.
            if (
                unit is self.unit
                and (
                    before != self._firmware_unconfirmed
                    or (self._settings_changed and not self.operation_lock.locked())
                )
                and self._read_recovery_current()
            ):
                self._publish_settings()

    def _control_result(self, result: CommandResult | ClockMinuteResult) -> None:
        # Called while the same operation lock still serializes polls and the
        # full command. A later poll can never be overwritten by this readback.
        if result.capability == "clock_minute_qualification":
            self.control_state["clock_words"] = None
            self.control_state["clock_observation"] = None
            words = getattr(result, "after_words", None)
            observations = getattr(result, "after_observations", ())
            if (
                result.status in ("explicitly_reconciled", "unchanged", "verified")
                and words is not None
                and observations
                and observations[-1].words == words
                and observations[-1].complete
            ):
                observation = observations[-1]
                first, last = observation.requests[0], observation.requests[-1]
                if result.status in ("verified", "unchanged"):
                    checked = datetime.fromisoformat(last.end_utc)
                    zone = ZoneInfo(self.hass.config.time_zone)
                    clock = decode_clock(
                        list(words), timezone=zone, observed_at=checked
                    )
                    display = describe_observation(
                        clock, datetime.fromisoformat(first.start_utc)
                    )
                    if display["device_minus_ha_minutes"] is not None:
                        self.last_clock_comparison = self._clock_comparison(display)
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
        if result.after_raw is not None:
            self._observe_setting(result.capability, result.after_raw)

    def _observe_setting(self, capability: str, raw: int | None) -> None:
        """Publish one observation under the operation lock, including a failed read."""
        observed = self._store_setting(capability, raw)
        if self.commands is not None:
            self.commands.observe_setting(capability, observed)
        self._publish_settings()

    def _store_setting(self, capability: str, raw: int | None) -> bool | float | None:
        """Stage other words for publication together with the command result."""
        setting = SETTINGS[capability]
        observed = setting.decode(raw) if raw is not None else None
        if capability == "legionella_config":
            self.control_state["legionella_config"] = observed
        elif capability == "target_temperature":
            self._target_raw = raw
        stale = setting.data_key in self._stale_settings
        if stale != (raw is None):
            self._settings_changed = True
        if raw is None:
            self._stale_settings.add(setting.data_key)
            return None
        self._stale_settings.discard(setting.data_key)
        # A targeted observation never replaces a full poll, alters its timer or
        # introduces a missing sensor after reconciliation in another profile.
        data = self.data or {}
        if (setting.data_key in data or capability == "target_temperature") and (
            data.get(setting.data_key) != observed
        ):
            self.data = {**data, setting.data_key: observed}
            self._settings_changed = True
        return observed

    async def async_set_setting(
        self, capability: str, desired: bool | float
    ) -> CommandResult:
        """Bind the request to the last observed value, including any readback."""
        if self.commands is None or self.strategy != T300_READ_ESPHOME_COMBINED:
            raise CommandRejected("t300_writes_disabled")
        intent = propose_setting(capability, desired)
        setting = SETTINGS[capability]
        try:
            before = setting.encode((self.reported_values or {}).get(setting.data_key))
        except ValueError:
            raise CommandRejected("t300_configuration_not_observed") from None
        with self._watch_command():
            return await self.commands.apply(intent, expected_before_raw=before)

    async def async_set_legionella(self, desired: bool) -> CommandResult:
        if self.commands is None:
            raise CommandRejected("t300_writes_disabled")
        before = self.control_state["legionella_config"]
        if type(before) is not bool:
            raise CommandRejected("t300_configuration_not_observed")
        with self._watch_command():
            return await self.commands.apply(
                propose_d04(desired), expected_before_raw=int(before)
            )

    async def async_set_target_temperature(self, desired: float) -> CommandResult:
        if self.commands is None or self.commands.policy.temperature_range is None:
            raise CommandRejected("t300_temperature_write_range_unverified")
        if self._target_raw is None:
            raise CommandRejected("t300_configuration_not_observed")
        with self._watch_command():
            return await self.commands.apply(
                propose_target_temperature(
                    desired, write_range=self.commands.policy.temperature_range
                ),
                expected_before_raw=self._target_raw,
            )

    async def async_sync_clock(self) -> dict:
        """A manual request supersedes an automatic check awaiting dispatch."""
        if self.commands is None or self.strategy != T300_READ_ESPHOME_COMBINED:
            raise CommandRejected("t300_writes_disabled")

        def ha_now():
            if self.hass.config.time_zone != "Europe/Berlin":
                raise CommandRejected("t300_clock_calendar_differs")
            return _utcnow()

        ha_now()
        self._manual_clock_revision += 1
        self._previous_clock_reading = None
        self._last_clock_pair = self._pair_minute = None
        self._last_ha_minute_comparison = None
        self._clock_return.stop("manual_sync")
        with self._watch_command():
            result = await self.commands.sync_clock(ha_now)
        return self._sync_report(result)

    @staticmethod
    def _sync_report(result: ClockMinuteResult) -> dict:
        return {
            "status": result.status,
            "before": f"{result.before_words[0]:02d}:{result.before_words[1]:02d}",
            "after": f"{result.after_words[0]:02d}:{result.after_words[1]:02d}",
            "acknowledged": result.acknowledged,
            "write_attempted": result.write_attempted,
            "operation_id": result.operation_id,
        }

    async def async_set_device_datetime(self, desired: datetime) -> None:
        # Native entity preparation is not evidence for a writable calendar.
        raise CommandRejected("t300_clock_write_procedure_unverified")

    def _check_clock_request(self):
        if self.acquisition.recording:
            raise CommandRejected("t300_acquisition_conflict")
        if self.uses_reference_blocks and minute_edge_delay(_utcnow()):
            raise CommandRejected("clock_minute_boundary")

    def _check_reference_reader(self):
        self._ensure_reading_allowed()
        if (
            not self.uses_reference_blocks
            or not self._read_recovery_current()
            or self.hass.config_entries.async_get_entry(self._entry.entry_id)
            is not self._entry
            or self._entry.data is not self._control_data
            or self._entry.options is not self._control_options
            or not self.last_update_success
            or (self.data or {}).get("software") != "0038"
            or self.acquisition.recording
            or not self.unit.connected
        ):
            raise _ReadingNotAllowed("reference_snapshot_unavailable")

    async def _snapshot_read_failure(self, exc):
        # Manual diagnostics neither consume the failed poll budget nor retry.
        if (
            not _countable_reference_error(exc)
            or self.unit.cleanup_failed
            or self.unit.callback_failed
        ):
            self._stop_reference_reading(exc)
            await self._close_read_recovery_link()

    async def _manual_snapshot(self, *, counters: bool, authorize=None):
        """Serialize a single explicit snapshot with the existing reference polls."""
        async with self.operation_lock:
            unit = self.unit
            generation = getattr(unit, "generation", None)
            firmware = getattr(unit, "clock_firmware_epoch", None)

            def check_owner():
                self._check_reference_reader()
                if authorize:
                    authorize()
                if (
                    self.unit is not unit
                    or generation is None
                    or unit.generation != generation
                    or firmware is None
                    or unit.clock_firmware_epoch is not firmware
                    or (
                        counters
                        and (
                            not counter_snapshot_allowed(self._control_options)
                            or not self.reference_read_only
                            or not unit.reference_read_only
                        )
                    )
                ):
                    raise _ReadingNotAllowed("reference_snapshot_unavailable")

            check_owner()
            delay = minute_edge_delay(_utcnow())
            if delay:
                await _guard_sleep(delay)
            start = sent = None

            def at_dispatch():
                nonlocal start, sent
                check_owner()
                sent = _snapshot_time()
                start = _utcnow()
                if minute_edge_delay(start):
                    raise _ReadingNotAllowed("clock_minute_boundary")

            try:
                read = unit.read_counter_words if counters else unit.read_clock_words
                words = await read(at_dispatch)
            except (ModbusError, OSError) as exc:
                await self._snapshot_read_failure(exc)
                raise
            received = _snapshot_time()
            end = _utcnow()
            check_owner()
            if start is None or sent is None or end < start:
                raise ValueError("invalid_snapshot_interval")
            if not counters:
                self._track_clock_firmware(firmware)
            return words, SnapshotInterval(start, end, sent, received, generation)

    def _schedule_clock_check(self):
        """Use completed polls, never a timer, setup or the connection event."""
        options = self._control_options
        if not any(options.get(key) is True for key in T300_CLOCK_CHECKS):
            return
        poll = self._poll_id
        unit = self.unit
        firmware = self._clock_firmware_epoch
        generation = getattr(unit, "generation", None)
        if firmware is None or generation is None or not self._reference_complete_reads:
            self._stable_poll = None
            return
        receipt = self._reference_complete_reads[-1]
        stamp = receipt["request_end_monotonic_ns"] / 1e9
        utc = datetime.fromisoformat(receipt["request_end_utc"])
        previous = self._stable_poll
        self._stable_poll = (poll, generation, firmware, stamp, utc)
        if not previous or previous[:3] != (poll - 1, generation, firmware):
            return
        zone = ZoneInfo(self.hass.config.time_zone)
        local = utc.astimezone(zone)
        gap = self._clock_return.snapshot()
        returned = (
            options.get(CONF_T300_CLOCK_AFTER_GAP) is True
            and gap
            and gap["status"] == "awaiting_clock_pair"
            and gap["second_poll_id"] == poll
        )
        dst = (
            options.get(CONF_T300_CLOCK_DST) is True
            and self._dst_day != local.date()
            and dst_shift_minutes(local) is not None
            and POLL_INTERVAL.total_seconds()
            <= stamp - previous[3]
            < 2 * POLL_INTERVAL.total_seconds()
        )
        if not returned and not dst:
            return
        timeline = HostTimeline(previous[3], previous[4])
        if not timeline.observe(stamp, utc):
            return
        if dst:
            self._dst_day = local.date()
        revision = self._manual_clock_revision
        source = "reconnect" if returned else "dst"

        def authorize(operation_id=None):
            guard = self.reference_guard
            pending = guard.pending if guard is not None else None
            now = _snapshot_time()
            wall = _utcnow()
            if (
                self._poll_id != poll
                or self.unit is not unit
                or unit.generation != generation
                or unit.clock_firmware_epoch is not firmware
                or revision != self._manual_clock_revision
                or self.hass.config.time_zone != zone.key
                or self._entry.pref_disable_polling
                or (guard is not None and not guard.ready)
                or (pending["operation_id"] if pending else None) != operation_id
                or not 0 <= now - stamp < MAX_SPAN
                or not timeline.observe(now, wall)
                or (dst and dst_shift_minutes(wall.astimezone(zone)) is None)
            ):
                raise _ReadingNotAllowed("clock_check_interrupted")

        self._entry.async_create_task(
            self.hass,
            self._automatic_clock_pair(source, zone, revision, authorize),
            "proxon_hesp_t300_clock_check",
            eager_start=False,
        )

    async def _automatic_clock_pair(self, source, zone, revision, authorize):
        """Two independent reads. Never consume a manual pair or settle a command."""
        report = {"source": source, "status": "read_failed"}
        first = None
        try:
            for index in range(2):
                if index:
                    await _guard_sleep(MIN_SEPARATION)
                words, interval = await self._manual_snapshot(
                    counters=False, authorize=authorize
                )
                clock = decode_clock(words, timezone=zone, observed_at=interval.end)
                result = describe_observation(clock, interval.start)
                if interval.reason or result["device_minus_ha_minutes"] is None:
                    report["status"] = (
                        interval.reason or result["display_comparison"]["status"]
                    )
                    return
                current = ClockReading(clock, interval).preceded_by(
                    first or self._previous_clock_reading
                )
                if current.progress_error:
                    report["status"] = current.progress_error
                    return
                if first is None:
                    first = current
            # A manual read during the wait supersedes this attempt. Only
            # deliver the pair to the gap history when both reads completed.
            self._clock_return.observe(first)
            self._clock_return.observe(current)
            pair = current.describe_pair(first)
            report["pair"] = pair
            status = pair["status"]
            if status not in (
                "already_current",
                "device_ahead",
                "device_behind",
                "minute_boundary",
                "offset_transition",
            ):
                report["status"] = "inconsistent_samples"
                return
            report["status"] = pair.get("time_change", {}).get("status", status)
            if status == "already_current":
                report["status"] = "same_minute"
            self.last_clock_comparison = self._clock_comparison(result)
            if (
                zone.key == "Europe/Berlin"
                and self.strategy == T300_READ_ESPHOME_COMBINED
                and self.commands is not None
                and configured_permissions(self._control_options).clock_sync
                and (target := PairMinute.from_pair(first, current, pair)) is not None
                and (
                    source != "reconnect"
                    or self._clock_return.snapshot()["status"] == status
                )
                and current.clock.device_minute.date()
                == target.proposal.target_minute.date()
            ):
                report["correction"] = await self._correct_clock_pair(
                    current, target, authorize
                )
        except ClockDisplayError as exc:
            report["status"] = exc.reason
        except asyncio.CancelledError:
            report["status"] = "cancelled"
            raise
        except ModbusError, OSError, ValueError, UpdateFailed:
            pass
        finally:
            report["checked_at_utc"] = _utcnow().isoformat()
            self._automatic_clock = report
            if self._manual_clock_revision == revision and not self.closing:
                if "pair" not in report:
                    self._clock_return.stop(report["status"])
                self.last_clock_status = (
                    "same_minute"
                    if report.get("correction", {}).get("status")
                    in ("verified", "unchanged")
                    else report["status"]
                )
                self.last_clock_attempt_utc = report["checked_at_utc"]
                self.async_update_listeners()

    async def _correct_clock_pair(self, current, target, authorize):
        """Use only the second sample's HA minute, up to the actual dispatch."""

        def recheck(operation_id=None):
            authorize(operation_id)
            local = _utcnow().astimezone(target.proposal.timezone)
            if local.replace(second=0, microsecond=0) != target.proposal.target_minute:
                raise CommandRejected("clock_minute_boundary")

        try:
            recheck()
            with self._watch_command():
                result = await self.commands.sync_clock(
                    _utcnow, expected_before=current.clock.raw_words, authorize=recheck
                )
        except CommandUnconfirmed as err:
            return {
                "status": "unconfirmed",
                "operation_id": err.result.operation_id,
                "write_attempted": err.result.write_attempted,
                "acknowledged": err.result.acknowledged,
            }
        except CommandRejected, UpdateFailed:
            return {"status": "rejected"}
        except ModbusError, OSError, ValueError:
            return {"status": "failed"}
        # A jump caused by our own correction must not be interpreted as a
        # stalled clock by the next independent manual comparison.
        self._previous_clock_reading = None
        self._last_clock_pair = self._pair_minute = None
        self._last_ha_minute_comparison = None
        return self._sync_report(result)

    @staticmethod
    def _clock_comparison(result):
        return {
            "clock_observed_local": f"{result['device_date']}T{result['device_time']}",
            "clock_difference_at_check": result["device_minus_ha_minutes"],
            "checked_at_utc": result["observed_until_utc"],
            "assumed_timezone": result["assumed_timezone"],
        }

    async def async_read_clock(self, *, preview: ClockProposal | None = None) -> dict:
        """One user-requested calendar snapshot on the existing reference link."""
        self._manual_clock_revision += 1
        result = None
        try:
            result = await self._read_clock_snapshot(preview)
        except asyncio.CancelledError:
            self.last_clock_status = "cancelled"
            raise
        except ClockDisplayError as exc:
            self.last_clock_status = exc.reason
            raise
        except ModbusError, OSError, ValueError, UpdateFailed:
            self.last_clock_status = "read_failed"
            raise
        else:
            return result
        finally:
            self.last_clock_attempt_utc = (
                result["observed_until_utc"] if result else _utcnow().isoformat()
            )
            self._manual_clock_status = self.last_clock_status
            self._manual_clock_utc = self.last_clock_attempt_utc
            if result is None or result["comparison_pair"] is None:
                self._clock_return.stop(self.last_clock_status)
                self._previous_clock_reading = None
                self._last_clock_pair = None
                self._pair_minute = None
                self._last_ha_minute_comparison = None
            if not self.closing:
                self.async_update_listeners()

    async def _read_clock_snapshot(self, preview: ClockProposal | None) -> dict:
        # Keep the preview and observation in the same HA zone for this call.
        zone = (
            preview.timezone
            if preview is not None
            else ZoneInfo(self.hass.config.time_zone)
        )
        words, interval = await self._manual_snapshot(counters=False)
        start, end = interval.start, interval.end
        function, address, count = CLOCK_SNAPSHOT
        source = {
            "software": self._reference_software,
            "function": function,
            "address": address,
            "count": count,
        }
        # Preserve evidence even when a complete reply cannot be interpreted.
        # This is never a cached result for a subsequent action or a preflight.
        reply = {
            **source,
            "words": list(words),
            "observed_from_utc": start.isoformat(),
            "observed_until_utc": end.isoformat(),
            "assumed_timezone": zone.key,
        }
        try:
            clock = decode_clock(words, timezone=zone, observed_at=end)
            result = describe_observation(
                clock,
                start,
                preview_minute=preview.target_minute if preview else None,
            )
        except ClockDisplayError as exc:
            self._last_manual_clock_reply = {**reply, "decode_error": exc.reason}
            raise
        self._last_manual_clock_reply = {**reply, "decode_error": None}
        reason = interval.reason
        if self.hass.config.time_zone != zone.key:
            reason = "ha_timezone_changed"
        if reason:
            result["display_comparison"] = {
                "status": reason,
                "differences": None,
            }
            result["device_minus_ha_minutes"] = None
            result["device_minus_ha_seconds_min"] = None
            result["device_minus_ha_seconds_max_exclusive"] = None
        self.last_clock_status = result["display_comparison"]["status"]
        if result["device_minus_ha_minutes"] is not None:
            # Across a DST jump 01:59 and 03:00 can be one minute apart.
            # Preserve the signed display difference without calling it drift.
            if clock.device_minute.utcoffset() != clock.observed_at_local.utcoffset():
                self.last_clock_status = "offset_transition"
            previous = self._previous_clock_reading
            current = ClockReading(clock, interval).preceded_by(previous)
            # A stale display can match HA when HA catches up. Preserve the
            # actual words and display comparison for diagnosis, but do not
            # replace the last reliable sensor values with an impossible run.
            if current.progress_error:
                self.last_clock_status = current.progress_error
            else:
                self.last_clock_comparison = self._clock_comparison(result)
            self._last_clock_pair = current.describe_pair(previous)
            # Consume the old reference exactly once. The same reading can
            # independently close a new pair with a different reference.
            comparison = {}
            if self._pair_minute and (check := self._pair_minute.follow_up(current)):
                comparison["follow_up"] = check
            self._pair_minute = PairMinute.from_pair(
                previous, current, self._last_clock_pair
            )
            if self._pair_minute:
                comparison["target"] = self._pair_minute.describe(clock)
            self._last_ha_minute_comparison = comparison or None
            if comparison:
                result["ha_minute_comparison"] = copy.deepcopy(comparison)
            self._previous_clock_reading = current
            self._clock_return.observe(current)
            result["comparison_pair"] = copy.deepcopy(self._last_clock_pair)
        else:
            result["comparison_pair"] = None
        return {**source, **result}

    async def async_read_counter_words(self) -> dict:
        """Return raw evidence only. No units, inferred labels or sensor updates."""
        words, interval = await self._manual_snapshot(counters=True)
        start, end = interval.start, interval.end
        function, address, count = COUNTER_SNAPSHOT
        reply = {
            "software": self._reference_software,
            "function": function,
            "address": address,
            "count": count,
            "words": words,
            "observed_from_utc": start.isoformat(),
            "observed_until_utc": end.isoformat(),
        }
        self._last_manual_counter_reply = copy.deepcopy(reply)
        return reply

    def retire_reference_readbacks(self) -> None:
        """Under the operation lock, end waits before this reader stops polling."""
        self._readback_generation += 1
        self._poll_finished.notify_all()

    def _reference_readback_owner(self):
        """Bind manual reconciliation to the existing read-only entry and port."""
        from .t300_connection import command_guard_binding

        guard = self.reference_guard
        unit = self.unit
        generation = self._readback_generation
        if not self.reference_read_only or guard is None:
            raise CommandRejected("t300_durable_write_guard_unavailable")

        def check_current():
            try:
                self._check_reference_reader()
            except UpdateFailed:
                raise CommandRejected("t300_command_owner_unavailable") from None
            if (
                self._readback_generation != generation
                or self.reference_guard is not guard
                or self.commands is not None
                or self.unit is not unit
                or not unit.reference_read_only
                or self._reference_software != "0038"
                or guard.entry_id != self._entry.entry_id
                or guard.binding != command_guard_binding(self._entry)
                or guard.binding
                != command_guard_binding(self._entry, port_config=unit.config)
            ):
                raise CommandRejected("t300_command_owner_unavailable")

        return guard, unit, check_current

    async def async_reconcile_command(self, *, expected_raw, operation_id):
        """Use the next regular poll in reference mode with no extra device I/O."""
        if self.commands is not None:
            with self._watch_command():
                return await self.commands.reconcile(
                    expected_raw=expected_raw, expected_operation_id=operation_id
                )
        guard, unit, check_current = self._reference_readback_owner()
        check_source = readback_source_check(unit, check_current)
        async with self._poll_finished:
            check_current()
            try:
                await guard.reload()
            except Exception:
                raise CommandRejected("t300_write_guard_recovery_failed") from None
            check_current()
            pending = guard.pending
            if pending is None or pending["operation_id"] != operation_id:
                raise CommandRejected("t300_reconciliation_operation_changed")
            previous = pending_register(pending)
            validate_register_expectation(previous, expected_raw)
            check_source()

            # Condition.wait_for releases the operation lock for the poll. Never
            # start a refresh, consume the cached sample or wait through a failure.
            next_poll = self._poll_id + 1

            def poll_ready():
                # Unload also wakes waiters. Never let a refused unload
                # resume an instruction issued to the previous reader.
                check_current()
                return self._poll_id >= next_poll

            try:
                # Allow time for minute-edge spacing and a slow cycle.
                async with asyncio.timeout(POLL_INTERVAL.total_seconds() + 20):
                    await self._poll_finished.wait_for(poll_ready)
            except TimeoutError:
                raise CommandRejected("t300_reconciliation_read_failed") from None
            check_source()
            if (
                self.last_poll.get("poll_id") != next_poll
                or self.last_poll.get("success") is not True
                or guard.pending != pending
            ):
                raise CommandRejected("t300_reconciliation_read_failed")
            after = self._reference_raw.get(f"3:{previous.address}")
            if type(after) is not int:
                raise CommandRejected("t300_reconciliation_read_failed")
            result = await reconcile_register_readback(
                previous, expected_raw, after, guard
            )
            check_current()
            return result

    async def async_reconcile_clock_minute(self, *, expected_words, operation_id):
        """Read and retain a complete calendar without a write or rollback."""
        if self.commands is not None:
            with self._watch_command():
                return await self.commands.reconcile_clock_minute(
                    expected_words=expected_words, expected_operation_id=operation_id
                )
        guard, unit, check_current = self._reference_readback_owner()

        async def observe(deadline, trace):
            # The normal seven blocks never recheck I81. Only an explicit
            # reconciliation after a reopen needs a new firmware observation.
            self._check_clock_request()
            check_source = readback_source_check(unit, check_current, clock=True)
            try:
                if not unit.reference_firmware_verified:
                    with self._watch_command():
                        firmware = await before_deadline(
                            unit.read_input_registers(81, 1), deadline
                        )
                    check_current()
                    if firmware != [38]:
                        raise CommandRejected("unsupported_t300_firmware")
                check_source()
                self._reader_clock_check = trace
                return await read_block_calendar(
                    unit,
                    deadline,
                    check_source,
                    before_dispatch=self._check_clock_request,
                    trace=trace,
                )
            except (ModbusError, OSError) as exc:
                await self._snapshot_read_failure(exc)
                raise

        return await reconcile_clock_readback(
            expected_words=expected_words,
            expected_operation_id=operation_id,
            operation_lock=self.operation_lock,
            write_guard=guard,
            check_current=check_current,
            observe=observe,
            on_confirmed=self._control_result,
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
            word = await self._read_word(3, 25, stage="d04_control")
        except ModbusError, OSError, ValueError, UpdateFailed:
            return
        if word in (0, 1):
            self.control_state["legionella_config"] = bool(word)

    async def _read_word(self, function: int, address: int, *, stage="core") -> int:
        return (await self._read_words(function, address, 1, stage=stage))[0]

    async def _read_words(
        self, function: int, address: int, count: int, *, stage="core"
    ) -> list[int]:
        self._ensure_reading_allowed()
        delay = minute_edge_delay(_utcnow())
        if delay > 0:
            self._minute_edge_waits += 1
            self._minute_edge_wait_seconds += delay
            await _guard_sleep(delay)
            self._ensure_reading_allowed()
        recording_at_start = self.acquisition.recording
        started_utc = datetime.now(UTC)
        started_mono = time.monotonic_ns()
        context = begin_read(
            function,
            address,
            count,
            stage,
            poll_id=self._poll_id,
            started_utc=started_utc,
            started_monotonic_ns=started_mono,
        )
        words = None
        error = None
        response_received = False
        try:
            read = (
                self.unit.read_input_registers
                if function == 4
                else self.unit.read_holding_registers
            )
            response = await read(address, count)
            response_received = True
            if count == 1:
                words = [_single_word(response)]
            elif (
                not isinstance(response, list)
                or len(response) != count
                or any(
                    type(word) is not int or not 0 <= word <= 0xFFFF
                    for word in response
                )
            ):
                raise UpdateFailed("invalid_register_response")
            else:
                words = list(response)
            self._read_observations.record(context, UNKNOWN_IO)
            return words
        except asyncio.CancelledError as err:
            error = "cancelled"
            self._read_failure(context, err)
            raise
        except (ModbusError, OSError, ValueError, UpdateFailed) as err:
            error = (
                (
                    "invalid_single_register_response"
                    if count == 1
                    else "invalid_register_response"
                )
                if isinstance(err, UpdateFailed)
                else type(err).__name__
            )
            self._read_failure(
                context,
                err,
                validation=response_received and isinstance(err, UpdateFailed),
            )
            raise
        finally:
            if self.uses_reference_blocks:
                ended_mono = time.monotonic_ns()
                self._reference_current_reads.append(
                    {
                        **context,
                        "request_end_utc": datetime.now(UTC).isoformat(),
                        "request_end_monotonic_ns": ended_mono,
                        "words": list(words) if words is not None else None,
                        "error": error,
                    }
                )
                self._reference_current_reads = self._reference_current_reads[-8:]
                duration = ended_mono - started_mono
                if (
                    words is not None
                    and duration > REFERENCE_SLOW_RESPONSE_SECONDS * 1_000_000_000
                ):
                    self._record_slow_reference_response(
                        function, address, count, started_utc, duration
                    )
            if recording_at_start:
                self.acquisition.recorder.record(
                    function=function,
                    address=address,
                    count=count,
                    words=words,
                    poll_id=self._poll_id,
                    request_start_utc=started_utc,
                    request_end_utc=datetime.now(UTC),
                    request_start_monotonic_ns=started_mono,
                    request_end_monotonic_ns=time.monotonic_ns(),
                    error=error,
                )

    def _record_slow_reference_response(
        self, function, address, count, started_utc, duration_ns
    ):
        """Log a slow but valid answer; only a missing answer counts as failure."""
        slow = self._reference_slow
        duration_ms = round(duration_ns / 1_000_000, 1)
        slow["count"] += 1
        if slow["max_duration_ms"] is None or duration_ms > slow["max_duration_ms"]:
            slow["max_duration_ms"] = duration_ms
        slow["recent"] = [
            *slow["recent"],
            {
                "function": function,
                "address": address,
                "count": count,
                "request_start_utc": started_utc.isoformat(),
                "duration_ms": duration_ms,
            },
        ][-8:]

    def _read_failure(self, context, error, *, validation=False):
        try:
            state = getattr(error, "t300_read_io_state", UNKNOWN_IO)
        except Exception:
            state = UNKNOWN_IO
        if state not in (BACKEND_INVOKED, LOCAL_REFUSAL):
            state = UNKNOWN_IO
        if validation:
            context = dict(context, stage="response_validation:" + context["stage"])
        observation = self._read_observations.record(
            context,
            state,
            error=error,
            code="invalid_single_register_response" if validation else None,
        )
        self._log_first_read_failure(observation)
        if (
            self._read_recovery_supported
            and state != LOCAL_REFUSAL
            and not validation
            and not isinstance(error, asyncio.CancelledError)
        ):
            self._read_recovery.failed(error_code(error))

    def _ensure_reading_allowed(self):
        if self.reference_stopped:
            raise UpdateFailed("T300 reference reading stopped")
        if (
            self.closing
            or self.hass.is_stopping
            or (
                self._entry is not None
                and (
                    self._entry.disabled_by is not None
                    or (
                        self._entry.state is not ConfigEntryState.SETUP_IN_PROGRESS
                        and (
                            getattr(self._entry, "runtime_data", self) is not self
                            or (
                                (
                                    self._read_recovery_supported
                                    or self.uses_reference_blocks
                                )
                                and getattr(self._entry, "runtime_data", None) is self
                                and self._entry.state is not ConfigEntryState.LOADED
                            )
                        )
                    )
                    or self._read_entry_configuration
                    != (dict(self._entry.data), dict(self._entry.options))
                )
            )
            or (self._read_recovery.in_progress and not self._read_recovery_current())
        ):
            raise _ReadingNotAllowed("entry_unloading")

    def _read_recovery_current(self):
        entry = self._entry
        return (
            not self.closing
            and not self.hass.is_stopping
            and entry is not None
            and entry.disabled_by is None
            and entry.state is ConfigEntryState.LOADED
            and getattr(entry, "runtime_data", None) is self
            and self._read_entry_configuration
            == (dict(entry.data), dict(entry.options))
            and self._control_options_current()
        )

    def _revoke_read_recovery_intents(self):
        if self.commands is not None:
            self.commands.revoke_intents()

    async def _close_read_recovery_link(self):
        from .t300_connection import _close_link

        await _close_link(self.unit, getattr(self, "control_owner", None))

    async def _prepare_read_link(self):
        if not self._read_recovery_supported or not self._read_recovery_current():
            return
        recovery = self._read_recovery
        if getattr(self.unit, "connected", None) is False and not recovery.pending:
            recovery.failed("connection_lost")
            self._log_first_read_failure({"io_state": LOCAL_REFUSAL})
        if not recovery.pending:
            return
        for attribute in ("cleanup_failed", "callback_failed"):
            if getattr(self.unit, attribute, False):
                recovery.block("transport_" + attribute)
        if recovery.blocked_reason:
            raise UpdateFailed("T300 read recovery requires investigation")
        if not recovery.due:
            raise UpdateFailed("T300 read recovery waiting")
        self._revoke_read_recovery_intents()
        recovery.begin()
        try:
            owner = getattr(self, "control_owner", None)
            if owner is not None:
                await owner.async_reconnect_for_read(self._read_recovery_current)
            elif callable(getattr(self.unit, "reconnect_for_read", None)):
                await self.unit.reconnect_for_read(self._read_recovery_current)
            else:
                # The public native ModbusUnit API reconnects on the next read.
                # Recycle this existing unit, never acquire a second one.
                try:
                    await self._close_read_recovery_link()
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    # A failed close can leave a lost/untracked live socket.
                    # It must never be treated as a retryable open failure.
                    recovery.block("transport_cleanup_failed")
                    raise UpdateFailed("T300 read recovery cleanup failed") from error
            if not self._read_recovery_current():
                raise ValueError("t300_read_recovery_owner_changed")
            recovery.connected()
        except asyncio.CancelledError:
            recovery.block("cancelled")
            await self._close_read_recovery_link()
            raise
        except (ModbusError, OSError) as error:
            code = getattr(error, "error_code", None)
            if code in {
                "read_reconnect_not_allowed",
                "unsupported_runtime_version",
                "unsupported_factory_api",
                "unsupported_client_api",
                "endpoint_already_owned",
            }:
                recovery.block("transport_not_recoverable")
            recovery.failed(error_code(error))
            raise UpdateFailed("T300 read reconnect failed") from error
        except ValueError as error:
            recovery.block("owner_validation_failed")
            await self._close_read_recovery_link()
            raise UpdateFailed("T300 read recovery owner changed") from error

    def _log_first_read_failure(self, observation):
        """Retain one sanitized cause in the existing Core log across reloads."""
        if self._read_failure_logged:
            return
        if observation["io_state"] == LOCAL_REFUSAL:
            # An idle TCP loss may precede the next coordinator poll. Log its
            # retained original event, never the subsequent local refusal.
            transport = getattr(self.unit, "read_diagnostics", None)
            observation = (transport or {}).get("last_failure")
            if observation is None:
                return
            previous = self._last_successful_poll or {}
            if observation.get("request_end_monotonic_ns", 0) <= previous.get(
                "finished_monotonic_ns", 0
            ):
                return  # Never relabel a historical outage as a new one.
            observation = dict(observation, observed_by_poll_id=self._poll_id)
        self._read_failure_logged = True
        _LOGGER.error(
            "T300 first read failure: %s",
            json.dumps(observation, sort_keys=True, separators=(",", ":")),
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
                        word = await self._read_word(
                            function, address, stage="candidate:" + key
                        )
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
                                timezone=ZoneInfo(self.hass.config.time_zone),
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

    def _reference_failure_context(self):
        """Only attribute a block to a failure observed in this cycle."""
        for read in (
            self._read_observations.last_failure,
            self._read_observations.last_local_refusal,
        ):
            if read is not None and read["poll_id"] == self._poll_id:
                return {
                    key: read[key]
                    for key in (
                        "stage",
                        "function",
                        "address",
                        "count",
                        "request_start_utc",
                        "duration_ns",
                        "io_state",
                    )
                }
        return {"stage": "reference_link"}

    @property
    def reference_retry_pending(self) -> bool:
        return (
            self.reference_recovery_enabled
            and self._read_recovery.pending
            and not self.reference_stopped
        )

    def _reference_retry_allowed(self) -> bool:
        guard = self.reference_guard
        combined = self.strategy == T300_READ_ESPHOME_COMBINED
        # Recording and an unresolved command inhibit writes. The combined
        # profile can still resume its regular reads without settling a command.
        return (
            self.reference_recovery_enabled
            and not self._entry.pref_disable_polling
            and (combined or not self.acquisition.recording)
            and (guard is None or (guard.ready and (combined or guard.pending is None)))
            and (
                self._entry.state is ConfigEntryState.SETUP_IN_PROGRESS
                or self._read_recovery_current()
            )
        )

    def _reference_cycle_failed(self, error):
        """Back off only on opted-in silent reads with a clean connection owner."""
        # A failed invalidation may preserve the original timeout while its
        # socket or lifecycle callback is no longer trustworthy. Persist the
        # stop before cleanup, even if the resulting error is a local refusal.
        cleanup_failed = bool(getattr(self.unit, "cleanup_failed", False))
        callback_failed = bool(getattr(self.unit, "callback_failed", False))
        if cleanup_failed or callback_failed:
            self._reference_cleanup_failed |= cleanup_failed
            self._stop_reference_reading(error)
            return
        if isinstance(error, _ReadingNotAllowed):
            return
        if not _countable_reference_error(error):
            self._stop_reference_reading(error)
            return
        self._reference_consecutive_failed_cycles += 1
        self._reference_failed_cycles_total += 1
        self._reference_cycle_failures = [
            *self._reference_cycle_failures,
            {
                "poll_id": self._poll_id,
                "observed_utc": datetime.now(UTC).isoformat(),
                "observed_monotonic_ns": time.monotonic_ns(),
                "code": error_code(error),
                "consecutive": self._reference_consecutive_failed_cycles,
                **self._reference_failure_context(),
            },
        ][-8:]
        if self._reference_open_gap is None:
            previous = self._last_successful_poll
            self._reference_open_gap = {
                "before": self._reference_counter_sample(previous["poll_id"])
                if previous
                else None,
                "first_failure": self._reference_cycle_failures[-1],
            }
            if before := self._reference_open_gap["before"]:
                self._reference_gap_timeline = GapTimeline(before)
        if self._reference_gap_timeline is not None:
            self._reference_gap_timeline.failed(
                self._reference_cycle_failures[-1], self._reference_current_reads
            )
        self._reference_open_gap["failed_cycles"] = (
            self._reference_consecutive_failed_cycles
        )
        # Classify only the directly reported failure, never an exception
        # retained as context by a different, non-transient error.
        code = getattr(error, "error_code", None)
        if self._reference_retry_allowed() and code in {
            "timeout",
            "connection_error",
            "connection_not_open",
        }:
            self._read_recovery.failed(code)
            return
        if (
            self.reference_retry_pending
            or self._reference_consecutive_failed_cycles
            >= REFERENCE_STOP_AFTER_FAILED_CYCLES
        ):
            self._stop_reference_reading(error)

    async def _prepare_reference_link(self):
        """Reopen only a link the strict port itself closed after an I/O error."""
        if (
            not self.uses_reference_blocks
            or getattr(self.unit, "connected", True) is not False
        ):
            return
        if self.strategy in T300_BLOCK_CONTROLS:
            self._revoke_read_recovery_intents()
            self._reference_reopens += 1
            await self.control_owner.async_reconnect_for_read(
                self._read_recovery_current
            )
            self._ensure_reading_allowed()
            return
        reopen = getattr(self.unit, "reopen_after_failed_cycle", None)
        if not callable(reopen):
            raise UpdateFailed("T300 reference link closed")
        self._reference_reopens += 1
        await reopen(self._read_recovery_current)
        self._ensure_reading_allowed()

    def _stop_reference_reading(self, error):
        """Latch before closing: queued/manual refreshes must never add I/O."""
        if self._reference_failure is None:
            if self.reference_retry_pending:
                self._read_recovery.block(error_code(error))
            self._reference_failure = {
                "observed_utc": datetime.now(UTC).isoformat(),
                "observed_monotonic_ns": time.monotonic_ns(),
                "code": error_code(error),
                "consecutive_failed_cycles": (
                    self._reference_consecutive_failed_cycles
                ),
                "transport_cleanup_failed": bool(
                    getattr(self.unit, "cleanup_failed", False)
                ),
                "transport_callback_failed": bool(
                    getattr(self.unit, "callback_failed", False)
                ),
            }
            self.update_interval = None
            entry = self._entry
            if (
                entry is not None
                and self.hass.config_entries.async_get_entry(entry.entry_id) is entry
                and entry.options.get(CONF_T300_REFERENCE_STOPPED) is not True
            ):
                self.hass.config_entries.async_update_entry(
                    entry,
                    options={**entry.options, CONF_T300_REFERENCE_STOPPED: True},
                )

    async def _poll_reference(self) -> dict:
        checked_firmware = self._reference_software is None
        if checked_firmware:
            word = await self._read_word(4, 81, stage="reference_firmware")
            self._reference_firmware_observation = copy.deepcopy(
                self._reference_current_reads[-1]
            )
            self._reference_software = _value(word, "software")
        raw = {}
        for index, (function, address, count) in enumerate(REFERENCE_RANGES):
            if index or checked_firmware:
                await asyncio.sleep(INTER_READ_DELAY)
            words = await self._read_words(
                function, address, count, stage="reference_range"
            )
            raw.update(
                ((function, address + offset), word)
                for offset, word in enumerate(words)
            )
        self._ensure_reading_allowed()
        values = {"software": self._reference_software}
        for function, address, key, interpretation in _REFERENCE_FIELDS:
            if (function, address) in raw:
                values[key] = _value(raw[function, address], interpretation)
        self._target_raw = (
            raw[3, 0] if values.get("target_temperature") is not None else None
        )
        self.control_state["legionella_config"] = values["legionella_configured"]
        self._reference_raw = {
            f"{function}:{address}": word for (function, address), word in raw.items()
        }
        self._reference_complete_reads = copy.deepcopy(self._reference_current_reads)
        return values

    async def _poll(self) -> dict:
        if self.uses_reference_blocks:
            return await self._poll_reference()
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
        try:
            values = await self._refresh_tank()
            if self.commands is not None:
                # Publish changes before the next task can acquire the lock.
                # Legacy D04 is read separately from the normal sensor data.
                for key in self.control_capabilities:
                    value = (
                        self.control_state[key]
                        if key == "legionella_config"
                        else values.get(SETTINGS[key].data_key)
                    )
                    self.commands.observe_setting(key, value)
            # Only fresh, valid words restore the affected readings. The
            # legacy single-register profile reports D04 separately.
            if self._stale_settings:
                self._stale_settings.difference_update(
                    key for key, value in values.items() if value is not None
                )
                if self.control_state["legionella_config"] is not None:
                    self._stale_settings.discard("legionella_configured")
            # last_poll changes before the acquisition flush has completed.
            # Publish the matching receipt only with the resulting HA cache.
            self.published_poll = self.last_poll
            if self.uses_reference_blocks and self._entry is not None:
                self._schedule_clock_check()
            return values
        except _ReadingNotAllowed as err:
            # A reload can retire the owner while a refresh waits for the
            # operation lock or the minute boundary. Let HA mark that refresh
            # as cancelled, not as a device error or a successful stale read.
            # Do this outside the transport cancellation/cleanup path below.
            if self.closing and not self.reference_stopped:
                raise asyncio.CancelledError("entry_unloading") from err
            raise

    def _shutdown_cancelled_poll(self, error: asyncio.CancelledError) -> bool:
        """Only HA stopping a task, never an SDK or masked transport failure."""
        task = asyncio.current_task()
        return (
            self.hass.is_stopping
            and task is not None
            and task.cancelling() > 0
            # A cancellation during transport invalidation may mask a real
            # failure. Even 'raise CancelledError from None' keeps its context.
            and error.__context__ is None
            and error.__cause__ is None
            and not self.reference_stopped
            and not getattr(self.unit, "cleanup_failed", False)
            and not getattr(self.unit, "callback_failed", False)
        )

    async def _finish_reference_close(
        self, shutdown_cancel: asyncio.CancelledError | None
    ) -> Exception | None:
        """Report cleanup faults without swallowing a shutdown cancellation."""
        try:
            await self._close_read_recovery_link()
        except asyncio.CancelledError as error:
            self._stop_reference_reading(error)
            raise
        except Exception as error:
            self._reference_cleanup_failed = True
            if shutdown_cancel is None:
                return error
            self._stop_reference_reading(error)
        else:
            # The port records callback failures even when close returns.
            if shutdown_cancel is not None and (
                getattr(self.unit, "cleanup_failed", False)
                or getattr(self.unit, "callback_failed", False)
            ):
                self._stop_reference_reading(shutdown_cancel)
        return None

    async def _refresh_tank(self) -> dict:
        """Serialize a poll with manual snapshots, commands and unload."""
        async with self.operation_lock:
            self._ensure_reading_allowed()
            if self.reference_retry_pending:
                if not self._reference_retry_allowed():
                    raise _ReadingNotAllowed("T300 read recovery unavailable")
                if not self._read_recovery.due:
                    # A manual refresh cannot bypass or extend the quiet time.
                    raise UpdateFailed(
                        "T300 waiting to retry reading",
                        retry_after=self._read_recovery.remaining_seconds,
                    )
                self._read_recovery.begin()
            self._poll_id += 1
            started = datetime.now(UTC)
            mono = time.monotonic_ns()
            successful = False
            shutdown_cancel = None
            if self.uses_reference_blocks:
                # Reopening can fail before the first block of the new cycle.
                self._reference_current_reads = []
            try:
                await self._prepare_read_link()
                await self._prepare_reference_link()
                values = await self._poll()
                self._ensure_reading_allowed()
                successful = True
                if self.uses_reference_blocks:
                    if self.reference_retry_pending:
                        self._read_recovery.connected()
                    self._finish_reference_gap()
                    self._record_reference_relays()
                    self._reference_consecutive_failed_cycles = 0
                    self._read_failure_logged = False
                return values
            except asyncio.CancelledError as error:
                if self.uses_reference_blocks:
                    if self._shutdown_cancelled_poll(error):
                        # Revoke this owner immediately, but do not prevent
                        # the next HA process from starting after a clean close.
                        shutdown_cancel = error
                        self.closing = True
                        self.update_interval = None
                        if self.commands is not None:
                            self.commands.close()
                    else:
                        self._stop_reference_reading(error)
                elif self._read_recovery_supported:
                    self._read_recovery.block("cancelled")
                    if self._read_recovery.in_progress:
                        await self._close_read_recovery_link()
                raise
            except Exception as error:
                if self.uses_reference_blocks:
                    self._reference_cycle_failed(error)
                    if isinstance(error, (ModbusError, OSError)):
                        raise UpdateFailed(
                            "T300 reference read failed",
                            retry_after=self._read_recovery.backoff_seconds
                            if self.reference_retry_pending
                            else None,
                        ) from error
                raise
            finally:
                reference_cleanup_error = None
                if self.uses_reference_blocks and not successful:
                    self._clock_return.stop("poll_failed")
                    self._previous_clock_reading = None
                    self._pair_minute = None
                if self.uses_reference_blocks and (
                    self._reference_failure is not None or shutdown_cancel is not None
                ):
                    reference_cleanup_error = await self._finish_reference_close(
                        shutdown_cancel
                    )
                if self._read_recovery.in_progress:
                    self._revoke_read_recovery_intents()
                connected = getattr(self.unit, "connected", True) is True
                if (
                    self._read_recovery_supported
                    and not connected
                    and not self._read_recovery.pending
                ):
                    self._read_recovery.failed("connection_lost")
                if self._read_recovery.finish(successful and connected):
                    # Preserve original snapshots, but log the next outage too.
                    self._read_failure_logged = False
                finished_utc = datetime.now(UTC)
                finished_mono = time.monotonic_ns()
                self.last_poll = {
                    "poll_id": self._poll_id,
                    "started_at_utc": started.isoformat(),
                    "finished_at_utc": finished_utc.isoformat(),
                    "duration_ns": finished_mono - mono,
                    "success": successful,
                }
                if successful:
                    self._last_successful_poll = {
                        **self.last_poll,
                        "started_monotonic_ns": mono,
                        "finished_monotonic_ns": finished_mono,
                        "semantics": (
                            "reference_complete; no_optional_reads"
                            if self.uses_reference_blocks
                            else "core_complete; optional_read_failures_separate"
                        ),
                    }
                if self.uses_reference_blocks and self.acquisition.recording:
                    if self._reference_failure is not None:
                        await self.acquisition.stop("reference_error")
                    elif shutdown_cancel is not None:
                        await self.acquisition.stop("entry_unload")
                await self.acquisition.flush()
                if self.reference_read_only:
                    self._poll_finished.notify_all()
                if reference_cleanup_error is not None:
                    raise UpdateFailed(
                        "T300 reference cleanup failed"
                    ) from reference_cleanup_error
