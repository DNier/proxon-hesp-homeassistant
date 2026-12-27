"""Read recovery is bounded, exclusive and never replays device writes."""

import asyncio
import json
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.const import (
    CONF_T300_CONTROL_GUARD_CREATED,
    CONF_T300_LEGIONELLA_CONTROL,
)
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_connection import command_guard_binding
from custom_components.proxon_hesp.t300_control_setup import PreparedControlOwner
from custom_components.proxon_hesp.t300_strict_port import (
    StrictPortConfig,
    T300StrictPort,
)
from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard
from tests.test_t300 import FakeUnit
from tests.test_t300_read_diagnostics import local_peer


class Clock:
    """Advance only the recovery clock, never asyncio's wall clock."""

    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class NativeUnit(FakeUnit):
    """Native SDK shape: its normal read lazily opens the existing unit."""

    def __init__(self):
        super().__init__()
        self.connected = True
        self.disconnect_count = 0

    async def disconnect(self):
        self.disconnect_count += 1
        self.connected = False

    async def _read(self, function, address, count):
        self.connected = True
        return await super()._read(function, address, count)


@asynccontextmanager
async def native_scope(hass, monkeypatch):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    entry = MockConfigEntry(domain="proxon_hesp", data={"profile": "t300_v38_modbus"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    unit = NativeUnit()
    owner = t300.T300Coordinator(hass, entry, unit)
    entry.runtime_data = owner
    clock = Clock()
    owner._read_recovery = t300.ReadRecovery(clock=clock)
    try:
        yield SimpleNamespace(owner=owner, entry=entry, unit=unit, clock=clock)
    finally:
        owner.closing = True
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


@asynccontextmanager
async def recovery_scope(
    hass, monkeypatch, tmp_path, *, controls=False, prepared_owner=False
):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    async with local_peer() as peer:
        disconnected = asyncio.Event()

        def state_changed(value):
            if value == "failed":
                disconnected.set()

        port = T300StrictPort(
            StrictPortConfig(
                "127.0.0.1",
                peer.port,
                20,
                timeout_seconds=0.08,
                message_spacing_seconds=0,
            ),
            on_state_change=state_changed,
        )
        options = {CONF_T300_LEGIONELLA_CONTROL: True} if controls else {}
        if prepared_owner:
            assert controls
            options[CONF_T300_CONTROL_GUARD_CREATED] = True
        entry = MockConfigEntry(
            domain="proxon_hesp",
            unique_id="synthetic-read-recovery",
            data={
                "profile": "t300_v38_modbus",
                "host": "127.0.0.1",
                "port": peer.port,
                "unit_id": 20,
            },
            options=options,
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)
        clock = Clock()
        guard = None
        prepared = None
        marker = tmp_path / "marker.json"
        ledger = tmp_path / "writes.jsonl"
        policy = WritePolicy(True, frozenset({"legionella_config"}))
        if controls:
            peer.words[25] = 0
            guard = T300WriteGuard(
                ledger, entry.entry_id, binding=command_guard_binding(entry)
            )
            await guard.initialize()
        if prepared_owner:
            data = {
                "format": 1,
                "entry_id": entry.entry_id,
                "binding": guard.binding,
                "guard_created": True,
            }
            marker.write_text(json.dumps(data))
            marker.chmod(0o600)
            prepared = PreparedControlOwner(
                port, guard, policy, port.config, hass, entry, marker, data
            )
            await prepared.async_start()
        else:
            await port.start()
        owner = t300.T300Coordinator(hass, entry, port)
        entry.runtime_data = owner
        owner._read_recovery = t300.ReadRecovery(clock=clock)
        if prepared is not None:
            owner.control_owner = prepared
        if controls:
            owner.prepare_controls(guard, policy)
            # This fixture constructs the coordinator without HA entities.
            owner.commands.bind_control("legionella_config", lambda: True)
        state = SimpleNamespace(
            peer=peer,
            port=port,
            owner=owner,
            entry=entry,
            clock=clock,
            guard=guard,
            ledger=ledger,
            marker=marker,
            disconnected=disconnected,
        )
        try:
            yield state
        finally:
            owner.closing = True
            if owner.commands is not None:
                owner.commands.close()
            await owner.acquisition.stop()
            await port.close()
            # This scope owns cleanup; it did not load HA platforms. Avoid a
            # second integration unload when the test harness stops HA.
            entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


def snapshot(state):
    return state.owner.read_diagnostics["recovery"]


async def fail_read(state, fault="timeout"):
    state.peer.fault = fault
    await state.owner.async_refresh()
    assert state.owner.last_update_success is False
    assert not state.port.connected
    assert snapshot(state)["pending"] is True


@pytest.mark.parametrize("fault", ["timeout", "crc", "peer_close"])
async def test_real_fault_recovers_complete_poll_without_writes_or_inline_retry(
    hass, monkeypatch, socket_enabled, tmp_path, fault
):
    async with recovery_scope(hass, monkeypatch, tmp_path) as state:
        await state.owner.async_refresh()
        assert state.owner.last_update_success is True
        initial = deepcopy(state.owner.data)
        assert len(state.peer.requests) == 17

        await fail_read(state, fault)
        original_failure = deepcopy(
            state.owner.read_diagnostics["poll_reads"]["first_failure"]
        )
        calls = len(state.peer.requests)
        assert calls == 23  # one failed read, not another attempt of that request
        assert state.peer.connections == 1
        assert snapshot(state)["attempt_count"] == 0
        assert snapshot(state)["backoff_seconds"] == 30

        state.peer.fault = None
        state.clock.advance(29)
        for _ in range(3):
            await state.owner.async_refresh()
        assert len(state.peer.requests) == calls
        assert state.peer.connections == 1
        assert state.owner.last_update_success is False

        state.clock.advance(1)
        await state.owner.async_refresh()
        assert state.owner.last_update_success is True
        assert state.owner.data == initial
        assert len(state.peer.requests) == calls + 17
        assert state.peer.connections == 2
        assert state.peer.peak_connections == 1
        assert not state.peer.writes and not state.peer.faults
        assert all(
            row["function"] in (3, 4) and row["argument"] == 1
            for row in state.peer.requests
        )
        assert snapshot(state)["pending"] is False
        assert snapshot(state)["in_progress"] is False
        assert snapshot(state)["recovery_count"] == 1
        assert state.owner.read_diagnostics["poll_reads"]["first_failure"] == (
            original_failure
        )


async def test_second_idle_loss_logs_the_new_event_instead_of_the_previous_episode(
    hass, monkeypatch, socket_enabled, tmp_path, caplog
):
    async with recovery_scope(hass, monkeypatch, tmp_path) as state:
        await state.owner.async_refresh()
        callback_times = []
        for episode in range(2):
            state.disconnected.clear()
            for writer in tuple(state.peer._writers):
                writer.close()
            await asyncio.wait_for(state.disconnected.wait(), 2)
            callback = state.port.read_diagnostics["last_connection_loss"]
            callback_times.append(callback["request_end_monotonic_ns"])
            await state.owner.async_refresh()
            assert state.owner.last_update_success is False
            messages = [
                row.getMessage()
                for row in caplog.records
                if row.name == t300.__name__
                and row.getMessage().startswith("T300 first read failure:")
            ]
            assert len(messages) == episode + 1
            logged = json.loads(messages[-1].split(": ", 1)[1])
            assert logged["stage"] == "connection_lost"
            assert logged["request_end_monotonic_ns"] == callback_times[-1]
            state.clock.advance(30)
            await state.owner.async_refresh()
            assert state.owner.last_update_success is True
        assert callback_times[1] > callback_times[0]
        assert snapshot(state)["recovery_count"] == 2
        assert state.peer.peak_connections == 1 and not state.peer.writes


async def test_repeated_faults_back_off_without_a_hot_loop_and_success_resets_delay(
    hass, monkeypatch, socket_enabled, tmp_path
):
    async with recovery_scope(hass, monkeypatch, tmp_path) as state:
        await state.owner.async_refresh()
        await fail_read(state)
        for attempt, delay in enumerate((30, 60, 120, 240, 300), 1):
            assert snapshot(state)["backoff_seconds"] == delay
            requests, connections = len(state.peer.requests), state.peer.connections
            state.clock.advance(delay - 1)
            for _ in range(3):
                await state.owner.async_refresh()
            assert len(state.peer.requests) == requests
            assert state.peer.connections == connections
            state.clock.advance(1)
            await state.owner.async_refresh()
            assert state.owner.last_update_success is False
            assert state.peer.connections == connections + 1
            assert len(state.peer.requests) == requests + 6
            assert snapshot(state)["attempt_count"] == attempt
        assert snapshot(state)["backoff_seconds"] == 300
        state.peer.fault = None
        state.clock.advance(300)
        await state.owner.async_refresh()
        assert state.owner.last_update_success is True
        assert state.peer.peak_connections == 1 and not state.peer.writes

        await fail_read(state)
        assert snapshot(state)["backoff_seconds"] == 30


@pytest.mark.parametrize(
    "change",
    ["closing", "unloaded", "disabled", "replaced", "endpoint", "options"],
)
async def test_stale_disabled_or_unloading_runtime_never_reconnects(
    hass, monkeypatch, socket_enabled, tmp_path, change
):
    async with recovery_scope(hass, monkeypatch, tmp_path) as state:
        await state.owner.async_refresh()
        await fail_read(state)
        requests, connections = len(state.peer.requests), state.peer.connections
        if change == "closing":
            state.owner.closing = True
        elif change == "unloaded":
            state.entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
        elif change == "disabled":
            state.entry.disabled_by = ConfigEntryDisabler.USER
        elif change == "replaced":
            state.entry.runtime_data = object()
        elif change == "endpoint":
            hass.config_entries.async_update_entry(
                state.entry, data={**state.entry.data, "host": "changed.invalid"}
            )
        else:
            hass.config_entries.async_update_entry(
                state.entry, options={"synthetic_option": True}
            )
        state.clock.advance(300)
        await state.owner.async_refresh()
        assert state.owner.last_update_success is False
        assert len(state.peer.requests) == requests
        assert state.peer.connections == connections
        assert not state.peer.writes


@pytest.mark.parametrize("prepared", [False, True])
async def test_lost_write_ack_stays_inhibited_and_ledger_unchanged_after_read_recovery(
    hass, monkeypatch, socket_enabled, tmp_path, prepared
):
    async with recovery_scope(
        hass, monkeypatch, tmp_path, controls=True, prepared_owner=prepared
    ) as state:
        await state.owner.async_refresh()
        state.peer.mode = "lost_ack"
        with pytest.raises(CommandUnconfirmed):
            await state.owner.async_set_legionella(True)
        commands = state.owner.commands
        pending = deepcopy(state.guard.pending)
        unconfirmed = commands._unconfirmed
        ledger = state.ledger.read_bytes()
        marker = state.marker.read_bytes() if prepared else None
        assert pending is not None and commands.inhibited
        assert len(state.peer.writes) == 1

        # A failed write is never repeated; only a later poll may recover reads.
        await state.owner.async_refresh()
        assert state.owner.last_update_success is False
        state.clock.advance(30)
        await state.owner.async_refresh()
        assert state.owner.last_update_success is True
        assert state.owner.commands is commands
        assert commands._unconfirmed is unconfirmed
        assert commands.inhibited
        assert state.guard.pending == pending
        assert state.ledger.read_bytes() == ledger
        if prepared:
            assert state.marker.read_bytes() == marker
        assert len(state.peer.writes) == 1
        requests = len(state.peer.requests)
        with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
            await state.owner.async_set_legionella(False)
        assert len(state.peer.requests) == requests
        assert state.peer.peak_connections == 1


async def test_write_queued_during_recovery_is_revoked_before_dispatch(
    hass, monkeypatch, socket_enabled, tmp_path
):
    async with recovery_scope(hass, monkeypatch, tmp_path, controls=True) as state:
        await state.owner.async_refresh()
        await fail_read(state)
        state.peer.fault = None
        state.clock.advance(30)
        entered, release = asyncio.Event(), asyncio.Event()
        reconnect = state.port.reconnect_for_read

        async def hold_reconnect(is_current=None):
            entered.set()
            await release.wait()
            await reconnect(is_current)

        monkeypatch.setattr(state.port, "reconnect_for_read", hold_reconnect)
        recovery = asyncio.create_task(state.owner.async_refresh())
        queued = None
        try:
            await asyncio.wait_for(entered.wait(), 2)
            assert snapshot(state)["in_progress"] is True
            queued = asyncio.create_task(state.owner.async_set_legionella(True))
            await asyncio.sleep(0)
            assert not queued.done()
            release.set()
            await asyncio.wait_for(recovery, 2)
            with pytest.raises(CommandRejected, match="intent_revoked"):
                await asyncio.wait_for(queued, 2)
            assert state.owner.last_update_success is True
            assert not state.peer.writes
            assert state.guard.pending is None
            assert state.peer.peak_connections == 1
        finally:
            release.set()
            for task in (recovery, queued):
                if task is not None and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)


async def test_cancelled_recovery_cannot_start_late_and_unload_prevents_another_attempt(
    hass, monkeypatch, socket_enabled, tmp_path
):
    async with recovery_scope(hass, monkeypatch, tmp_path) as state:
        await state.owner.async_refresh()
        await fail_read(state)
        state.peer.fault = None
        state.clock.advance(30)
        entered, release = asyncio.Event(), asyncio.Event()
        reconnect = state.port.reconnect_for_read

        async def hold_reconnect(is_current=None):
            entered.set()
            await release.wait()
            await reconnect(is_current)

        monkeypatch.setattr(state.port, "reconnect_for_read", hold_reconnect)
        recovery = asyncio.create_task(state.owner._async_update_data())
        await asyncio.wait_for(entered.wait(), 2)
        state.owner.closing = True
        recovery.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(recovery, 2)
        release.set()
        requests, connections = len(state.peer.requests), state.peer.connections
        state.clock.advance(300)
        await state.owner.async_refresh()
        assert len(state.peer.requests) == requests
        assert state.peer.connections == connections
        assert not state.port.connected and not state.peer.writes
        assert snapshot(state)["in_progress"] is False


@pytest.mark.parametrize("flag", ["cleanup_failed", "callback_failed"])
async def test_failed_transport_health_blocks_recovery_without_another_connection(
    hass, monkeypatch, socket_enabled, tmp_path, flag
):
    async with recovery_scope(hass, monkeypatch, tmp_path) as state:
        await state.owner.async_refresh()
        await fail_read(state)
        requests, connections = len(state.peer.requests), state.peer.connections
        setattr(state.port, flag, True)
        for _ in range(3):
            state.clock.advance(300)
            await state.owner.async_refresh()
        assert state.owner.last_update_success is False
        assert snapshot(state)["blocked_reason"] == "transport_" + flag
        assert snapshot(state)["attempt_count"] == 0
        assert len(state.peer.requests) == requests
        assert state.peer.connections == connections
        assert not state.peer.writes


async def test_prepared_owner_marker_conflict_blocks_recovery_and_preserves_ledger(
    hass, monkeypatch, socket_enabled, tmp_path
):
    async with recovery_scope(
        hass, monkeypatch, tmp_path, controls=True, prepared_owner=True
    ) as state:
        await state.owner.async_refresh()
        await fail_read(state)
        requests, connections = len(state.peer.requests), state.peer.connections
        ledger = state.ledger.read_bytes()
        marker = json.loads(state.marker.read_text())
        marker["entry_id"] = "different-synthetic-entry"
        state.marker.write_text(json.dumps(marker))
        for _ in range(3):
            state.clock.advance(300)
            await state.owner.async_refresh()
        assert state.owner.last_update_success is False
        assert snapshot(state)["blocked_reason"] == "owner_validation_failed"
        assert len(state.peer.requests) == requests
        assert state.peer.connections == connections
        assert state.ledger.read_bytes() == ledger
        assert state.guard.pending is None
        assert not state.peer.writes


async def test_unsupported_firmware_is_not_repaired_by_reconnecting_transport(
    hass, monkeypatch, socket_enabled, tmp_path
):
    async with recovery_scope(hass, monkeypatch, tmp_path) as state:
        await state.owner.async_refresh()
        state.peer.words[81] = 39
        for _ in range(3):
            state.clock.advance(300)
            await state.owner.async_refresh()
            assert state.owner.last_update_success is False
        assert state.peer.connections == 1
        assert len(state.peer.requests) == 20  # 17 core, then firmware only
        assert snapshot(state)["attempt_count"] == 0
        assert not state.peer.writes


async def test_nonrecoverable_fake_reader_still_recovers_values_without_transport_calls(
    hass, monkeypatch
):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    entry = MockConfigEntry(domain="proxon_hesp", data={"profile": "t300_v38_modbus"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    unit = FakeUnit()
    owner = t300.T300Coordinator(hass, entry, unit)
    entry.runtime_data = owner
    owner._read_recovery = t300.ReadRecovery(clock=Clock())
    await owner.async_refresh()
    unit.words[4, 12] = []
    await owner.async_refresh()
    assert owner.last_update_success is False
    unit.words[4, 12] = [1080]
    await owner.async_refresh()
    assert owner.last_update_success is True
    assert unit.max_active == 1
    assert snapshot(SimpleNamespace(owner=owner))["attempt_count"] == 0
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def test_native_reader_recycles_same_unit_then_uses_only_existing_read_plan(
    hass, monkeypatch
):
    async with native_scope(hass, monkeypatch) as state:
        owner, unit, clock = state.owner, state.unit, state.clock
        await owner.async_refresh()
        unit.words[4, 12] = OSError("synthetic native reader disconnect")
        await owner.async_refresh()
        assert owner.last_update_success is False
        before = len(unit.calls)
        unit.words[4, 12] = [1080]
        clock.advance(29)
        await owner.async_refresh()
        assert len(unit.calls) == before and unit.disconnect_count == 0
        clock.advance(1)
        await owner.async_refresh()
        assert owner.last_update_success is True
        assert owner.unit is unit and unit.disconnect_count == 1
        assert len(unit.calls) == before + 17
        assert unit.calls[-17:] == [
            (function, address, 1) for function, address, _key, _kind in t300.READ_PLAN
        ]
        assert unit.max_active == 1
        assert owner.read_diagnostics["recovery"]["recovery_count"] == 1


async def test_unloaded_native_reader_cannot_lazy_open_from_a_later_poll(
    hass, monkeypatch
):
    async with native_scope(hass, monkeypatch) as state:
        await state.owner.async_refresh()
        state.unit.connected = False
        state.entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
        requests = len(state.unit.calls)
        for _ in range(3):
            state.clock.advance(300)
            await state.owner.async_refresh()
        assert state.owner.last_update_success is False
        assert state.unit.connected is False
        assert len(state.unit.calls) == requests
        assert state.unit.disconnect_count == 0


async def test_native_disconnect_failure_is_fatal_without_lazy_read_or_another_attempt(
    hass, monkeypatch
):
    async with native_scope(hass, monkeypatch) as state:
        await state.owner.async_refresh()
        state.unit.words[4, 12] = OSError("synthetic native read failure")
        await state.owner.async_refresh()
        state.unit.words[4, 12] = [1080]
        requests = len(state.unit.calls)

        async def failed_disconnect():
            state.unit.disconnect_count += 1
            raise OSError("synthetic uncertain cleanup")

        monkeypatch.setattr(state.unit, "disconnect", failed_disconnect)
        for _ in range(3):
            state.clock.advance(300)
            await state.owner.async_refresh()
        assert state.owner.last_update_success is False
        assert state.unit.disconnect_count == 1
        assert len(state.unit.calls) == requests
        assert snapshot(state)["blocked_reason"] == "transport_cleanup_failed"


async def test_native_recovery_cancellation_drains_disconnect_before_returning(
    hass, monkeypatch
):
    async with native_scope(hass, monkeypatch) as state:
        await state.owner.async_refresh()
        state.unit.words[4, 12] = OSError("synthetic native read failure")
        await state.owner.async_refresh()
        state.unit.words[4, 12] = [1080]
        requests = len(state.unit.calls)
        entered, release = asyncio.Event(), asyncio.Event()

        async def held_disconnect():
            state.unit.disconnect_count += 1
            entered.set()
            await release.wait()
            state.unit.connected = False

        monkeypatch.setattr(state.unit, "disconnect", held_disconnect)
        state.clock.advance(30)
        recovery = asyncio.create_task(state.owner._async_update_data())
        try:
            await asyncio.wait_for(entered.wait(), 2)
            recovery.cancel()
            for _ in range(3):
                await asyncio.sleep(0)
            assert not recovery.done()
            assert state.owner.operation_lock.locked()
            assert state.unit.connected is True
            assert len(state.unit.calls) == requests
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(recovery, 2)
            assert state.unit.connected is False
            assert len(state.unit.calls) == requests
            assert snapshot(state)["blocked_reason"] == "cancelled"
            state.owner.closing = True
            state.clock.advance(300)
            await state.owner.async_refresh()
            assert len(state.unit.calls) == requests
        finally:
            release.set()
            if not recovery.done():
                recovery.cancel()
                await asyncio.gather(recovery, return_exceptions=True)
