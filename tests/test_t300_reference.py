"""Reference plan publication, failed-cycle stop and extra-I/O gates."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import CoreState
from homeassistant.exceptions import ServiceValidationError
from modbus_connection import ModbusError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.const import (
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_RECOVERY,
    DOMAIN,
    T300_READ_ESPHOME_REFERENCE,
)
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_services import async_register_t300_services
from custom_components.proxon_hesp.t300_strict_port import (
    StrictPortError,
    StrictPortTimeoutError,
)
from tests.test_t300 import WORDS
from tests.test_t300_read_recovery import Clock

# Independently checked request order from the original ESPHome range-builder run.
EXPECTED = [
    (3, 0, 4),
    (3, 9, 2),
    (3, 25, 1),
    (4, 11, 6),
    (4, 23, 6),
    (4, 38, 1),
    (4, 59, 2),
]


class ReferenceUnit:
    def __init__(self):
        self.words = {
            **WORDS,
            (3, 3): 430,
            (3, 9): 10,
            (3, 10): 0,
            (3, 25): 0,
            (4, 23): 777,
            (4, 59): 3600,
            (4, 60): 500,
        }
        self.calls = []
        self.connected = True
        self.fail_at = None
        self.reply = None
        self.disconnect_count = 0
        self.close_entered = asyncio.Event()
        self.close_release = None
        self.cleanup_fails = False
        self.drop_on_failure = False
        self.reopen_calls = 0
        self.reopen_error = None
        self.delay_at = None

    async def read(self, function, address, count):
        assert self.connected, "backend called after stop"
        self.calls.append((function, address, count))
        if self.delay_at == (function, address):
            await asyncio.sleep(0.3)
        if self.fail_at == (function, address):
            if isinstance(self.reply, BaseException):
                if self.drop_on_failure:
                    # The strict port invalidates its own link on every error.
                    self.connected = False
                raise self.reply
            return self.reply
        return [self.words[function, address + i] for i in range(count)]

    async def read_input_registers(self, address, count):
        return await self.read(4, address, count)

    async def read_holding_registers(self, address, count):
        return await self.read(3, address, count)

    async def disconnect(self):
        self.disconnect_count += 1
        self.close_entered.set()
        if self.close_release is not None:
            await self.close_release.wait()
        self.connected = False
        if self.cleanup_fails:
            raise OSError("synthetic cleanup failure")

    async def reconnect_for_read(self, *args):
        raise AssertionError("reference must never reconnect")

    async def reopen_after_failed_cycle(self, is_current=None):
        assert is_current is not None and is_current()
        self.reopen_calls += 1
        if self.reopen_error is not None:
            raise self.reopen_error
        self.connected = True


async def fail_cycles(owner, unit, count):
    unit.fail_at, unit.reply = (3, 0), ModbusError("synthetic failure")
    for _ in range(count):
        await owner.async_refresh()


@pytest.fixture
async def reference(hass, monkeypatch, tmp_path):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="reference-device",
        data={"profile": "t300_v38_modbus", "host": "unit.test", "port": 4196},
        options={
            CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
            CONF_T300_LEGIONELLA_CONTROL: True,
            CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        },
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    unit = ReferenceUnit()
    owner = t300.T300Coordinator(hass, entry, unit)
    entry.runtime_data = owner
    try:
        yield entry, owner, unit
    finally:
        owner.closing = True
        owner.update_interval = None
        if owner.acquisition.recording:
            await owner.acquisition.stop("test_cleanup")
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def test_shutdown_keeps_recorded_blocks_without_publishing_partial_poll(
    hass, reference, monkeypatch
):
    entry, owner, unit = reference
    await owner.async_refresh()
    receipt = owner.published_poll
    before = dict(entry.options)
    await owner.acquisition.start(3600, [])
    received = asyncio.Event()
    read = unit.read_holding_registers

    async def signal_first_block(address, count):
        words = await read(address, count)
        received.set()
        return words

    monkeypatch.setattr(unit, "read_holding_registers", signal_first_block)
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 30)
    previous = hass.state
    task = asyncio.create_task(owner.async_refresh())
    try:
        await asyncio.wait_for(received.wait(), 2)
        hass.set_state(CoreState.stopping)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert entry.options == before
        assert owner.published_poll is receipt
        assert not unit.connected and unit.disconnect_count == 1
        assert not owner.acquisition.recording
        assert owner.acquisition.summary()["stop_reason"] == "entry_unload"
        (record,) = owner.acquisition.recorder.export()["records"]
        assert record["words"] == [unit.words[3, i] for i in range(4)]
    finally:
        hass.set_state(previous)
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_exact_pinned_ranges_firmware_once_and_existing_decode(reference):
    _, owner, unit = reference
    owner._read_candidates = AsyncMock(side_effect=AssertionError("extra read"))
    owner._read_controls = AsyncMock(side_effect=AssertionError("extra read"))
    await owner.async_refresh()
    assert owner.last_update_success
    assert unit.calls == [(4, 81, 1), *EXPECTED]
    assert owner.data["tank_bottom"] == 44.0
    assert owner.data["tank_middle"] == 46.0
    assert owner.data["target_temperature"] == 49.5
    assert owner.data["heat_rod_target"] == 43.0
    assert owner.data["legionella_configured"] is False
    assert owner.data["fan_percent"] == 37
    assert owner.data["auxiliary_pump_relay"] is False
    assert "modbus_write_enabled" not in owner.data
    assert "heater_temperature" not in owner.data
    assert owner.data["display_standby"] == 10
    assert owner.data["pv_priority_configured"] is False
    assert len(owner.data) == 20  # 19 interpreted words plus firmware
    await owner.async_refresh()
    assert unit.calls == [(4, 81, 1), *EXPECTED, *EXPECTED]
    diag = owner.read_diagnostics["reference"]
    assert len(diag["last_complete_raw_words"]) == 22
    assert diag["last_complete_raw_words"]["4:23"] == 777
    assert diag["last_complete_raw_words"]["3:3"] == 430
    assert diag["initial_firmware_check"]["words"] == [38]
    assert diag["automatic_reconnect"] is False
    assert diag["reopen_after_failed_cycle"] is True
    assert diag["stop_rule"]["timeout_seconds"] == 2.0
    assert diag["stop_rule"]["stop_after_consecutive_failed_cycles"] == 3
    assert diag["stop_rule"]["consecutive_failed_cycles"] == 0
    assert diag["slow_responses"]["count"] == 0
    assert [r["count"] for r in diag["last_complete_poll_reads"]] == [
        4,
        2,
        1,
        6,
        6,
        1,
        2,
    ]
    assert all(
        r["request_end_monotonic_ns"] >= r["request_start_monotonic_ns"]
        for r in diag["last_complete_poll_reads"]
    )
    diag["last_complete_raw_words"]["4:23"] = 0
    assert owner.read_diagnostics["reference"]["last_complete_raw_words"]["4:23"] == 777
    assert not owner._read_recovery_supported
    assert owner.commands is None and not owner.control_capabilities
    assert owner._control_write_ready() is False


@pytest.mark.parametrize(
    "reply",
    [
        None,
        [],
        [1, 2, 3],
        [1, 2, 3, 4, 5],
        (1, 2, 3, 4),
        [1, 2, True, 4],
        [1, 2, -1, 4],
        [1, 2, 65536, 4],
        StrictPortError("reference_read_not_allowed"),
    ],
)
async def test_invalid_reply_or_local_refusal_stops_without_another_attempt(
    reference, reply
):
    _, owner, unit = reference
    unit.fail_at = (3, 0)
    unit.reply = reply
    await owner.async_refresh()
    assert not owner.last_update_success
    assert unit.calls == [(4, 81, 1), (3, 0, 4)]
    assert unit.disconnect_count == 1 and not unit.connected
    assert owner.update_interval is None
    assert owner.read_diagnostics["reference"]["stopped"]
    first = deepcopy(owner.read_diagnostics["reference"]["first_failure"])
    for _ in range(3):
        await owner.async_refresh()
    assert unit.calls == [(4, 81, 1), (3, 0, 4)]
    assert unit.disconnect_count == 1
    assert owner.read_diagnostics["reference"]["first_failure"] == first
    assert owner.data is None


async def test_relay_samples_share_one_reply_and_require_a_complete_poll(reference):
    _, owner, unit = reference

    def samples():
        return owner.read_diagnostics["reference"]["relay_observations"]

    assert samples() == []
    for words in (
        [2, 0, 0, 0, 0, 0],
        [4, 1, 0, 0, 1, 1],
        [4, 0, 0, 0, 0, 0],
        [2, 0, 0, 0, 0, 0],
        [0xFFFF, 0, 0, 0, 0, 0],
        [2, 0, 0, 0, 0, 2],
    ):
        for address, word in enumerate(words, 23):
            unit.words[4, address] = word
        await owner.async_refresh()
        assert owner.last_update_success
        if owner.last_poll["poll_id"] == 2:
            block = owner.read_diagnostics["reference"]["last_complete_poll_reads"][-3]

    idle, rare = samples()
    assert idle["samples"] == 3
    assert idle["first"]["poll_id"] == 1
    assert idle["first_different_i23"]["poll_id"] == 3
    assert idle["first_different_i23"]["words"][0] == 4
    assert idle["last"]["poll_id"] == 4
    assert rare["samples"] == 1
    assert rare["first_different_i23"] is None
    assert (
        rare["first"]
        == rare["last"]
        == {
            "poll_id": 2,
            "request_end_utc": block["request_end_utc"],
            "words": [4, 1, 0, 0, 1, 1],
        }
    )
    idle["first"]["words"][0] = 9
    before = samples()
    assert before[0]["first"]["words"][0] == 2
    unit.words[4, 28] = 0
    unit.fail_at = (4, 59)
    unit.reply = ModbusError("incomplete poll")
    await owner.async_refresh()
    assert not owner.last_update_success
    assert samples() == before
    assert unit.calls == [(4, 81, 1), *(EXPECTED * 7)]


async def test_failed_poll_retains_last_complete_data_and_raw_observation(reference):
    _, owner, unit = reference
    await owner.async_refresh()
    old_data = dict(owner.data)
    old_raw = owner.read_diagnostics["reference"]["last_complete_raw_words"]
    unit.words[3, 0] = 550
    unit.fail_at = (4, 11)
    unit.reply = ModbusError("synthetic failure")
    await owner.async_refresh()
    assert not owner.last_update_success
    assert owner.data == old_data
    assert owner.read_diagnostics["reference"]["last_complete_raw_words"] == old_raw
    assert unit.calls[-4:] == EXPECTED[:4]


async def test_stop_latches_before_awaited_close_and_queued_refresh(reference):
    _, owner, unit = reference
    await owner.async_refresh()
    await fail_cycles(owner, unit, 2)
    assert unit.disconnect_count == 0
    unit.close_release = asyncio.Event()
    first = asyncio.create_task(owner.async_refresh())
    await unit.close_entered.wait()
    calls = list(unit.calls)
    assert owner.read_diagnostics["reference"]["stopped"]
    queued = asyncio.create_task(owner.async_refresh())
    await asyncio.sleep(0)
    assert unit.calls == calls
    unit.close_release.set()
    await asyncio.gather(first, queued)
    assert unit.calls == calls and unit.disconnect_count == 1


async def test_cleanup_error_preserves_first_failure_and_failed_journal(reference):
    _, owner, unit = reference
    await owner.async_refresh()
    await owner.acquisition.start(3600, [])
    unit.cleanup_fails = True
    await fail_cycles(owner, unit, 3)
    assert not owner.last_update_success
    diag = owner.read_diagnostics["reference"]
    assert diag["stopped"] and diag["cleanup_failed"]
    assert len(owner.acquisition.recorder.export()["records"]) == 3
    assert not owner.acquisition.recording
    assert owner.last_poll["success"] is False
    calls = list(unit.calls)
    await owner.async_refresh()
    assert unit.calls == calls


async def test_recording_uses_block_receipts_without_candidate_queries(reference):
    _, owner, unit = reference
    await owner.async_refresh()
    await owner.acquisition.start(3600, [])
    start = len(unit.calls)
    await owner.async_refresh()
    rows = owner.acquisition.recorder.export()["records"]
    assert unit.calls[start:] == EXPECTED
    assert [(r["function"], r["address"], r["count"]) for r in rows] == EXPECTED
    assert sum(len(r["words"]) for r in rows) == 22
    await owner.acquisition.stop()


async def test_candidate_service_and_all_control_methods_refuse_before_io(
    hass, reference
):
    entry, owner, unit = reference
    await owner.async_refresh()
    before = list(unit.calls)
    async_register_t300_services(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "start_t300_acquisition",
            {
                "config_entry_id": entry.entry_id,
                "duration_seconds": 3600,
                "candidates": ["clock"],
            },
            blocking=True,
            return_response=True,
        )
    assert not owner.acquisition.recording
    actions = [
        owner.async_set_legionella(True),
        owner.async_set_target_temperature(50),
        owner.async_set_device_datetime(None),
        owner.async_qualify_clock_minute(expected_words=[], target_minute=1),
        owner.async_reconcile_clock_minute(expected_words=[], operation_id="synthetic"),
    ]
    for action in actions:
        with pytest.raises(CommandRejected):
            await action
    assert unit.calls == before


@pytest.mark.parametrize(
    "state",
    [
        ConfigEntryState.NOT_LOADED,
        ConfigEntryState.SETUP_RETRY,
        ConfigEntryState.SETUP_ERROR,
        ConfigEntryState.UNLOAD_IN_PROGRESS,
    ],
)
async def test_runtime_state_revocation_prevents_another_reference_request(
    hass, reference, state
):
    entry, owner, unit = reference
    await owner.async_refresh()
    before = list(unit.calls)
    entry.mock_state(hass, state)
    await owner.async_refresh()
    assert unit.calls == before
    assert not owner.last_update_success


async def test_invalid_strategy_remains_diagnosable_without_runtime(hass):
    from custom_components.proxon_hesp.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"profile": "t300_v38_modbus"},
        options={CONF_T300_READ_STRATEGY: "unknown"},
    )
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["read_strategy"] is None
    assert result["read_strategy_error"] == "invalid_t300_read_strategy"
    assert result["runtime_available"] is False


async def test_first_failure_saves_stop_without_overwriting_write_options(reference):
    entry, owner, unit = reference
    original = dict(entry.options)
    await owner.async_refresh()
    await fail_cycles(owner, unit, 2)
    assert dict(entry.options) == original
    await fail_cycles(owner, unit, 1)
    assert dict(entry.options) == {**original, "t300_reference_stopped": True}
    assert owner.read_diagnostics["reference"]["saved_stop"] is True


async def test_unsupported_firmware_stops_before_reference_ranges(reference):
    entry, owner, unit = reference
    unit.words[4, 81] = 39
    await owner.async_refresh()
    assert unit.calls == [(4, 81, 1)]
    assert not owner.last_update_success
    assert entry.options["t300_reference_stopped"] is True
    assert owner.read_diagnostics["reference"]["initial_firmware_check"]["words"] == [
        39
    ]


async def test_isolated_io_failure_keeps_reading_and_resets_the_count(reference):
    entry, owner, unit = reference
    await owner.async_refresh()
    await fail_cycles(owner, unit, 2)
    assert not owner.last_update_success
    rule = owner.read_diagnostics["reference"]["stop_rule"]
    assert rule["consecutive_failed_cycles"] == 2
    assert [row["consecutive"] for row in rule["recent_cycle_failures"]] == [1, 2]
    assert not owner.read_diagnostics["reference"]["stopped"]
    assert owner.update_interval is not None
    assert "t300_reference_stopped" not in entry.options
    assert unit.disconnect_count == 0
    unit.fail_at = None
    await owner.async_refresh()
    assert owner.last_update_success
    rule = owner.read_diagnostics["reference"]["stop_rule"]
    assert rule["consecutive_failed_cycles"] == 0
    assert rule["failed_cycles_total"] == 2
    # Failed cycles never repeat a request or the firmware check.
    assert unit.calls == [(4, 81, 1), *EXPECTED, (3, 0, 4), (3, 0, 4), *EXPECTED]


async def test_reference_outages_preserve_the_failing_block_per_cycle(
    reference, caplog
):
    _, owner, unit = reference
    await owner.async_refresh()
    unit.reply = TimeoutError("private detail")
    for block in [(4, 23), (3, 0), None, (4, 11)]:
        unit.fail_at = block
        await owner.async_refresh()
    diag = owner.read_diagnostics["reference"]
    failures = diag["stop_rule"]["recent_cycle_failures"]
    assert [(r["poll_id"], r["consecutive"]) for r in failures] == [
        (2, 1),
        (3, 2),
        (5, 1),
    ]
    assert [(r["function"], r["address"], r["count"]) for r in failures] == [
        (4, 23, 6),
        (3, 0, 4),
        (4, 11, 6),
    ]
    assert all(
        r["stage"] == "reference_range" and r["duration_ns"] >= 0 for r in failures
    )
    assert "private detail" not in str(failures)
    assert all("words" not in r for r in failures)
    assert caplog.text.count("T300 first read failure:") == 2
    assert diag["last_complete_poll_reads"][-1]["poll_id"] == 4
    assert not diag["stopped"]


async def test_third_consecutive_failed_cycle_latches_the_stop(reference):
    entry, owner, unit = reference
    await owner.async_refresh()
    await fail_cycles(owner, unit, 3)
    diag = owner.read_diagnostics["reference"]
    assert diag["stopped"] and diag["saved_stop"]
    assert diag["first_failure"]["consecutive_failed_cycles"] == 3
    assert diag["first_failure"]["code"] == "backend_error"
    assert owner.update_interval is None
    assert unit.disconnect_count == 1 and not unit.connected
    calls = list(unit.calls)
    for _ in range(3):
        await owner.async_refresh()
    assert unit.calls == calls


async def test_link_closed_by_a_failure_is_reopened_at_the_next_cycle(reference):
    _, owner, unit = reference
    await owner.async_refresh()
    unit.drop_on_failure = True
    await fail_cycles(owner, unit, 1)
    assert not unit.connected and unit.reopen_calls == 0
    unit.fail_at = None
    await owner.async_refresh()
    assert owner.last_update_success and unit.reopen_calls == 1
    assert owner.read_diagnostics["reference"]["stop_rule"]["reopens"] == 1


async def test_failed_reopen_counts_as_a_failed_cycle(reference):
    _, owner, unit = reference
    await owner.async_refresh()
    unit.drop_on_failure = True
    await fail_cycles(owner, unit, 1)
    unit.reopen_error = StrictPortError("connection_error")
    await owner.async_refresh()
    await owner.async_refresh()
    diag = owner.read_diagnostics["reference"]
    assert unit.reopen_calls == 2
    assert diag["stopped"]
    assert diag["first_failure"]["code"] == "connection_error"
    assert diag["first_failure"]["consecutive_failed_cycles"] == 3
    first, *reopens = diag["stop_rule"]["recent_cycle_failures"]
    assert first["address"] == 0
    assert all(r["stage"] == "reference_link" and "address" not in r for r in reopens)
    assert diag["last_attempt_reads"] == []
    assert diag["last_complete_poll_reads"][-1]["poll_id"] == 1


async def test_refused_reopen_latches_the_stop_at_once(reference):
    _, owner, unit = reference
    await owner.async_refresh()
    unit.drop_on_failure = True
    await fail_cycles(owner, unit, 1)
    unit.reopen_error = StrictPortError("read_reconnect_not_allowed")
    await owner.async_refresh()
    diag = owner.read_diagnostics["reference"]
    assert diag["stopped"]
    assert diag["first_failure"]["consecutive_failed_cycles"] == 1


@pytest.fixture
async def recovering_reference(hass, reference, monkeypatch):
    entry, _, unit = reference
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
            CONF_T300_REFERENCE_RECOVERY: True,
        },
    )
    owner = t300.T300Coordinator(hass, entry, unit)
    entry.runtime_data = owner
    owner.reference_guard = SimpleNamespace(ready=True, pending=None)
    clock = Clock()
    monkeypatch.setattr(owner._read_recovery, "_clock", clock)
    await owner.async_refresh()
    assert owner.last_update_success and unit.calls == [(4, 81, 1), *EXPECTED]
    unit.drop_on_failure = True
    unit.fail_at, unit.reply = (3, 0), StrictPortTimeoutError()
    await owner.async_refresh()
    assert not owner.last_update_success and not unit.connected
    assert unit.calls == [(4, 81, 1), *EXPECTED, EXPECTED[0]]
    yield entry, owner, unit, clock
    owner.closing = True
    owner.update_interval = None


@pytest.mark.parametrize("fail_reopen", [False, True])
async def test_reference_recovery_backoff_and_full_poll(
    recovering_reference, fail_reopen
):
    _, owner, unit, clock = recovering_reference
    recovery = owner._read_recovery
    if fail_reopen:
        unit.reopen_error = StrictPortError("connection_error")
    for attempt, delay in enumerate((30, 60, 120, 240, 300, 300), 1):
        assert recovery.pending and recovery.backoff_seconds == delay
        assert not owner.reference_stopped and owner.update_interval is not None
        before = list(unit.calls)
        clock.advance(delay - 1)
        await owner.async_refresh()
        assert unit.calls == before and unit.reopen_calls == attempt - 1
        assert not owner.last_update_success and recovery.recovery_count == 0
        if attempt == 6:
            unit.fail_at = unit.reopen_error = None
            unit.words[3, 0] = 500
        clock.advance(1)
        await owner.async_refresh()
        assert unit.reopen_calls == attempt
        if attempt < 6:
            assert not owner.last_update_success
            assert unit.calls == before + ([] if fail_reopen else EXPECTED[:1])
    assert owner.last_update_success and unit.calls == before + EXPECTED
    assert owner.data["target_temperature"] == 50.0
    assert not recovery.pending and recovery.recovery_count == 1
    assert recovery.failure_count == recovery.backoff_seconds == 0
    assert recovery.next_attempt_monotonic is None
    rule = owner.read_diagnostics["reference"]["stop_rule"]
    assert rule["consecutive_failed_cycles"] == 0


async def test_reference_recovery_invalid_reply_still_stops(recovering_reference):
    _, owner, unit, clock = recovering_reference
    unit.reply = StrictPortError("invalid_response")
    clock.advance(30)
    await owner.async_refresh()
    assert owner.reference_stopped and owner.update_interval is None
    before = list(unit.calls)
    clock.advance(300)
    await owner.async_refresh()
    assert unit.calls == before and unit.reopen_calls == 1


async def test_reference_recovery_does_not_reopen_disabled_entry(recovering_reference):
    entry, owner, unit, clock = recovering_reference
    entry.disabled_by = ConfigEntryDisabler.USER
    before = list(unit.calls)
    clock.advance(30)
    await owner.async_refresh()
    assert not owner.last_update_success
    assert unit.calls == before and unit.reopen_calls == 0


async def test_slow_valid_response_is_logged_not_counted(reference):
    _, owner, unit = reference
    unit.delay_at = (4, 11)
    await owner.async_refresh()
    assert owner.last_update_success
    diag = owner.read_diagnostics["reference"]
    slow = diag["slow_responses"]
    assert slow["threshold_seconds"] == 0.25 and slow["count"] == 1
    assert slow["recent"][0]["function"] == 4
    assert slow["recent"][0]["address"] == 11
    assert slow["max_duration_ms"] >= 250
    assert diag["stop_rule"]["failed_cycles_total"] == 0


async def test_refresh_queued_behind_a_reload_does_not_report_a_device_error(
    reference, caplog
):
    _, owner, unit = reference
    await owner.async_refresh()
    async with owner.operation_lock:
        refresh = asyncio.create_task(owner.async_refresh())
        await asyncio.sleep(0)
        owner.closing = True
    await refresh
    assert "Error fetching T300 data" not in caplog.text
    assert not owner.last_update_success
    assert unit.calls == [(4, 81, 1), *EXPECTED]
    assert owner.last_poll["poll_id"] == 1
    assert owner.read_diagnostics["reference"]["current_read_gap"] is None
    # A refused unload can resume polling and a genuine read failure still logs.
    owner.closing = False
    await owner.async_refresh()
    assert owner.last_update_success
    await fail_cycles(owner, unit, 1)
    assert "Error fetching T300 data: T300 reference read failed" in caplog.text


async def test_transport_error_during_unload_still_logs(reference, monkeypatch, caplog):
    _, owner, unit = reference
    await owner.async_refresh()

    async def timeout(*_args):
        owner.closing = True
        raise StrictPortTimeoutError()

    monkeypatch.setattr(unit, "read", timeout)
    await owner.async_refresh()
    assert "Error fetching T300 data: T300 reference read failed" in caplog.text
    assert owner.read_diagnostics["reference"]["current_read_gap"]["failed_cycles"] == 1
