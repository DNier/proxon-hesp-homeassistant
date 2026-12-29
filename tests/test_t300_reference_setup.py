"""Reference reading uses the real HA lifecycle with synthetic local owners only."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import CoreState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from modbus_connection import ModbusError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.proxon_hesp import t300, t300_control_setup
from custom_components.proxon_hesp.const import (
    CONF_PROFILE,
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_CONTROL_GUARD_CREATED,
    CONF_T300_CONTROL_SETTINGS,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_RECOVERY,
    CONF_T300_REFERENCE_RESET,
    CONF_T300_REFERENCE_STOPPED,
    DOMAIN,
    PROFILE_T300,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_STANDARD,
)
from custom_components.proxon_hesp.t300_connection import (
    async_update_t300_entry,
    command_guard_binding,
)
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from custom_components.proxon_hesp.t300_strict_port import (
    StrictPortError,
    StrictPortTimeoutError,
)
from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard
from tests.test_t300 import WORDS, FakeUnit
from tests.test_t300_read_recovery import Clock
from tests.test_t300_write_guard import INTENT

BASE = {
    CONF_PROFILE: PROFILE_T300,
    "host": "synthetic.test",
    "port": 4196,
    "unit_id": 20,
}
STRICT = "custom_components.proxon_hesp.t300_strict_port.T300StrictPort"
NATIVE = "custom_components.proxon_hesp.t300_connection.async_get_unit"
PREPARE = "custom_components.proxon_hesp.t300_control_setup.async_prepare_control_owner"
LOAD_GUARD = "custom_components.proxon_hesp.t300_control_setup.async_load_control_guard"


@pytest.fixture
async def reference_state(hass, monkeypatch):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    state = SimpleNamespace(
        entries=[],
        ports=[],
        fail_start=False,
        connect_error=None,
        fail_read=False,
        read_error=None,
        fail_at=None,
        fail_close=False,
        start_entered=asyncio.Event(),
        start_release=asyncio.Event(),
        hold_start=False,
        real_load_guard=t300_control_setup.async_load_control_guard,
    )
    state.start_release.set()
    words = {
        **WORDS,
        (3, 3): 430,
        (3, 9): 10,
        (3, 10): 0,
        (3, 25): 0,
        (4, 23): 430,
        (4, 59): 100,
        (4, 60): 20,
    }
    state.words = words

    class ReferencePort:
        cleanup_failed = callback_failed = False

        def __init__(
            self, config, *, reference_read_only=False, counter_snapshot_allowed=False
        ):
            assert counter_snapshot_allowed is True
            assert reference_read_only is True
            self.config = config
            self.reference_read_only = True
            self.connected = False
            self.calls = []
            self.disconnect_calls = 0
            state.ports.append(self)

        async def start(self):
            state.start_entered.set()
            if state.hold_start:
                await state.start_release.wait()
            if state.connect_error is not None:
                raise state.connect_error
            if state.fail_start:
                raise OSError("synthetic start failure")
            assert not any(p.connected for p in state.ports if p is not self)
            self.connected = True

        async def disconnect(self):
            self.disconnect_calls += 1
            self.connected = False
            if state.fail_close:
                raise OSError("synthetic close failure")

        async def _read(self, function, address, count):
            self.calls.append((function, address, count))
            await asyncio.sleep(0)
            if state.read_error is not None:
                raise state.read_error
            if state.fail_read or state.fail_at == (function, address):
                raise ModbusError("synthetic read failure")
            return [words[function, address + offset] for offset in range(count)]

        async def read_input_registers(self, address, count):
            return await self._read(4, address, count)

        async def read_holding_registers(self, address, count):
            return await self._read(3, address, count)

        async def write_register_once(self, *_args):
            raise AssertionError("reference setup dispatched a write")

    def entry(*, disabled=False, options=None):
        item = MockConfigEntry(
            domain=DOMAIN,
            title="Synthetic T300",
            unique_id="synthetic-reference-" + str(len(state.entries)),
            data=BASE,
            options={
                CONF_T300_LEGIONELLA_CONTROL: True,
                CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
                CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
                **(options or {}),
            },
            disabled_by=ConfigEntryDisabler.USER if disabled else None,
        )
        item.add_to_hass(hass)
        state.entries.append(item)
        return item

    state.entry = entry
    with (
        patch(STRICT, side_effect=ReferencePort) as strict,
        patch(NATIVE, side_effect=AssertionError("native reader requested")) as native,
        patch(PREPARE, side_effect=AssertionError("writer prepared")) as prepare,
        patch(LOAD_GUARD, return_value=None) as load_guard,
    ):
        state.strict, state.native = strict, native
        state.prepare, state.load_guard = prepare, load_guard
        yield state
        state.fail_close = False
        state.start_release.set()
        for item in state.entries:
            if item.state is ConfigEntryState.LOADED:
                await hass.config_entries.async_unload(item.entry_id)
        await hass.async_block_till_done()


async def test_disabled_options_select_reference_without_probe_reload_or_activation(
    hass,
):
    original = {
        CONF_T300_LEGIONELLA_CONTROL: True,
        CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        CONF_T300_CONTROL_GUARD_CREATED: True,
        "unrelated_option": "keep",
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="T300",
        unique_id="disabled-reference-options",
        data=BASE,
        options=original,
        disabled_by=ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)
    before = entry.entry_id, entry.unique_id, dict(entry.data), entry.disabled_by
    with (
        patch(
            "custom_components.proxon_hesp.t300_connection.async_probe_t300"
        ) as probe,
        patch(NATIVE) as native,
        patch(STRICT) as strict,
        patch.object(
            hass.config_entries, "async_reload", new_callable=AsyncMock
        ) as reload,
    ):
        form = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE}
        )
        assert result["step_id"] == "t300_read"
        field = next(
            k for k in result["data_schema"].schema if k == CONF_T300_CONTROL_SETTINGS
        )
        assert field.description["suggested_value"] == []
        review = await hass.config_entries.options.async_configure(form["flow_id"], {})
        assert review["step_id"] == "t300_controls"
        assert entry.options == original
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {"confirm": True}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        **original,
        CONF_T300_LEGIONELLA_CONTROL: False,
        CONF_T300_CLOCK_MINUTE_QUALIFICATION: False,
        CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
        CONF_T300_CONTROL_SETTINGS: [],
    }
    assert before == (
        entry.entry_id,
        entry.unique_id,
        dict(entry.data),
        entry.disabled_by,
    )
    assert entry.state is ConfigEntryState.NOT_LOADED
    probe.assert_not_called()
    native.assert_not_called()
    strict.assert_not_called()
    reload.assert_not_called()


async def test_reference_options_cannot_change_during_an_acquisition(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=BASE)
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(acquisition=SimpleNamespace(recording=True))
    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE}
    )
    assert result["step_id"] == "t300_read"
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["errors"] == {"base": "t300_acquisition_active"}
    assert entry.options == {}


async def test_reference_setup_ignores_saved_write_optins_and_owns_only_reader(
    hass, reference_state
):
    entry = reference_state.entry()
    original = dict(entry.options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    port = runtime.unit
    assert runtime.reference_read_only
    assert runtime.commands is None and runtime.control_capabilities == frozenset()
    assert runtime.control_owner is None
    assert entry.options == original
    assert port.config.timeout_seconds == 2.0
    assert port.config.message_spacing_seconds == 0.1
    assert port.calls == [(4, 81, 1), *REFERENCE_RANGES]
    await runtime.async_refresh()
    assert port.calls == [(4, 81, 1), *REFERENCE_RANGES, *REFERENCE_RANGES]
    reference_state.native.assert_not_called()
    reference_state.prepare.assert_not_called()
    reference_state.load_guard.assert_awaited_once_with(hass, entry)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(entities) == 26
    (gap,) = (
        e for e in entities if e.translation_key == "t300_settings_changed_after_gap"
    )
    assert gap.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(gap.entity_id) is None
    assert {item.domain for item in entities} == {"sensor", "binary_sensor"}
    assert len({item.device_id for item in entities}) == 1
    assert (
        len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1
    )


async def test_reference_readings_are_independent_and_follow_complete_polls(
    hass, reference_state
):
    entry = reference_state.entry()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    registry = er.async_get(hass)
    sensor = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.unique_id}_heat_rod_target"
    )
    flag = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{entry.unique_id}_legionella_configured"
    )
    standby = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.unique_id}_display_standby"
    )
    pv = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{entry.unique_id}_pv_priority_configured"
    )
    assert sensor and flag and standby and pv
    assert hass.states.get(standby).attributes["unit_of_measurement"] == "min"
    assert hass.states.get(standby).state == "10"
    assert hass.states.get(pv).state == "off"
    assert registry.async_get(sensor).entity_category == "diagnostic"
    assert hass.states.get(sensor).attributes["unit_of_measurement"] == "°C"
    assert runtime.commands is None
    assert runtime.unit.calls == [(4, 81, 1), *REFERENCE_RANGES]

    def states():
        return hass.states.get(sensor).state, hass.states.get(flag).state

    assert states() == ("43.0", "off")
    for d01, d04, expected in (
        (430, 1, ("43.0", "on")),
        (0xFFFF, 1, ("unavailable", "on")),
        (430, 0xFFFE, ("43.0", "unavailable")),
        (49, 2, ("unavailable", "unavailable")),
        (801, 0, ("unavailable", "off")),
        (435, 0, ("43.5", "off")),
    ):
        reference_state.words.update({(3, 3): d01, (3, 25): d04})
        runtime.unit.calls.clear()
        await runtime.async_refresh()
        assert runtime.unit.calls == list(REFERENCE_RANGES)
        assert runtime.data["target_temperature"] == 49.5
        assert states() == expected

    for d03, d05, expected in (
        (0, 1, ("unavailable", "on")),
        (10, 2, ("10", "unavailable")),
        (301, 0xFFFF, ("unavailable", "unavailable")),
        (0xFFFE, 0, ("unavailable", "off")),
        (1, 1, ("1", "on")),
        (300, 0, ("300", "off")),
    ):
        reference_state.words.update({(3, 9): d03, (3, 10): d05})
        runtime.unit.calls.clear()
        await runtime.async_refresh()
        assert runtime.unit.calls == list(REFERENCE_RANGES)
        assert (hass.states.get(standby).state, hass.states.get(pv).state) == expected
        assert states() == ("43.5", "off")

    # A transport failure invalidates the whole snapshot, including D01/D04.
    reference_state.fail_read = True
    await runtime.async_refresh()
    assert states() == ("unavailable", "unavailable")
    assert hass.states.get(standby).state == "unavailable"
    assert hass.states.get(pv).state == "unavailable"


async def test_reference_settings_recover_only_after_a_complete_poll(
    hass, reference_state
):
    entry = reference_state.entry()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    registry = er.async_get(hass)
    ids = [
        registry.async_get_entity_id(domain, DOMAIN, f"{entry.unique_id}_{key}")
        for domain, key in (
            ("sensor", "heat_rod_target"),
            ("sensor", "display_standby"),
            ("binary_sensor", "legionella_configured"),
            ("binary_sensor", "pv_priority_configured"),
        )
    ]

    def states():
        return [hass.states.get(entity_id).state for entity_id in ids]

    assert states() == ["43.0", "10", "off", "off"]
    # Block five fails after all four settings have arrived.
    reference_state.words.update({(3, 3): 440, (3, 9): 30, (3, 10): 1, (3, 25): 1})
    reference_state.fail_at = (4, 23)
    runtime.unit.calls.clear()
    await runtime.async_refresh()
    assert runtime.unit.calls == list(REFERENCE_RANGES[:5])
    assert states() == ["unavailable"] * 4

    reference_state.fail_at = None
    reference_state.words.update({(3, 3): 445, (3, 9): 20})
    runtime.unit.calls.clear()
    await runtime.async_refresh()
    assert runtime.unit.calls == list(REFERENCE_RANGES)
    assert states() == ["44.5", "20", "on", "on"]
    assert runtime.commands is None


@pytest.mark.parametrize(
    "error",
    [
        StrictPortTimeoutError(),
        StrictPortError("connection_error"),
        StrictPortError("connection_not_open"),
    ],
)
async def test_gateway_failure_before_first_read_recovers_via_ha(
    hass, reference_state, error
):
    entry = reference_state.entry()
    original = dict(entry.options)
    reference_state.connect_error = error
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.options == original
    (first,) = reference_state.ports
    assert first.calls == [] and first.disconnect_calls == 1

    reference_state.connect_error = None
    async_fire_time_changed(hass, datetime.now(UTC) + timedelta(seconds=30))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert len(reference_state.ports) == 2
    assert entry.runtime_data.unit.calls == [(4, 81, 1), *REFERENCE_RANGES]
    reference_state.prepare.assert_not_called()


@pytest.mark.parametrize(
    "failure", ["start", "connect_and_close", "read", "read_and_close"]
)
async def test_reference_setup_failure_is_terminal_and_releases_port(
    hass, reference_state, failure
):
    entry = reference_state.entry()
    reference_state.fail_start = failure == "start"
    if failure == "connect_and_close":
        reference_state.connect_error = StrictPortTimeoutError()
    reference_state.fail_read = failure.startswith("read")
    reference_state.fail_close = failure.endswith("_and_close")
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(reference_state.ports) == 1
    assert entry.options[CONF_T300_REFERENCE_STOPPED] is True
    assert reference_state.ports[0].connected is False
    assert reference_state.ports[0].disconnect_calls >= 1
    assert reference_state.ports[0].calls == (
        [(4, 81, 1)] if failure.startswith("read") else []
    )
    assert reference_state.prepare.call_count == 0


@pytest.mark.parametrize("strategy", [T300_READ_STANDARD, T300_READ_ESPHOME_REFERENCE])
@pytest.mark.parametrize("marker", [True, 1, None, "true"])
async def test_stored_stop_or_invalid_marker_blocks_all_setup_before_io(
    hass, reference_state, strategy, marker
):
    entry = reference_state.entry(
        options={CONF_T300_READ_STRATEGY: strategy, CONF_T300_REFERENCE_STOPPED: marker}
    )
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.options[CONF_T300_REFERENCE_STOPPED] is marker
    reference_state.load_guard.assert_not_called()
    reference_state.strict.assert_not_called()
    reference_state.native.assert_not_called()
    reference_state.prepare.assert_not_called()


async def test_disabled_reset_is_explicit_has_no_io_and_retains_all_other_options(hass):
    original = {
        CONF_T300_READ_STRATEGY: T300_READ_STANDARD,
        CONF_T300_REFERENCE_STOPPED: True,
        CONF_T300_LEGIONELLA_CONTROL: True,
        CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        CONF_T300_CONTROL_GUARD_CREATED: True,
        "unrelated_option": "keep",
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="disabled-reset",
        data=BASE,
        options=original,
        disabled_by=ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)
    with (
        patch(NATIVE) as native,
        patch(STRICT) as strict,
        patch(PREPARE) as prepare,
        patch(LOAD_GUARD) as load_guard,
        patch.object(
            hass.config_entries, "async_reload", new_callable=AsyncMock
        ) as reload,
    ):
        form = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_T300_REFERENCE_RESET: True}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {**original, CONF_T300_REFERENCE_STOPPED: False}
    assert CONF_T300_REFERENCE_RESET not in entry.options
    assert entry.disabled_by is ConfigEntryDisabler.USER
    assert entry.state is ConfigEntryState.NOT_LOADED
    for action in (native, strict, prepare, load_guard, reload):
        action.assert_not_called()


@pytest.mark.parametrize("disabled,stopped", [(False, True), (True, False)])
async def test_reset_requires_a_disabled_entry_with_a_stored_stop(
    hass, disabled, stopped
):
    original = {CONF_T300_REFERENCE_STOPPED: stopped}
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=BASE,
        options=original,
        disabled_by=ConfigEntryDisabler.USER if disabled else None,
    )
    entry.add_to_hass(hass)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert CONF_T300_REFERENCE_RESET not in form["data_schema"].schema
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_T300_REFERENCE_RESET: True}
        )
    assert entry.options == original


async def test_stopped_reference_is_not_revived_by_options_reload_or_setup_retry(
    hass, reference_state
):
    entry = reference_state.entry()
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    reference_state.fail_read = True
    with patch.object(
        hass.config_entries, "async_reload", new_callable=AsyncMock
    ) as reload:
        for _ in range(3):
            await runtime.async_refresh()
        await hass.async_block_till_done()
        assert runtime.reference_stopped
        assert entry.options[CONF_T300_REFERENCE_STOPPED] is True
        calls = list(runtime.unit.calls)
        hass.config_entries.async_update_entry(
            entry,
            options={**entry.options, CONF_T300_READ_STRATEGY: T300_READ_STANDARD},
        )
        await hass.async_block_till_done()
        reload.assert_not_called()
        assert entry.runtime_data is runtime
        assert runtime.unit.calls == calls
    reference_state.fail_read = False
    # A new owner (including one after a Core restart) receives the saved
    # marker and cannot pass setup merely because the strategy was edited.
    assert not await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(reference_state.ports) == 1
    assert reference_state.load_guard.await_count == 1
    assert entry.options[CONF_T300_REFERENCE_STOPPED] is True


@pytest.mark.parametrize("during", ["connect", "first_poll", "close_error", "callback"])
async def test_shutdown_during_setup_requires_a_clean_close(
    hass, reference_state, monkeypatch, during
):
    entry = reference_state.entry()
    before = dict(entry.options)
    previous = hass.state
    reference_state.hold_start = True
    reference_state.start_release.clear()
    task = asyncio.create_task(hass.config_entries.async_setup(entry.entry_id))
    try:
        await asyncio.wait_for(reference_state.start_entered.wait(), 1)
        (port,) = reference_state.ports
        if during == "first_poll":
            read = port.read_input_registers

            async def stop_after_version(address, count):
                result = await read(address, count)
                hass.set_state(CoreState.stopping)
                return result

            monkeypatch.setattr(port, "read_input_registers", stop_after_version)
        else:
            hass.set_state(CoreState.stopping)
        reference_state.fail_close = during == "close_error"
        if during == "callback":
            close = port.disconnect

            async def fail_callback():
                await close()
                port.callback_failed = True

            monkeypatch.setattr(port, "disconnect", fail_callback)
        reference_state.start_release.set()
        assert not await task
        assert not port.connected
        assert port.calls == ([(4, 81, 1)] if during == "first_poll" else [])
        if during in {"close_error", "callback"}:
            assert entry.options[CONF_T300_REFERENCE_STOPPED] is True
        else:
            assert entry.options == before
    finally:
        hass.set_state(previous)
        reference_state.start_release.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("change", ["strategy", "endpoint"])
async def test_reference_rechecks_configuration_after_awaited_start(
    hass, reference_state, change
):
    entry = reference_state.entry()
    reference_state.hold_start = True
    reference_state.start_release.clear()
    task = asyncio.create_task(hass.config_entries.async_setup(entry.entry_id))
    await asyncio.wait_for(reference_state.start_entered.wait(), 1)
    if change == "strategy":
        hass.config_entries.async_update_entry(
            entry,
            options={**entry.options, CONF_T300_READ_STRATEGY: T300_READ_STANDARD},
        )
    else:
        hass.config_entries.async_update_entry(entry, data={**entry.data, "port": 4197})
    reference_state.start_release.set()
    assert not await task
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert reference_state.ports[0].calls == []
    assert reference_state.ports[0].connected is False


async def test_existing_pending_history_is_retained_without_a_command_owner(
    hass, reference_state
):
    entry = reference_state.entry()
    binding = command_guard_binding(entry)
    ledger = Path(hass.config.path(DOMAIN, f"t300-writes-{entry.entry_id}.jsonl"))
    marker = Path(
        hass.config.path(DOMAIN, f"t300-write-guard-created-{entry.entry_id}.json")
    )
    guard = T300WriteGuard(
        ledger, entry.entry_id, binding=binding, executor=hass.async_add_executor_job
    )
    await guard.initialize()
    token = await guard.arm(INTENT)
    await hass.async_add_executor_job(
        t300_control_setup._create_marker,
        marker,
        {
            "format": 1,
            "entry_id": entry.entry_id,
            "binding": binding,
            "guard_created": True,
        },
    )
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_T300_CONTROL_GUARD_CREATED: True}
    )
    before = await asyncio.to_thread(lambda: (ledger.read_bytes(), marker.read_bytes()))
    with patch(LOAD_GUARD, side_effect=reference_state.real_load_guard):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.commands is None
    assert entry.runtime_data.reference_guard.pending["operation_id"] == token
    after = await asyncio.to_thread(lambda: (ledger.read_bytes(), marker.read_bytes()))
    assert after == before


async def test_unknown_strategy_never_constructs_a_transport(hass, reference_state):
    entry = reference_state.entry(options={CONF_T300_READ_STRATEGY: "unknown"})
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    reference_state.load_guard.assert_not_called()
    reference_state.strict.assert_not_called()
    reference_state.native.assert_not_called()
    reference_state.prepare.assert_not_called()


async def test_missing_marked_guard_stops_before_connecting(hass, reference_state):
    entry = reference_state.entry(options={CONF_T300_CONTROL_GUARD_CREATED: True})
    with patch(LOAD_GUARD, side_effect=reference_state.real_load_guard):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.options[CONF_T300_CONTROL_GUARD_CREATED] is True
    reference_state.strict.assert_not_called()
    reference_state.native.assert_not_called()
    reference_state.prepare.assert_not_called()


async def test_strategy_roundtrip_keeps_entities_device_and_user_metadata(
    hass, reference_state
):
    class StandardUnit(FakeUnit):
        def __init__(self):
            super().__init__()
            self.connected = True

        def require_timeout(self, _seconds):
            pass

        def set_message_spacing(self, _seconds):
            pass

        async def disconnect(self):
            self.connected = False

    entry = reference_state.entry(
        options={
            CONF_T300_READ_STRATEGY: T300_READ_STANDARD,
            CONF_T300_LEGIONELLA_CONTROL: False,
            CONF_T300_CLOCK_MINUTE_QUALIFICATION: False,
        }
    )
    registry = er.async_get(hass)

    def metadata():
        return {
            item.unique_id: (
                item.id,
                item.entity_id,
                item.device_id,
                item.name,
                item.icon,
                item.disabled_by,
                item.hidden_by,
            )
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        }

    async def no_writer(_hass, _entry, policy):
        assert not policy.enabled
        return None

    with (
        patch(NATIVE, side_effect=lambda *_args: StandardUnit()),
        patch(PREPARE, side_effect=no_writer),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        original_entry_id, original_unique_id = entry.entry_id, entry.unique_id
        tank = next(
            item
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
            if item.unique_id.endswith("_tank_middle")
        )
        registry.async_update_entity(tank.entity_id, name="User tank", icon="mdi:water")
        before = metadata()
        hass.config_entries.async_update_entry(
            entry,
            options={
                **entry.options,
                CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
            },
        )
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert entry.runtime_data.reference_read_only
        reference = metadata()
        assert before.items() <= reference.items()
        extra = reference.keys() - before.keys()
        assert extra == {
            f"{entry.unique_id}_heat_rod_target",
            f"{entry.unique_id}_display_standby",
            f"{entry.unique_id}_pv_priority_configured",
            f"{entry.unique_id}_legionella_configured",
            f"{entry.unique_id}_settings_changed_after_gap",
            f"{entry.unique_id}_clock_observed_local",
            f"{entry.unique_id}_clock_difference_at_check",
            f"{entry.unique_id}_clock_check_status",
        }
        hass.config_entries.async_update_entry(
            entry,
            options={**entry.options, CONF_T300_READ_STRATEGY: T300_READ_STANDARD},
        )
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert not entry.runtime_data.reference_read_only
        assert metadata() == reference
        for unique_id in extra:
            entity_id = reference[unique_id][1]
            state = hass.states.get(entity_id)
            assert state is None or state.state == "unavailable"
        reference_state.words.update({(3, 9): 12, (3, 25): 1})
        hass.config_entries.async_update_entry(
            entry,
            options={
                **entry.options,
                CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
            },
        )
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert entry.runtime_data.reference_read_only
        assert metadata() == reference
        standby_id = reference[f"{entry.unique_id}_display_standby"][1]
        d04_id = reference[f"{entry.unique_id}_legionella_configured"][1]
        assert hass.states.get(standby_id).state == "12"
        assert hass.states.get(d04_id).state == "on"
        assert (
            entry.entry_id == original_entry_id
            and entry.unique_id == original_unique_id
        )
        assert (
            len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id))
            == 1
        )


@pytest.mark.parametrize(
    "state", [ConfigEntryState.NOT_LOADED, ConfigEntryState.UNLOAD_IN_PROGRESS]
)
async def test_stale_update_listener_never_reloads_an_unloaded_entry(hass, state):
    entry = MockConfigEntry(domain=DOMAIN, data=BASE)
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(closing=False, commands=None)
    entry._async_set_state(hass, state, None)
    with patch.object(
        hass.config_entries, "async_reload", new_callable=AsyncMock
    ) as reload:
        await async_update_t300_entry(hass, entry)
    reload.assert_not_called()
    assert entry.runtime_data.closing is False


async def test_disabled_update_listener_never_touches_a_still_loaded_runtime(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, data=BASE, disabled_by=ConfigEntryDisabler.USER
    )
    entry.add_to_hass(hass)
    runtime = SimpleNamespace(closing=False, commands=Mock())
    entry.runtime_data = runtime
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    with patch.object(
        hass.config_entries, "async_reload", new_callable=AsyncMock
    ) as reload:
        await async_update_t300_entry(hass, entry)
    reload.assert_not_called()
    runtime.commands.close.assert_not_called()
    assert runtime.closing is False
    entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)


@pytest.mark.parametrize("opted_in", [False, True])
async def test_first_register_timeout_retry_is_opt_in(hass, reference_state, opted_in):
    entry = reference_state.entry(options={CONF_T300_REFERENCE_RECOVERY: opted_in})
    reference_state.read_error = StrictPortTimeoutError()
    assert not await hass.config_entries.async_setup(entry.entry_id)
    (first,) = reference_state.ports
    assert first.calls == [(4, 81, 1)] and not first.connected
    if not opted_in:
        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert entry.options[CONF_T300_REFERENCE_STOPPED] is True
        return
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert CONF_T300_REFERENCE_STOPPED not in entry.options
    reference_state.read_error = None
    async_fire_time_changed(hass, datetime.now(UTC) + timedelta(seconds=30))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.unit.calls == [(4, 81, 1), *REFERENCE_RANGES]
    reference_state.prepare.assert_not_called()


async def test_retry_option_does_not_clear_saved_stop_or_enable_entry(
    hass, reference_state
):
    entry = reference_state.entry(
        options={CONF_T300_REFERENCE_STOPPED: True}, disabled=True
    )
    form = await hass.config_entries.options.async_init(entry.entry_id)
    saved = dict(entry.options)
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["errors"] == {"base": "t300_reference_stopped"}
    mixed = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {CONF_T300_READ_STRATEGY: T300_READ_STANDARD, CONF_T300_REFERENCE_RESET: True},
    )
    assert mixed["errors"] == {"base": "t300_reference_reset_requires_disabled"}
    for hidden in (CONF_T300_REFERENCE_RECOVERY, CONF_T300_CONTROL_SETTINGS):
        with pytest.raises(InvalidData):
            await hass.config_entries.options.async_configure(
                form["flow_id"], {hidden: True}
            )
    assert entry.options == saved
    assert entry.options[CONF_T300_REFERENCE_STOPPED] is True
    assert entry.disabled_by is ConfigEntryDisabler.USER
    reference_state.strict.assert_not_called()


async def test_tank_sensors_resume_after_ninety_minute_outage(
    hass, reference_state, monkeypatch
):
    entry = reference_state.entry(options={CONF_T300_REFERENCE_RECOVERY: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    clock = Clock()
    monkeypatch.setattr(runtime._read_recovery, "_clock", clock)
    sensors = [
        er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{entry.unique_id}_{key}"
        )
        for key in ("tank_middle", "tank_bottom")
    ]
    reference_state.read_error = StrictPortTimeoutError()
    elapsed = 0
    while elapsed < 90 * 60:
        await runtime.async_refresh()
        assert all(hass.states.get(key).state == "unavailable" for key in sensors)
        assert not runtime.reference_stopped
        delay = runtime.last_exception.retry_after
        assert 30 <= delay <= 300
        elapsed += delay
        clock.advance(delay)
        reference_state.read_error = StrictPortError("connection_not_open")

    diagnostics = runtime.read_diagnostics["reference"]
    gap = diagnostics["current_read_gap"]
    assert gap["first_failure"]["code"] == "timeout"
    assert gap["first_failure"]["poll_id"] == 2
    assert gap["failed_cycles"] == diagnostics["stop_rule"]["failed_cycles_total"] > 8
    assert gap["before"]["words"] == [100, 20]
    assert diagnostics["counter_59_60_seconds"] is None
    reference_state.read_error = None
    reference_state.words.update({(4, 14): 1501, (4, 13): 1374, (4, 59): 9})
    await runtime.async_refresh()
    assert elapsed < 95 * 60
    assert [hass.states.get(key).state for key in sensors] == ["50.1", "37.4"]
    assert entry.runtime_data is runtime
    assert runtime.read_diagnostics["recovery"]["recovery_count"] == 1
    diagnostics = runtime.read_diagnostics["reference"]
    assert diagnostics["current_read_gap"] is None
    completed = diagnostics["last_completed_read_gap"]
    assert completed["first_failure"] == gap["first_failure"]
    assert completed["after"]["words"] == [9, 20]
    assert completed["counter_delta_seconds"] == -91
    assert runtime.commands is None
