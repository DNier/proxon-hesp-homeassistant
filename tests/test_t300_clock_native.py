"""Native D06 migration using synthetic owners and local guards."""

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceNotFound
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
)
from custom_components.proxon_hesp.t300_commands import (
    WritePolicy,
)
from custom_components.proxon_hesp.t300_connection import command_guard_binding
from custom_components.proxon_hesp.t300_services import async_register_t300_services
from tests import test_t300_optin_setup as optin_fixture_module
from tests.test_diagnostic_options import SETTINGS, suggestion
from tests.test_t300 import FakeUnit
from tests.test_t300_clock_qualification import seed_clock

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
            f"2026-12-06T10:00:{i:02d}+00:00",
            f"2026-12-06T10:00:{i + 1:02d}+00:00",
            (100 + i) * 1_000_000_000,
            (101 + i) * 1_000_000_000,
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
    status: str = "explicitly_reconciled"
    capability: str = "clock_minute_qualification"
    address: int = 201
    requested_raw: int = 22
    before_words: tuple = tuple(BASELINE)
    after_words: tuple = tuple(AFTER)
    write_attempted: bool = False
    acknowledged: bool = False
    error_code: str | None = None
    operation_id: str = TOKEN
    after_observations: tuple = (OBSERVATION,)


async def test_clock_option_is_separate_default_off_and_preserves_history(hass):
    original = {CREATED: True, "retained": "metadata"}
    entry = make_entry(hass, original)
    flow = hass.config_entries.options
    initial = await flow.async_init(entry.entry_id)
    assert initial["type"] is FlowResultType.FORM
    assert initial["step_id"] == "t300"
    assert initial["data_schema"]({}) == {}
    result = await flow.async_configure(initial["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == original
    assert D04 not in entry.options and CLOCK not in entry.options


@pytest.mark.parametrize("recording", [False, True])
async def test_old_clock_permission_hidden_when_revoking_d04(hass, recording):
    original = {CLOCK: True, D04: True, CREATED: True}
    entry = make_entry(hass, original)
    entry.runtime_data = SimpleNamespace(
        acquisition=SimpleNamespace(recording=recording)
    )
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    fid = form["flow_id"]
    assert CLOCK not in form["data_schema"].schema
    assert suggestion(form, SETTINGS) == ["legionella_config"]
    review = await flow.async_configure(fid, {SETTINGS: []})
    assert review["step_id"] == "t300_controls"
    assert entry.options == original
    confirm = {"confirm": True}
    result = await flow.async_configure(fid, confirm)
    if recording:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "t300_acquisition_active"}
        assert entry.options == original
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options == {**original, D04: False}


async def test_legacy_clock_only_starts_native_reader_no_writer_or_new_journal(
    hass, setup_state
):
    entry = setup_state.entry(enabled=False)
    hass.config_entries.async_update_entry(entry, options={CLOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert not runtime.control_capabilities and runtime.commands is None
    assert len(setup_state.ports) == 1 and not runtime.unit.strict
    assert entry.options == {CLOCK: True}
    assert not hasattr(runtime, "async_qualify_clock_minute")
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
    assert runtime.control_capabilities == {"legionella_config"}
    assert runtime._control_owner_current()
    with patch.object(hass.config_entries, "async_reload", new=AsyncMock()):
        hass.config_entries.async_update_entry(
            entry, options={D04: True, CLOCK: True, revoked: False}
        )
        assert not runtime._control_owner_current()
        assert runtime.unit.writes == 0
        await hass.async_block_till_done()


@pytest.mark.parametrize("d04", [True, False])
@pytest.mark.parametrize("old_clock", [True, False])
async def test_retired_action_not_registered_no_io_even_with_old_flags(
    hass, setup_state, d04, old_clock
):
    entry = setup_state.entry(enabled=False)
    hass.config_entries.async_update_entry(entry, options={D04: d04, CLOCK: old_clock})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    before = list(runtime.unit.calls)
    assert not hass.services.has_service(DOMAIN, "qualify_t300_clock_minute")
    assert hass.services.has_service(DOMAIN, "reconcile_t300_clock_minute")
    assert hass.services.has_service(DOMAIN, "read_t300_clock")
    with pytest.raises(ServiceNotFound):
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
    assert runtime.unit.calls == before and runtime.unit.writes == 0
    assert not hasattr(runtime.commands, "qualify_clock_minute")


@pytest.mark.parametrize(
    "words",
    [BASELINE[:-1], BASELINE + [0], [True, *BASELINE[1:]], [0.0, *BASELINE[1:]]],
)
async def test_service_rejects_malformed_words_before_runtime(hass, words):
    async_register_t300_services(hass)
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "reconcile_t300_clock_minute",
            {
                "config_entry_id": "missing",
                "expected_words": words,
                "operation_id": TOKEN,
            },
            blocking=True,
            return_response=True,
        )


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
        == 114_000_000_000
    )
    assert (
        coordinator.control_state["clock_observation"]["request_end_utc"]
        == "2026-12-06T10:00:14+00:00"
    )


async def test_repeated_utc_interval_cannot_confirm_matching_clock_words(hass):
    coordinator = t300.T300Coordinator(hass, make_entry(hass), FakeUnit())
    requests = tuple(
        ClockReadBracket(
            200 + i % 7,
            AFTER[i % 7],
            "2026-12-06T10:00:00+00:00",
            "2026-12-06T10:00:01+00:00",
            100 + i,
            101 + i,
        )
        for i in range(14)
    )
    observation = CalendarObservation(tuple(AFTER), requests)
    coordinator._control_result(Result(after_observations=(observation,)))
    assert coordinator.control_state["clock_words"] is None
    assert coordinator.control_state["clock_observation"] is None


async def test_disabled_native_reader_can_reconcile_clock_with_f17_off(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = make_entry(hass, {D04: True})
    owner = await t300_control_setup.async_prepare_control_owner(
        hass, entry, WritePolicy(True, frozenset({"legionella_config"}))
    )
    token = await seed_clock(owner.guard, BASELINE)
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
    operation_id = await seed_clock(guard, BASELINE)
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
