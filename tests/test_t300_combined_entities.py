"""HA options and controls for the seven-setting T300 profile, without a gateway."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.components.number import async_set_value
from homeassistant.core import ServiceCall
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_commands import CommandRejected, WritePolicy
from custom_components.proxon_hesp.t300_connection import MENU_B_0038
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_t300_controls import SETUPS, runtime


async def test_combined_selection_needs_no_extra_flags_or_clock_permission(hass):
    original = {
        c.CONF_T300_CONTROL_GUARD_CREATED: True,
        c.CONF_T300_LEGIONELLA_CONTROL: False,
        c.CONF_T300_REFERENCE_RECOVERY: False,
        c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
    }
    entry = MockConfigEntry(
        domain=c.DOMAIN,
        data={c.CONF_PROFILE: c.PROFILE_T300},
        options=original,
    )
    entry.add_to_hass(hass)
    flow = hass.config_entries.options
    reduced = sorted(SETTINGS.keys() - {"heat_rod_target"})
    for selection, expected in (
        ({"t300_select_all": True}, sorted(SETTINGS)),
        ({c.CONF_T300_CONTROL_SETTINGS: reduced}, reduced),
        ({c.CONF_T300_CONTROL_SETTINGS: []}, []),
    ):
        before = dict(entry.options)
        form = await flow.async_init(entry.entry_id)
        fid = form["flow_id"]
        details = await flow.async_configure(fid, {})
        assert details["step_id"] == "t300_read"
        review = await flow.async_configure(fid, selection)
        assert review["step_id"] == "t300_controls"
        assert set(review["data_schema"].schema) == {"confirm"}
        assert entry.options == before
        result = await flow.async_configure(fid, {"confirm": True})
        assert result["type"] == "create_entry"
        assert entry.options == {**original, c.CONF_T300_CONTROL_SETTINGS: expected}


@pytest.fixture
async def combined(hass):
    entry = MockConfigEntry(domain=c.DOMAIN, unique_id="t300")
    entry.add_to_hass(hass)
    unit = runtime(hass, entry)
    unit.strategy = c.T300_READ_ESPHOME_COMBINED
    unit.reference_stopped = False
    unit.control_capabilities = frozenset(SETTINGS)
    unit.commands.policy = WritePolicy(True, unit.control_capabilities, MENU_B_0038)
    unit.async_set_setting = AsyncMock()
    unit.async_set_updated_data(
        {
            "software": "0038",
            "operation_enabled": True,
            "boost_configured": False,
            "legionella_configured": True,
            "pv_priority_configured": False,
            "heat_rod_target": 43.0,
            "display_standby": 10,
            "target_temperature": 50.0,
        }
    )
    entities = {}
    for domain, setup in SETUPS.items():
        added = []
        await setup(hass, entry, added.extend)
        assert len(added) == {"number": 3, "switch": 4, "datetime": 0}[domain]
        for entity in added:
            key = entity.entity_description.key
            entity.hass = hass
            entity.entity_id = f"{domain}.{key}"
            entities[key] = entity
    assert set(entities) == set(SETTINGS)
    return unit, entities


async def test_combined_switches_use_confirmed_values_and_keep_legacy_ids(combined):
    unit, entities = combined
    assert all(entity.available for entity in entities.values())
    for key, entity in entities.items():
        suffix = (
            "" if key in ("legionella_config", "target_temperature") else "_control"
        )
        assert entity.unique_id == f"t300_{key}{suffix}"
    assert entities["legionella_config"].is_on is True
    await entities["legionella_config"].async_turn_off()
    unit.async_set_legionella.assert_awaited_once_with(False)

    await entities["operation_enabled"].async_turn_off()
    await entities["boost_configured"].async_turn_on()
    await entities["pv_priority_configured"].async_turn_on()
    assert unit.async_set_setting.await_args_list == [
        call("operation_enabled", False),
        call("boost_configured", True),
        call("pv_priority_configured", True),
    ]
    assert entities["operation_enabled"].is_on is True
    assert entities["boost_configured"].is_on is False
    assert entities["pv_priority_configured"].is_on is False
    assert entities["legionella_config"].is_on is True
    unit.commands.port.write_register_once.assert_not_called()


async def test_menu_b_uses_tenths_via_ha_without_rounding(hass, combined):
    unit, entities = combined
    number = entities["target_temperature"]
    assert (number.native_min_value, number.native_max_value, number.native_step) == (
        20,
        55,
        0.1,
    )
    with pytest.raises(ServiceValidationError):
        await async_set_value(
            number, ServiceCall(hass, "number", "set_value", {"value": 50.05})
        )
    await async_set_value(
        number, ServiceCall(hass, "number", "set_value", {"value": 50.1})
    )
    unit.async_set_target_temperature.assert_awaited_once_with(50.1)
    assert number.native_value == 50.0
    unit.async_set_setting.assert_not_called()


@pytest.mark.parametrize(
    ("key", "symbol", "lower", "upper", "before", "step"),
    [
        ("heat_rod_target", "°C", 20, 70, 43, 0.1),
        ("display_standby", "min", 1, 300, 10, 1),
    ],
)
async def test_native_number_rejects_off_grid_values_without_rounding(
    combined, key, symbol, lower, upper, before, step
):
    unit, entities = combined
    number = entities[key]
    assert number.native_unit_of_measurement == symbol
    assert (number.native_min_value, number.native_max_value, number.native_step) == (
        lower,
        upper,
        step,
    )

    for invalid in (True, lower - 1, upper + 1, before + step / 2, float("nan")):
        with pytest.raises(ServiceValidationError):
            await number.async_set_native_value(invalid)
    unit.async_set_setting.assert_not_called()
    await number.async_set_native_value(before + step)
    await number.async_set_native_value(lower)
    await number.async_set_native_value(upper)
    assert unit.async_set_setting.await_args_list == [
        call(key, before + step),
        call(key, lower),
        call(key, upper),
    ]
    assert number.native_value == before
    unit.async_set_updated_data({**unit.data, key: upper})
    assert number.native_value == upper


async def test_reconnect_only_restores_controls_from_fresh_values(combined):
    unit, entities = combined
    unit._read_recovery = SimpleNamespace(pending=True, in_progress=False)
    assert not any(entity.available for entity in entities.values())
    with pytest.raises(ServiceValidationError):
        await entities["operation_enabled"].async_turn_off()
    unit._read_recovery = SimpleNamespace(pending=False, in_progress=True)
    with pytest.raises(ServiceValidationError):
        await entities["display_standby"].async_set_native_value(15)
    unit._read_recovery.in_progress = False
    unit.async_set_updated_data(
        {**unit.data, "boost_configured": None, "heat_rod_target": None}
    )
    assert entities["operation_enabled"].available
    assert entities["display_standby"].available
    assert not entities["boost_configured"].available
    assert not entities["heat_rod_target"].available
    unit.async_set_setting.assert_not_called()


@pytest.mark.parametrize("reason", ["disconnect", "pending"])
async def test_failed_preflight_updates_all_control_listeners_without_poll(
    combined, reason
):
    unit, entities = combined
    unit.async_refresh = AsyncMock()
    seen = {}

    def listener(key, control):
        return lambda: seen.update({key: control.available})

    def fail(*args):
        if reason == "disconnect":
            unit.commands.port.connected = False
        else:
            unit.commands.write_guard.pending = {
                "intent": {"capability": "boost_configured"}
            }
        raise CommandRejected("t300_preflight_read_failed")

    unit.async_set_setting.side_effect = fail
    unsub = [
        unit.async_add_listener(listener(key, control))
        for key, control in entities.items()
    ]
    try:
        with pytest.raises(ServiceValidationError):
            await entities["boost_configured"].async_turn_on()
        assert seen == dict.fromkeys(SETTINGS, False)
        unit.async_refresh.assert_not_called()
        unit.async_set_setting.assert_awaited_once_with("boost_configured", True)
    finally:
        for remove in unsub:
            remove()
