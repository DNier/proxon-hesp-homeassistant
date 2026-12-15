"""Native T300 controls use HA registries and only explicit runtime actions."""

import asyncio
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    MockPlatform,
    mock_integration,
    mock_platform,
)

from custom_components.proxon_hesp import config_flow
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandResult,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_controls import (
    T300DeviceDateTime,
    T300LegionellaSwitch,
    T300TargetTemperatureNumber,
    async_setup_t300_datetimes,
    async_setup_t300_numbers,
    async_setup_t300_switches,
)
from custom_components.proxon_hesp.t300_write_plan import WriteRange

CAPS = frozenset({"legionella_config", "target_temperature"})
ALL_CAPS = CAPS | {"device_datetime"}
LIMITS = WriteRange(20, 65, 0.1, "synthetic-test-approval")
STAMP = datetime(2026, 1, 15, 12, 34, tzinfo=UTC)
SETUPS = {
    "switch": async_setup_t300_switches,
    "number": async_setup_t300_numbers,
    "datetime": async_setup_t300_datetimes,
}


def runtime(hass, entry):
    coordinator = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), name="T300 controls", config_entry=entry
    )
    coordinator.control_capabilities = CAPS
    coordinator.control_state = {"legionella_config": False, "device_datetime": STAMP}
    coordinator.closing = False
    port = SimpleNamespace(
        single_frame_writes_verified=True, write_register_once=AsyncMock()
    )
    coordinator.commands = T300Commands(
        port,
        asyncio.Lock(),
        WritePolicy(True, CAPS, LIMITS),
        write_guard=SimpleNamespace(ready=True, pending=None),
    )
    coordinator.async_set_legionella = AsyncMock()
    coordinator.async_set_target_temperature = AsyncMock()
    coordinator.async_set_device_datetime = AsyncMock()
    coordinator.async_set_updated_data(
        {"software": "0038", "modbus_write_enabled": True, "target_temperature": 48.5}
    )
    entry.runtime_data = coordinator
    return coordinator


@pytest.fixture
def entry_runtime(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="T300",
        unique_id="stable-t300",
        version=config_flow.ProxonConfigFlow.VERSION,
    )
    entry.add_to_hass(hass)
    return entry, runtime(hass, entry)


@pytest.fixture
async def configured_controls(hass, entry_runtime):
    entry, coordinator = entry_runtime

    async def setup(hass, config_entry):
        config_entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(config_entry, list(SETUPS))
        return True

    async def unload(hass, config_entry):
        return await hass.config_entries.async_unload_platforms(
            config_entry, list(SETUPS)
        )

    mock_integration(
        hass,
        MockModule(DOMAIN, async_setup_entry=setup, async_unload_entry=unload),
        built_in=False,
    )
    for domain, setup_function in SETUPS.items():
        mock_platform(
            hass,
            f"{DOMAIN}.{domain}",
            MockPlatform(async_setup_entry=setup_function),
            built_in=False,
        )
    mock_platform(hass, f"{DOMAIN}.config_flow", config_flow, built_in=False)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entities = {
        item.domain: item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    yield entry, coordinator, entities
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_real_framework_only_adds_approved_controls_to_existing_device(
    hass, configured_controls
):
    entry, coordinator, entities = configured_controls
    assert set(entities) == {"switch", "number"}  # Clock remains unverified.
    assert hass.states.is_state(entities["switch"].entity_id, "off")
    assert hass.states.is_state(entities["number"].entity_id, "48.5")
    devices = dr.async_get(hass)
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 1
    device = devices.async_get(entities["switch"].device_id)
    assert device.id == entities["number"].device_id
    assert device.identifiers == {(DOMAIN, entry.unique_id)}
    assert device.model == "PROXON T300"
    assert device.manufacturer == "Zimmermann"
    assert device.sw_version == "0038"
    for entity in entities.values():
        assert entity.entity_category is EntityCategory.CONFIG
        key = "legionella_config" if entity.domain == "switch" else "target_temperature"
        assert entity.unique_id == f"{entry.unique_id}_{key}"
        assert entity.disabled_by is None
    coordinator.commands.port.write_register_once.assert_not_called()


async def test_services_delegate_without_optimistic_state_changes(
    hass, configured_controls
):
    _, coordinator, entities = configured_controls
    switch_id, number_id = entities["switch"].entity_id, entities["number"].entity_id
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch_id}, blocking=True
    )
    coordinator.async_set_legionella.assert_awaited_once_with(True)
    assert hass.states.is_state(switch_id, "off")
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch_id}, blocking=True
    )
    assert coordinator.async_set_legionella.await_args.args == (False,)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": number_id, "value": 53.2}, blocking=True
    )
    coordinator.async_set_target_temperature.assert_awaited_once_with(53.2)
    assert hass.states.is_state(number_id, "48.5")
    coordinator.control_state["legionella_config"] = True
    coordinator.async_set_updated_data({**coordinator.data, "target_temperature": 53.2})
    await hass.async_block_till_done()
    assert hass.states.is_state(switch_id, "on")
    assert hass.states.is_state(number_id, "53.2")


async def test_native_celsius_is_converted_by_home_assistant(hass, entry_runtime):
    entry, coordinator = entry_runtime
    hass.config.units = US_CUSTOMARY_SYSTEM
    number = T300TargetTemperatureNumber(entry)
    number.hass = hass
    assert number.native_unit_of_measurement == "°C"
    assert number.unit_of_measurement == "°F"
    assert number.min_value == 68
    assert number.max_value == 149
    # Use HA's own service wrapper rather than implementing a second converter.
    from homeassistant.components.number import async_set_value
    from homeassistant.core import ServiceCall

    await async_set_value(
        number, ServiceCall(hass, "number", "set_value", {"value": 127.4})
    )
    coordinator.async_set_target_temperature.assert_awaited_once_with(53.0)


async def test_registry_user_metadata_and_entity_ids_survive_reload(
    hass, configured_controls
):
    entry, _, entities = configured_controls
    registry = er.async_get(hass)
    original = entities["switch"]
    registry.async_update_entity(
        original.entity_id,
        new_entity_id="switch.user_d04",
        name="User D04",
        icon="mdi:water",
    )
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    restored = registry.async_get_entity_id("switch", DOMAIN, original.unique_id)
    assert restored == "switch.user_d04"
    assert registry.async_get(restored).name == "User D04"
    assert registry.async_get(restored).icon == "mdi:water"


@pytest.mark.parametrize("value", [None, 0, 1, "off", "false"])
async def test_unknown_d04_is_never_an_off_state(hass, entry_runtime, value):
    entry, coordinator = entry_runtime
    coordinator.control_state["legionella_config"] = value
    entity = T300LegionellaSwitch(entry)
    assert entity.is_on is None
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_turn_on()
    coordinator.async_set_legionella.assert_not_called()


@pytest.mark.parametrize("value", [None, True, "48.5", float("nan"), float("inf")])
async def test_unknown_target_is_never_zero(hass, entry_runtime, value):
    entry, coordinator = entry_runtime
    coordinator.data["target_temperature"] = value
    entity = T300TargetTemperatureNumber(entry)
    assert entity.native_value is None
    assert not entity.available


@pytest.mark.parametrize(
    "gate",
    [
        "online",
        "closing",
        "policy",
        "allowed",
        "capability",
        "inhibited",
        "proof",
        "proof_truthy",
        "writer",
        "firmware",
        "f17",
        "f17_truthy",
        "commands",
    ],
)
async def test_every_gate_is_rechecked_before_service_delegation(
    hass, entry_runtime, gate
):
    entry, coordinator = entry_runtime
    entity = T300LegionellaSwitch(entry)
    assert entity.available
    if gate == "online":
        coordinator.async_set_update_error(UpdateFailed("synthetic"))
    elif gate == "closing":
        coordinator.closing = True
    elif gate == "policy":
        coordinator.commands.policy = WritePolicy(False, CAPS, LIMITS)
    elif gate == "allowed":
        coordinator.commands.policy = WritePolicy(True, frozenset(), LIMITS)
    elif gate == "capability":
        coordinator.control_capabilities = frozenset()
    elif gate == "inhibited":
        coordinator.commands._unconfirmed = object()
    elif gate in ("proof", "proof_truthy"):
        coordinator.commands.port.single_frame_writes_verified = (
            1 if gate == "proof_truthy" else False
        )
    elif gate == "writer":
        coordinator.commands.port.write_register_once = None
    elif gate == "firmware":
        coordinator.data["software"] = "0039"
    elif gate in ("f17", "f17_truthy"):
        coordinator.data["modbus_write_enabled"] = 1 if gate == "f17_truthy" else False
    else:
        coordinator.commands = None
    assert not entity.available
    with pytest.raises(ServiceValidationError) as error:
        await entity.async_turn_on()
    assert error.value.translation_key == "t300_control_unavailable"
    coordinator.async_set_legionella.assert_not_called()


async def test_number_needs_explicit_range_and_updates_bounds_on_policy_change(
    hass, entry_runtime
):
    entry, coordinator = entry_runtime
    entity = T300TargetTemperatureNumber(entry)
    assert (entity.native_min_value, entity.native_max_value, entity.native_step) == (
        20,
        65,
        0.1,
    )
    coordinator.commands.policy = WritePolicy(
        True, CAPS, WriteRange(25, 55, 0.5, "new-approval")
    )
    assert (entity.native_min_value, entity.native_max_value, entity.native_step) == (
        25,
        55,
        0.5,
    )
    coordinator.commands.policy = WritePolicy(True, CAPS)
    assert not entity.available
    added = []
    await async_setup_t300_numbers(hass, entry, added.extend)
    assert added == []
    with pytest.raises(ValueError, match="missing_explicit_write_range"):
        T300TargetTemperatureNumber(entry)


@pytest.mark.parametrize("value", [True, "50", float("nan"), 19.9, 65.1, 50.05])
async def test_invalid_number_inputs_never_reach_runtime(hass, entry_runtime, value):
    entry, coordinator = entry_runtime
    with pytest.raises(ServiceValidationError):
        await T300TargetTemperatureNumber(entry).async_set_native_value(value)
    coordinator.async_set_target_temperature.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        ValueError("private raw response"),
        RuntimeError("private endpoint"),
        HomeAssistantError("private path"),
    ],
)
async def test_errors_are_safe_ha_errors_without_private_messages(
    hass, entry_runtime, error
):
    entry, coordinator = entry_runtime
    coordinator.async_set_legionella.side_effect = error
    with pytest.raises(HomeAssistantError) as caught:
        await T300LegionellaSwitch(entry).async_turn_on()
    assert "private" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert coordinator.control_state["legionella_config"] is False


async def test_datetime_is_absent_by_default_and_requires_aware_values(
    hass, entry_runtime
):
    entry, coordinator = entry_runtime
    added = []
    await async_setup_t300_datetimes(hass, entry, added.extend)
    assert added == []
    entity = T300DeviceDateTime(entry)
    assert entity.native_value == STAMP
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_set_value(STAMP)
    coordinator.async_set_device_datetime.assert_not_called()
    # Future explicit procedure approval is simulated only at the UI boundary.
    coordinator.control_capabilities = ALL_CAPS
    coordinator.commands = SimpleNamespace(
        policy=SimpleNamespace(enabled=True, allowed_capabilities=ALL_CAPS),
        inhibited=False,
        port=SimpleNamespace(
            single_frame_writes_verified=True, write_register_once=AsyncMock()
        ),
    )
    assert entity.available
    await entity.async_set_value(STAMP)
    coordinator.async_set_device_datetime.assert_awaited_once_with(STAMP)
    assert entity.native_value == STAMP
    with pytest.raises(ServiceValidationError):
        await entity.async_set_value(STAMP.replace(tzinfo=None))
    coordinator.control_state["device_datetime"] = STAMP.replace(tzinfo=None)
    assert entity.native_value is None
    assert not entity.available


async def test_explicit_future_clock_capability_uses_native_ha_platform(
    hass, configured_controls
):
    entry, coordinator, _ = configured_controls
    # This stub approves a future procedure only for exercising the HA boundary.
    coordinator.control_capabilities = ALL_CAPS
    coordinator.commands = SimpleNamespace(
        policy=SimpleNamespace(
            enabled=True, allowed_capabilities=ALL_CAPS, temperature_range=LIMITS
        ),
        inhibited=False,
        port=SimpleNamespace(
            single_frame_writes_verified=True, write_register_once=AsyncMock()
        ),
    )
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "datetime", DOMAIN, "stable-t300_device_datetime"
    )
    assert entity_id is not None
    assert hass.states.is_state(entity_id, STAMP.isoformat())
    await hass.services.async_call(
        "datetime",
        "set_value",
        {"entity_id": entity_id, "datetime": "2026-01-16T15:00:00+01:00"},
        blocking=True,
    )
    desired = coordinator.async_set_device_datetime.await_args.args[0]
    assert desired.utcoffset() is not None
    assert desired.astimezone(UTC) == datetime(2026, 1, 16, 14, tzinfo=UTC)
    assert hass.states.is_state(entity_id, STAMP.isoformat())


async def test_cancelled_action_is_not_retried_or_converted_to_success(
    hass, entry_runtime
):
    entry, coordinator = entry_runtime
    coordinator.async_set_legionella.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await T300LegionellaSwitch(entry).async_turn_on()
    assert coordinator.async_set_legionella.await_count == 1
    assert coordinator.control_state["legionella_config"] is False


@pytest.mark.parametrize(
    "cause,key,error_type",
    [
        (
            CommandRejected("private owner revoke"),
            "t300_control_unavailable",
            ServiceValidationError,
        ),
        (
            CommandUnconfirmed(
                CommandResult(
                    "outcome_unconfirmed",
                    "legionella_config",
                    25,
                    1,
                    0,
                    None,
                    True,
                    False,
                    "private",
                )
            ),
            "t300_control_outcome_unconfirmed",
            HomeAssistantError,
        ),
    ],
)
async def test_controller_revoke_and_uncertain_outcomes_have_distinct_ha_errors(
    hass, entry_runtime, cause, key, error_type
):
    entry, coordinator = entry_runtime
    coordinator.async_set_legionella.side_effect = cause
    with pytest.raises(error_type) as caught:
        await T300LegionellaSwitch(entry).async_turn_on()
    assert caught.value.translation_key == key
    assert "private" not in str(caught.value)
    assert coordinator.async_set_legionella.await_count == 1


async def test_no_capabilities_produces_no_entities_or_actions(hass, entry_runtime):
    entry, coordinator = entry_runtime
    coordinator.control_capabilities = frozenset()
    added = []
    for setup in SETUPS.values():
        await setup(hass, entry, added.extend)
    assert added == []
    assert coordinator.commands.port.write_register_once.call_count == 0


@pytest.mark.parametrize(
    ("capability", "key"),
    [
        ("legionella_config", "t300_register_pending"),
        ("target_temperature", "t300_register_pending"),
        ("clock_minute_qualification", "t300_clock_pending"),
    ],
)
async def test_pending_intent_names_the_correct_read_only_check(
    entry_runtime, capability, key
):
    entry, coordinator = entry_runtime
    guard = coordinator.commands.write_guard
    guard.pending = {
        "intent": {"capability": capability},
        "operation_id": "private operation ID",
    }
    for call in (
        T300LegionellaSwitch(entry).async_turn_on(),
        T300TargetTemperatureNumber(entry).async_set_native_value(50),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await call
        assert error.value.translation_key == key
        assert "private" not in str(error.value)
    assert guard.pending is not None
    coordinator.async_set_legionella.assert_not_called()
    coordinator.async_set_target_temperature.assert_not_called()
