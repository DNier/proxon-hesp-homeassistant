"""Native minute-qualification wiring; synthetic owners and private guards only."""

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300, t300_control_setup
from custom_components.proxon_hesp.const import (
    CONF_PROFILE,
    DOMAIN,
    PROFILE_T300,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_CLOCK_MINUTE_QUALIFICATION as CLOCK,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_CONTROL_GUARD_CREATED as CREATED,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_LEGIONELLA_CONTROL as D04,
)
from custom_components.proxon_hesp.t300_clock_qualification import (
    CalendarObservation,
    ClockReadBracket,
    minute_intent,
)
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_connection import command_guard_binding
from custom_components.proxon_hesp.t300_services import async_register_t300_services
from tests import test_t300_optin_setup as optin_fixture_module
from tests.test_t300 import FakeUnit

setup_state = optin_fixture_module.setup_state

BASELINE = [12, 20, 7, 6, 12, 26, 1]
AFTER = [12, 22, 7, 6, 12, 26, 1]
TOKEN = "a" * 32
OBSERVATION = CalendarObservation(
    tuple(AFTER),
    tuple(
        ClockReadBracket(
            200 + i % 7,
            AFTER[i % 7],
            "2026-12-06T10:00:00+00:00",
            "2026-12-06T10:00:01+00:00",
            100 + i,
            101 + i,
        )
        for i in range(14)
    ),
)


def make_entry(hass, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Synthetic T300",
        unique_id="synthetic-minute-native",
        data={
            CONF_PROFILE: PROFILE_T300,
            "host": "synthetic.test",
            "port": 4196,
            "unit_id": 20,
        },
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


@dataclass
class Result:
    status: str = "readback_verified"
    capability: str = "clock_minute_qualification"
    address: int = 201
    requested_raw: int = 22
    before_words: tuple = tuple(BASELINE)
    after_words: tuple = tuple(AFTER)
    write_attempted: bool = True
    acknowledged: bool = True
    error_code: str | None = None
    operation_id: str = TOKEN
    after_observations: tuple = (OBSERVATION,)


async def test_clock_option_is_separate_default_off_and_preserves_history(hass):
    entry = make_entry(hass, {CREATED: True, "retained": "metadata"})
    initial = await hass.config_entries.options.async_init(entry.entry_id)
    assert initial["type"] is FlowResultType.FORM
    assert initial["step_id"] == "t300"
    assert initial["data_schema"]({}) == {}
    await hass.config_entries.options.async_configure(
        initial["flow_id"], {"t300_read_strategy": "individual"}
    )
    await hass.config_entries.options.async_configure(
        initial["flow_id"], {"t300_read_strategy": "standard"}
    )
    result = await hass.config_entries.options.async_configure(
        initial["flow_id"], {CLOCK: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CREATED: True, "retained": "metadata", CLOCK: True}
    assert D04 not in entry.options


@pytest.mark.parametrize("option", [CLOCK, D04])
async def test_options_cannot_reload_an_active_acquisition(hass, option):
    entry = make_entry(hass)
    entry.runtime_data = SimpleNamespace(acquisition=SimpleNamespace(recording=True))
    initial = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        initial["flow_id"], {"t300_read_strategy": "individual"}
    )
    await hass.config_entries.options.async_configure(
        initial["flow_id"], {"t300_read_strategy": "standard"}
    )
    result = await hass.config_entries.options.async_configure(
        initial["flow_id"], {option: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "t300_acquisition_active"}
    assert entry.options == {}


async def test_clock_only_setup_has_one_strict_owner_and_no_control_entity(
    hass, setup_state
):
    entry = setup_state.entry(enabled=False)
    hass.config_entries.async_update_entry(entry, options={CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert runtime.control_capabilities == frozenset({"clock_minute_qualification"})
    assert len(setup_state.ports) == 1 and runtime.unit.strict
    assert len(runtime.unit.calls) == 17 and runtime.unit.writes == 0
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(entities) == 18
    assert {entity.domain for entity in entities} == {"sensor", "binary_sensor"}
    assert runtime.control_state["device_datetime"] is None
    assert runtime.control_state["clock_words"] is None


@pytest.mark.parametrize("revoked", [CLOCK, D04])
async def test_combined_owner_is_revoked_before_reload_callback(
    hass, setup_state, revoked
):
    entry = setup_state.entry()
    hass.config_entries.async_update_entry(entry, options={D04: True, CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert runtime._control_owner_current()
    with patch.object(hass.config_entries, "async_reload", new=AsyncMock()):
        hass.config_entries.async_update_entry(
            entry, options={D04: True, CLOCK: True, revoked: False}
        )
        assert not runtime._control_owner_current()
        assert runtime.unit.writes == 0
        await hass.async_block_till_done()


async def test_service_action_routes_explicit_words_and_minute(hass, setup_state):
    entry = setup_state.entry(enabled=False)
    hass.config_entries.async_update_entry(entry, options={CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    runtime.commands.qualify_clock_minute = AsyncMock(return_value=Result())
    result = await hass.services.async_call(
        DOMAIN,
        "qualify_t300_clock_minute",
        {
            "config_entry_id": entry.entry_id,
            "expected_words": BASELINE,
            "target_minute": 22,
        },
        blocking=True,
        return_response=True,
    )
    runtime.commands.qualify_clock_minute.assert_awaited_once_with(
        expected_words=BASELINE, target_minute=22
    )
    assert result["address"] == 201
    assert runtime.control_state["clock_words"] is None
    assert runtime.unit.writes == 0


@pytest.mark.parametrize(
    "words",
    [BASELINE[:-1], BASELINE + [0], [True, *BASELINE[1:]], [0.0, *BASELINE[1:]]],
)
async def test_service_rejects_malformed_words_before_runtime(hass, words):
    async_register_t300_services(hass)
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "qualify_t300_clock_minute",
            {
                "config_entry_id": "missing",
                "expected_words": words,
                "target_minute": 22,
            },
            blocking=True,
            return_response=True,
        )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (CommandRejected("private backend message"), ServiceValidationError),
        (CommandUnconfirmed(Result(status="outcome_unconfirmed")), HomeAssistantError),
        (ValueError("private backend message"), ServiceValidationError),
    ],
)
async def test_service_errors_are_safe(hass, setup_state, error, expected):
    entry = setup_state.entry(enabled=False)
    hass.config_entries.async_update_entry(entry, options={CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.commands.qualify_clock_minute = AsyncMock(side_effect=error)
    with pytest.raises(expected) as raised:
        await hass.services.async_call(
            DOMAIN,
            "qualify_t300_clock_minute",
            {
                "config_entry_id": entry.entry_id,
                "expected_words": BASELINE,
                "target_minute": 22,
            },
            blocking=True,
            return_response=True,
        )
    assert "private backend message" not in str(raised.value)
    assert entry.runtime_data.unit.writes == 0


async def test_confirmed_clock_state_never_repairs_core_poll(hass):
    entry = make_entry(hass)
    coordinator = t300.T300Coordinator(hass, entry, FakeUnit())
    coordinator.last_update_success = False
    coordinator._control_result(Result())
    assert coordinator.control_state["clock_words"] == AFTER
    assert coordinator.control_state["device_datetime"] is None
    assert not coordinator.last_update_success
    assert (
        coordinator.control_state["clock_observation"]["request_end_monotonic_ns"]
        == 114
    )
    assert (
        coordinator.control_state["clock_observation"]["request_end_utc"]
        == "2026-12-06T10:00:01+00:00"
    )


async def test_disabled_native_reader_can_reconcile_clock_with_f17_off(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = make_entry(hass, {CLOCK: True})
    owner = await t300_control_setup.async_prepare_control_owner(
        hass, entry, WritePolicy(True, frozenset({"clock_minute_qualification"}))
    )
    token = await owner.guard.arm(minute_intent(BASELINE, 22).guard_intent())
    before = (tmp_path / DOMAIN / f"t300-writes-{entry.entry_id}.jsonl").read_bytes()
    hass.config_entries.async_update_entry(entry, options={CREATED: True})
    guard = await t300_control_setup.async_load_control_guard(hass, entry)
    unit = FakeUnit()
    unit.words.update({(3, 200 + i): [word] for i, word in enumerate(AFTER)})
    unit.words[3, 39] = [0]
    coordinator = t300.T300Coordinator(hass, entry, unit)
    coordinator.prepare_readonly_reconciliation(guard)
    entry.runtime_data = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    try:
        result = await coordinator.async_reconcile_clock_minute(
            expected_words=AFTER, operation_id=token
        )
    finally:
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    assert result.status == "explicitly_reconciled"
    assert guard.pending is None
    assert not coordinator.commands.policy.enabled
    assert not coordinator.control_capabilities
    assert not any(identity[:2] == (3, 39) for identity in unit.calls)
    assert coordinator.control_state["clock_words"] == AFTER
    after = (tmp_path / DOMAIN / f"t300-writes-{entry.entry_id}.jsonl").read_bytes()
    assert after.startswith(before)
    assert len(unit.calls) == 15


async def test_readonly_loader_never_constructs_port_or_changes_marker(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = make_entry(hass, {D04: True})
    owner = await t300_control_setup.async_prepare_control_owner(
        hass, entry, WritePolicy(True, frozenset({"legionella_config"}))
    )
    token = await owner.guard.arm(
        {
            "capability": "legionella_config",
            "address": 25,
            "before_raw": 0,
            "requested_raw": 1,
            "source_id": "synthetic",
        }
    )
    marker = tmp_path / DOMAIN / f"t300-write-guard-created-{entry.entry_id}.json"
    saved = marker.read_bytes()
    hass.config_entries.async_update_entry(entry, options={CREATED: True})
    with patch.object(t300_control_setup, "T300StrictPort", side_effect=AssertionError):
        guard = await t300_control_setup.async_load_control_guard(hass, entry)
    assert guard.pending["operation_id"] == token
    assert marker.read_bytes() == saved
    assert entry.options == {CREATED: True}


@pytest.mark.parametrize("missing", ["marker", "ledger", "both"])
async def test_readonly_loader_never_recreates_missing_history(hass, tmp_path, missing):
    hass.config.config_dir = str(tmp_path)
    entry = make_entry(hass, {D04: True})
    await t300_control_setup.async_prepare_control_owner(
        hass, entry, WritePolicy(True, frozenset({"legionella_config"}))
    )
    ledger = tmp_path / DOMAIN / f"t300-writes-{entry.entry_id}.jsonl"
    marker = tmp_path / DOMAIN / f"t300-write-guard-created-{entry.entry_id}.json"
    hass.config_entries.async_update_entry(entry, options={CREATED: True})
    for key, path in (("marker", marker), ("ledger", ledger)):
        if missing in (key, "both"):
            path.unlink()
    with pytest.raises(t300_control_setup.ControlSetupError):
        await t300_control_setup.async_load_control_guard(hass, entry)
    assert marker.exists() == (missing == "ledger")
    assert ledger.exists() == (missing == "marker")


async def test_native_service_executes_one_fixed_h201_experiment(hass, setup_state):
    entry = setup_state.entry(enabled=False)
    setup_state.words.update({(3, 200 + i): word for i, word in enumerate(BASELINE)})
    hass.config_entries.async_update_entry(entry, options={CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    result = await hass.services.async_call(
        DOMAIN,
        "qualify_t300_clock_minute",
        {
            "config_entry_id": entry.entry_id,
            "expected_words": BASELINE,
            "target_minute": 22,
        },
        blocking=True,
        return_response=True,
    )
    assert result["status"] == "readback_verified"
    assert [call for call in runtime.unit.calls if call[0] == 6] == [(6, 201, 22)]
    assert runtime.commands.write_guard.pending is None
    observation = runtime.control_state["clock_observation"]
    actual = result["after_observations"][-1]["requests"][-1]
    assert observation["request_end_utc"] == actual["end_utc"]
    assert observation["request_end_monotonic_ns"] == actual["end_monotonic_ns"]
    assert observation["words"] == AFTER
    assert runtime.control_state["device_datetime"] is None


@pytest.mark.parametrize("reason", ["d04_only", "capture", "disabled_queue"])
async def test_native_action_gates_emit_no_clock_frame(hass, setup_state, reason):
    entry = setup_state.entry()
    setup_state.words.update({(3, 200 + i): word for i, word in enumerate(BASELINE)})
    if reason != "d04_only":
        hass.config_entries.async_update_entry(entry, options={D04: True, CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    if reason == "capture":
        await runtime.acquisition.start(60, [])
    if reason == "disabled_queue":
        await runtime.operation_lock.acquire()
        queued = asyncio.create_task(
            runtime.async_qualify_clock_minute(
                expected_words=BASELINE, target_minute=22
            )
        )
        await asyncio.sleep(0)
        with patch.object(hass.config_entries, "async_reload", new=AsyncMock()):
            hass.config_entries.async_update_entry(
                entry, options={D04: True, CLOCK: False}
            )
            runtime.operation_lock.release()
            with pytest.raises(CommandRejected):
                await queued
            await hass.async_block_till_done()
    else:
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "qualify_t300_clock_minute",
                {
                    "config_entry_id": entry.entry_id,
                    "expected_words": BASELINE,
                    "target_minute": 22,
                },
                blocking=True,
                return_response=True,
            )
    assert runtime.unit.writes == 0
    assert not any(call[0] == 6 for call in runtime.unit.calls)
    assert runtime.commands.write_guard.pending is None
    assert runtime.control_state["clock_observation"] is None


async def test_uncertain_native_outcome_clears_previous_clock_observation(
    hass, setup_state
):
    entry = setup_state.entry(enabled=False)
    setup_state.words.update({(3, 200 + i): word for i, word in enumerate(BASELINE)})
    hass.config_entries.async_update_entry(entry, options={CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_qualify_clock_minute(expected_words=BASELINE, target_minute=22)
    assert runtime.control_state["clock_observation"] is not None
    runtime.unit.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await runtime.async_qualify_clock_minute(expected_words=AFTER, target_minute=24)
    assert runtime.control_state["clock_words"] is None
    assert runtime.control_state["clock_observation"] is None
    assert runtime.control_state["device_datetime"] is None
    assert runtime.commands.write_guard.pending is not None
    assert runtime.unit.writes == 2


async def test_native_reconcile_service_uses_existing_reader_without_writer(
    hass, setup_state, tmp_path
):
    from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard

    entry = setup_state.entry(enabled=False)
    guard = T300WriteGuard(
        tmp_path / "synthetic-pending.jsonl",
        entry.entry_id,
        binding=command_guard_binding(entry),
    )
    await guard.initialize()
    operation_id = await guard.arm(minute_intent(BASELINE, 22).guard_intent())
    setup_state.words.update({(3, 200 + i): word for i, word in enumerate(AFTER)})
    setup_state.words[3, 39] = 0
    with patch.object(
        t300_control_setup, "async_load_control_guard", return_value=guard
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    initial_reads = len(runtime.unit.calls)
    result = await hass.services.async_call(
        DOMAIN,
        "reconcile_t300_clock_minute",
        {
            "config_entry_id": entry.entry_id,
            "expected_words": AFTER,
            "operation_id": operation_id,
        },
        blocking=True,
        return_response=True,
    )
    assert result["status"] == "explicitly_reconciled"
    assert not runtime.unit.strict
    assert len(setup_state.ports) == 1
    assert len(runtime.unit.calls) - initial_reads == 15
    assert runtime.unit.writes == 0
    assert guard.pending is None
    assert runtime.control_state["clock_words"] == AFTER
    assert not runtime.commands.policy.enabled
