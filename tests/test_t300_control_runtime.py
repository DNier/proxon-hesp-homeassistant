"""Prepared controls share the existing coordinator and durable command guard."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_connection import (
    async_unload_t300_entry,
    async_update_t300_entry,
    command_guard_binding,
)
from custom_components.proxon_hesp.t300_services import (
    REGISTER_SCHEMA,
    _register_expectation,
    async_register_t300_services,
)
from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard
from custom_components.proxon_hesp.t300_write_plan import WriteRange, propose_d04
from tests.test_t300 import WORDS
from tests.test_t300_commands import Port


@pytest.fixture
async def prepared(hass, tmp_path, monkeypatch):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    entry = MockConfigEntry(
        domain="proxon_hesp",
        unique_id="synthetic-t300",
        data={"profile": "t300_v38_modbus", "host": "synthetic.test", "port": 4196},
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    port = Port()
    port.config = SimpleNamespace(host="synthetic.test", port=4196, unit_id=20)
    port.words.update(WORDS)
    guard = T300WriteGuard(
        tmp_path / "writes.jsonl", entry.entry_id, binding=command_guard_binding(entry)
    )
    await guard.initialize()
    coordinator = t300.T300Coordinator(hass, entry, port)
    entry.runtime_data = coordinator
    coordinator.prepare_controls(
        guard,
        WritePolicy(
            True,
            frozenset({"legionella_config", "target_temperature"}),
            WriteRange(20, 55, 0.5, "synthetic-device-acceptance"),
        ),
    )
    await coordinator.async_refresh()
    # This fixture constructs the coordinator without loading HA platforms.
    for key in coordinator.control_capabilities:
        coordinator.commands.bind_control(key, lambda: True)
    yield entry, coordinator, port, guard
    coordinator.commands.close()
    await coordinator.acquisition.stop()
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def test_prepared_d04_reads_and_writes_on_the_same_owner_with_durable_ack(
    prepared,
):
    _entry, coordinator, port, guard = prepared
    assert coordinator.control_state["legionella_config"] is False
    assert port.calls[-1] == (3, 25)
    assert len(port.calls) == 18
    result = await coordinator.async_set_legionella(True)
    assert result.status == "readback_verified"
    assert result.operation_id is not None
    assert coordinator.control_state["legionella_config"] is True
    assert guard.pending is None
    assert port.writes == 1
    assert port.words[3, 39] == 1


@pytest.mark.parametrize("configured", [True, False])
async def test_existing_d04_reading_matches_verified_control_in_one_update(
    prepared, configured
):
    _entry, coordinator, port, _guard = prepared
    previous = not configured
    port.words[3, 25] = int(previous)
    coordinator.control_state["legionella_config"] = previous
    coordinator.data = {**coordinator.data, "legionella_configured": previous}
    old = coordinator.data
    poll = dict(coordinator.last_poll)
    updates = []

    def observe():
        updates.append(
            (
                coordinator.control_state["legionella_config"],
                coordinator.data["legionella_configured"],
            )
        )

    remove = coordinator.async_add_listener(observe)
    try:
        result = await coordinator.async_set_legionella(configured)
    finally:
        remove()
    assert result.status == "readback_verified"
    assert updates == [(configured, configured)]
    assert old["legionella_configured"] is previous
    assert coordinator.data == {**old, "legionella_configured": configured}
    assert coordinator.last_poll == poll
    assert port.writes == 1


async def test_lost_d04_ack_keeps_old_reading_until_explicit_reconciliation(
    prepared,
):
    _entry, coordinator, port, guard = prepared
    coordinator.data = {**coordinator.data, "legionella_configured": False}
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_legionella(True)
    assert coordinator.data["legionella_configured"] is False
    assert coordinator.reported_values["legionella_configured"] is None
    assert coordinator.control_state["legionella_config"] is False
    port.words[4, 13] = OSError("synthetic core unavailable")
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.reported_values["legionella_configured"] is None
    poll = dict(coordinator.last_poll)
    result = await coordinator.commands.reconcile(
        expected_operation_id=guard.pending["operation_id"], expected_raw=1
    )
    assert result.status == "explicitly_reconciled"
    assert coordinator.data["legionella_configured"] is True
    assert coordinator.reported_values["legionella_configured"] is True
    assert coordinator.control_state["legionella_config"] is True
    assert not coordinator.last_update_success
    assert coordinator.last_poll == poll
    assert port.writes == 1


async def test_d04_readback_does_not_add_a_reading_to_standard_data(prepared):
    _entry, coordinator, port, _guard = prepared
    before = dict(coordinator.data)
    assert "legionella_configured" not in before
    await coordinator.async_set_legionella(True)
    assert coordinator.data == before
    assert coordinator.control_state["legionella_config"] is True
    assert port.writes == 1


async def test_target_readback_publishes_to_existing_target_without_new_sensor(
    prepared,
):
    _entry, coordinator, port, _guard = prepared
    assert coordinator.data["target_temperature"] == 49.5
    result = await coordinator.async_set_target_temperature(50)
    assert result.after_raw == 500
    assert coordinator.data["target_temperature"] == 50
    assert len(coordinator.data) == 17
    assert port.writes == 1


async def test_failed_core_poll_cannot_authorize_controls_with_cached_values(prepared):
    _entry, coordinator, port, _guard = prepared
    port.words[4, 13] = OSError("synthetic disconnected core")
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    before = list(port.calls)
    with pytest.raises(CommandRejected, match="write_readiness_unavailable"):
        await coordinator.async_set_legionella(True)
    assert port.calls == before
    assert port.writes == 0


async def test_normal_poll_never_resolves_a_lost_ack_or_optimistically_changes_state(
    prepared,
):
    _entry, coordinator, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_legionella(True)
    token = guard.pending["operation_id"]
    assert coordinator.control_state["legionella_config"] is False
    await coordinator.async_refresh()
    assert coordinator.control_state["legionella_config"] is True
    assert guard.pending["operation_id"] == token
    assert coordinator.commands.inhibited
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await coordinator.async_set_legionella(False)
    assert port.writes == 1


async def test_restarted_controller_loads_pending_and_reconciles_only_explicitly(
    prepared, tmp_path
):
    entry, coordinator, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_legionella(True)
    pending = guard.pending
    reopened = T300WriteGuard(
        tmp_path / "writes.jsonl",
        entry.entry_id,
        binding=guard.binding,
        require_existing=True,
    )
    await reopened.initialize()
    restarted = T300Commands(
        port, asyncio.Lock(), coordinator.commands.policy, write_guard=reopened
    )
    before = list(port.calls)
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await restarted.apply(propose_d04(False))
    assert port.calls == before
    result = await restarted.reconcile(
        expected_operation_id=pending["operation_id"], expected_raw=1
    )
    assert result.write_attempted is False
    assert reopened.pending is None
    assert not restarted.inhibited
    assert port.writes == 1


async def test_a_reconfigured_endpoint_cannot_reconcile_old_device_pending(
    prepared, tmp_path
):
    entry, coordinator, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_legionella(True)
    changed = T300WriteGuard(
        tmp_path / "writes.jsonl",
        entry.entry_id,
        binding={**guard.binding, "endpoint_sha256": "b" * 64},
        require_existing=True,
    )
    with pytest.raises(RuntimeError):
        await changed.initialize()
    assert not changed.ready
    assert guard.pending is not None
    assert port.writes == 1


@pytest.mark.parametrize("unloaded", [True, False])
async def test_unload_revokes_queued_writes_before_waiting_for_a_poll(
    prepared, unloaded
):
    entry, coordinator, port, _guard = prepared
    port.disconnect = AsyncMock()
    port.connected = False
    # The real runtime lock is held; platform unload is the only substituted
    # HA lifecycle operation. There is no native connection in this fixture.
    with patch.object(
        coordinator.hass.config_entries,
        "async_unload_platforms",
        AsyncMock(return_value=unloaded),
    ):
        async with coordinator.operation_lock:
            queued = asyncio.create_task(coordinator.async_set_legionella(True))
            await asyncio.sleep(0)
            unloading = asyncio.create_task(
                async_unload_t300_entry(coordinator.hass, entry)
            )
            await asyncio.sleep(0)
            assert coordinator.closing
        with pytest.raises(CommandRejected, match="owner_unavailable"):
            await queued
        assert await unloading is unloaded
    assert coordinator.commands.inhibited
    assert coordinator.closing is unloaded
    assert port.writes == 0


async def test_unverified_calendar_procedure_never_calls_the_port(prepared):
    _entry, coordinator, port, _guard = prepared
    assert "device_datetime" not in coordinator.control_capabilities
    before = list(port.calls)
    with pytest.raises(CommandRejected, match="clock_write_procedure_unverified"):
        await coordinator.async_set_device_datetime(datetime.now(UTC))
    assert port.calls == before


async def test_read_only_reconciliation_does_not_require_f17_write_permission(prepared):
    _entry, coordinator, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_legionella(True)
    token = guard.pending["operation_id"]
    port.words[3, 39] = 0
    await coordinator.async_refresh()
    assert coordinator.data["modbus_write_enabled"] is False
    result = await coordinator.commands.reconcile(
        expected_operation_id=token, expected_raw=1
    )
    assert result.status == "explicitly_reconciled"
    assert guard.pending is None
    assert coordinator.control_state["legionella_config"] is True
    assert port.writes == 1
    assert port.words[3, 39] == 0


async def test_target_reconciliation_cannot_heal_an_unavailable_core_cache(prepared):
    _entry, coordinator, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_target_temperature(50)
    token = guard.pending["operation_id"]
    port.words[4, 13] = OSError("synthetic unavailable core")
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.data["target_temperature"] == 49.5
    assert coordinator.reported_values["target_temperature"] is None
    before = dict(coordinator.data)
    await coordinator.commands.reconcile(expected_operation_id=token, expected_raw=500)
    assert not coordinator.last_update_success
    assert coordinator.data == {**before, "target_temperature": 50}
    assert guard.pending is None
    assert port.writes == 1


@pytest.mark.parametrize(
    "changes",
    [{"host": "changed.test"}, {"unit_id": 21}, {"profile": "other-profile"}],
)
async def test_reconfiguration_cannot_release_an_old_queued_write(prepared, changes):
    entry, coordinator, port, guard = prepared
    before = list(port.calls)
    async with coordinator.operation_lock:
        queued = asyncio.create_task(coordinator.async_set_legionella(True))
        await asyncio.sleep(0)
        coordinator.hass.config_entries.async_update_entry(
            entry, data={**entry.data, **changes}
        )
    with pytest.raises(CommandRejected, match="owner_unavailable"):
        await queued
    assert port.calls == before
    assert guard.pending is None
    assert port.writes == 0


async def test_update_listener_revokes_commands_before_reload_can_wait(prepared):
    entry, coordinator, port, _guard = prepared
    entry.mock_state(coordinator.hass, ConfigEntryState.LOADED)
    reload_entered, release_reload = asyncio.Event(), asyncio.Event()

    async def hold_reload(_entry_id):
        reload_entered.set()
        await release_reload.wait()
        return True

    with patch.object(coordinator.hass.config_entries, "async_reload", hold_reload):
        updating = asyncio.create_task(async_update_t300_entry(coordinator.hass, entry))
        try:
            await asyncio.wait_for(reload_entered.wait(), 1)
            assert coordinator.closing
            assert coordinator.commands.inhibited
            with pytest.raises(CommandRejected, match="owner_unavailable"):
                await coordinator.async_set_legionella(True)
            assert port.writes == 0
        finally:
            release_reload.set()
            await updating


async def test_a_changed_port_configuration_cannot_use_an_old_guard(prepared):
    _entry, coordinator, port, guard = prepared
    before = list(port.calls)
    port.config = SimpleNamespace(host="unrelated.test", port=4196, unit_id=20)
    with pytest.raises(CommandRejected, match="owner_unavailable"):
        await coordinator.async_set_legionella(True)
    assert port.calls == before
    assert guard.pending is None
    assert port.writes == 0


async def test_acquisition_blocks_device_writes_without_altering_existing_owner(
    prepared,
):
    _entry, coordinator, port, _guard = prepared
    await coordinator.acquisition.start(3600, [])
    before = list(port.calls)
    with pytest.raises(CommandRejected, match="write_readiness_unavailable"):
        await coordinator.async_set_legionella(True)
    assert port.calls == before
    assert port.writes == 0
    assert coordinator.acquisition.recording


@pytest.mark.parametrize(
    ("fields", "raw"),
    [
        ({"expected_temperature": 5}, 50),
        ({"expected_temperature": 50.1}, 501),
        ({"expected_temperature": 80}, 800),
        ({"expected_legionella": "off"}, 0),
        ({"expected_legionella": "on"}, 1),
        ({"expected_raw": 501}, 501),
    ],
)
def test_reconciliation_preserves_display_field_until_command_is_known(fields, raw):
    from types import SimpleNamespace

    base = {"config_entry_id": "test", "operation_id": "a" * 32}
    payload = REGISTER_SCHEMA({**base, **fields})
    assert payload == {**base, **fields}
    assert REGISTER_SCHEMA(payload) == payload
    capability = "legionella_config" if raw in (0, 1) else "target_temperature"
    guard = SimpleNamespace(pending={"intent": {"capability": capability}})
    assert _register_expectation(payload, SimpleNamespace(reference_guard=guard)) == raw


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"expected_legionella": False},
        {"expected_legionella": "auto"},
        {"expected_temperature": True},
        {"expected_temperature": 50.01},
        {"expected_temperature": float("nan")},
        {"expected_temperature": 4.9},
        {"expected_temperature": 80.1},
        {"expected_temperature": 50.1, "expected_legionella": "off"},
        {"expected_raw": 0, "expected_legionella": "off"},
    ],
)
async def test_display_reconciliation_rejects_bad_inputs_without_io(prepared, fields):
    entry, coordinator, port, _guard = prepared
    async_register_t300_services(coordinator.hass)
    before = list(port.calls)
    with pytest.raises(vol.Invalid):
        await coordinator.hass.services.async_call(
            "proxon_hesp",
            "reconcile_t300_command",
            {"config_entry_id": entry.entry_id, "operation_id": "a" * 32, **fields},
            blocking=True,
            return_response=True,
        )
    assert port.calls == before


@pytest.mark.parametrize("expected", [0, "off"])
async def test_reconciliation_can_confirm_unchanged_d04_after_lost_reply(
    prepared, expected
):
    entry, coordinator, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_legionella(True)
    token = guard.pending["operation_id"]
    port.mode = "normal"
    port.words[3, 25] = 0
    async_register_t300_services(coordinator.hass)
    before = list(port.calls)
    payload = {"config_entry_id": entry.entry_id, "operation_id": token}
    for fields in ({"expected_temperature": 50.0}, {"expected_raw": 500}):
        with pytest.raises(ServiceValidationError):
            await coordinator.hass.services.async_call(
                "proxon_hesp",
                "reconcile_t300_command",
                {**payload, **fields},
                blocking=True,
                return_response=True,
            )
        assert port.calls == before
        assert guard.pending["operation_id"] == token
    payload["expected_raw" if expected == 0 else "expected_legionella"] = expected
    result = await coordinator.hass.services.async_call(
        "proxon_hesp",
        "reconcile_t300_command",
        payload,
        blocking=True,
        return_response=True,
    )
    assert result["display"] == {
        "menu": "D04",
        "unit": None,
        "before": "off",
        "requested": "on",
        "observed": "off",
    }
    assert not result["acknowledged"] and not result["write_attempted"]
    assert port.calls[len(before) :] == [(4, 81), (3, 25)]
    assert guard.pending is None and port.writes == 1


async def test_reconciliation_service_is_token_bound_and_sends_only_reads(prepared):
    entry, coordinator, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await coordinator.async_set_legionella(True)
    token = guard.pending["operation_id"]
    port.mode = "normal"
    port.words[3, 39] = 0
    async_register_t300_services(coordinator.hass)
    entry._async_set_state(coordinator.hass, ConfigEntryState.LOADED, None)
    try:
        before = list(port.calls)
        with pytest.raises(ServiceValidationError) as err:
            await coordinator.hass.services.async_call(
                "proxon_hesp",
                "reconcile_t300_command",
                {
                    "config_entry_id": entry.entry_id,
                    "operation_id": "0" * 32,
                    "expected_raw": 1,
                },
                blocking=True,
                return_response=True,
            )
        assert err.value.translation_key == "t300_reconciliation_failed"
        assert port.calls == before
        assert guard.pending["operation_id"] == token
        result = await coordinator.hass.services.async_call(
            "proxon_hesp",
            "reconcile_t300_command",
            {
                "config_entry_id": entry.entry_id,
                "operation_id": token,
                "expected_raw": 1,
            },
            blocking=True,
            return_response=True,
        )
        assert result["status"] == "explicitly_reconciled"
        assert result["operation_id"] == token
        assert result["write_attempted"] is False
        assert port.calls[len(before) :] == [(4, 81), (3, 25)]
        assert port.writes == 1
        assert guard.pending is None
    finally:
        entry._async_set_state(coordinator.hass, ConfigEntryState.NOT_LOADED, None)
