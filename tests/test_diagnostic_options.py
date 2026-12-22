"""Public HA options flows only, without connecting to a gateway."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.data_entry_flow import InvalidData
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c

OUTSIDE = c.CONF_OUTDOOR_TEMPERATURE_SENSOR
MODE = c.CONF_T300_READ_STRATEGY
D04 = c.CONF_T300_LEGIONELLA_CONTROL
D06 = c.CONF_T300_CLOCK_MINUTE_QUALIFICATION
RECOVERY = c.CONF_T300_REFERENCE_RECOVERY
BASIC = c.T300_READ_STANDARD
READ = c.T300_READ_ESPHOME_REFERENCE
CONTROL = c.T300_READ_ESPHOME_COMBINED
META = {"device_class": "temperature", "unit_of_measurement": "°C"}


def entry_for(hass, options, profile=c.PROFILE_T300):
    entry = MockConfigEntry(
        domain=c.DOMAIN,
        unique_id="local",
        data={c.CONF_PROFILE: profile},
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


async def test_external_sensor_picker_persists_identity_and_supports_removal(hass):
    entry = entry_for(hass, {"retained": 42}, c.PROFILE)
    registry = er.async_get(hass)
    source = registry.async_get_or_create(
        "sensor",
        "yard",
        "shade",
        original_device_class="temperature",
        unit_of_measurement="°C",
    )
    own = registry.async_get_or_create(
        "sensor",
        c.DOMAIN,
        "t3",
        original_device_class="temperature",
        unit_of_measurement="°C",
    )
    flow = hass.config_entries.options
    with patch("custom_components.proxon_hesp.config_flow.probe") as probe:
        form = await flow.async_init(entry.entry_id)
        config = form["data_schema"].schema[OUTSIDE].config
        assert own.entity_id in config["exclude_entities"]
        assert config["filter"][0]["device_class"] == ["temperature"]
        with pytest.raises(InvalidData):
            await flow.async_configure(form["flow_id"], {OUTSIDE: own.entity_id})
        hass.states.async_set("sensor.humidity", "80", {"device_class": "humidity"})
        for invalid in ("sensor.unknown_source", "sensor.humidity"):
            refused = await flow.async_configure(form["flow_id"], {OUTSIDE: invalid})
            assert refused["errors"] == {OUTSIDE: "invalid_outdoor_temperature_sensor"}
            assert entry.options == {"retained": 42}

        # Temporarily unavailable sensors remain selectable by registry metadata.
        result = await flow.async_configure(
            form["flow_id"], {OUTSIDE: source.entity_id}
        )
        assert result["type"] == "create_entry"
        assert entry.options[OUTSIDE] == source.id
        registry.async_update_entity(source.entity_id, new_entity_id="sensor.patio")
        form = await flow.async_init(entry.entry_id)
        field = next(k for k in form["data_schema"].schema if k == OUTSIDE)
        assert field.description["suggested_value"] == "sensor.patio"
        hass.states.async_set("sensor.second", "-3.1", META)
        await flow.async_configure(form["flow_id"], {OUTSIDE: "sensor.second"})
        assert entry.options[OUTSIDE] == "sensor.second"
        form = await flow.async_init(entry.entry_id)
        await flow.async_configure(form["flow_id"], {})
        assert OUTSIDE not in entry.options
        assert entry.options["retained"] == 42
        probe.assert_not_called()


@pytest.mark.parametrize("old", [BASIC, *c.T300_BLOCK_STRATEGIES])
async def test_t300_initial_choices_and_existing_profiles(hass, old):
    saved = {MODE: old, D04: True, D06: True, RECOVERY: True}
    entry = entry_for(hass, saved)
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    schema = form["data_schema"].schema
    assert list(schema) == [MODE]
    assert schema[MODE].config["options"] == [BASIC, READ, CONTROL, "individual"]
    current = next(iter(schema)).description["suggested_value"]
    assert current == (old if old in (READ, CONTROL) else "individual")
    if current == "individual":
        special = await flow.async_configure(form["flow_id"], {MODE: current})
        field = next(iter(special["data_schema"].schema))
        assert field.description["suggested_value"] == old
    assert entry.options == saved


async def test_combined_requires_confirmation_and_preserves_recording(hass):
    entry = entry_for(hass, {})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    confirm = await flow.async_configure(form["flow_id"], {MODE: CONTROL})
    assert confirm["step_id"] == "t300_controls"
    refused = await flow.async_configure(form["flow_id"], {"confirm": False})
    assert refused["errors"] == {"base": "confirmation_required"}
    assert entry.options == {}
    entry.runtime_data = SimpleNamespace(acquisition=SimpleNamespace(recording=True))
    blocked = await flow.async_configure(form["flow_id"], {"confirm": True})
    assert blocked["errors"] == {"base": "t300_acquisition_active"}
    assert entry.options == {}


async def test_basic_never_reactivates_saved_permissions(hass):
    saved = {MODE: CONTROL, D04: True, D06: True, RECOVERY: True, "other": 1}
    entry = entry_for(hass, saved)
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    check = await flow.async_configure(form["flow_id"], {MODE: BASIC})
    assert check["step_id"] == "t300_revoke"
    assert entry.options == saved
    fail = await flow.async_configure(form["flow_id"], {})
    assert fail["errors"] == {"base": "confirmation_required"}
    assert entry.options == saved
    await flow.async_configure(form["flow_id"], {"confirm": True})
    assert entry.options == {**saved, MODE: BASIC, D04: False, D06: False}


@pytest.mark.parametrize("key", [D04, D06, RECOVERY, c.CONF_T300_REFERENCE_RESET])
async def test_hidden_values_cannot_be_submitted_on_primary_page(hass, key):
    entry = entry_for(hass, {})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await flow.async_configure(form["flow_id"], {key: True})
    assert entry.options == {}


async def test_stale_step_cannot_clear_a_new_stop_or_grant_control(hass):
    entry = entry_for(hass, {MODE: READ})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    await flow.async_configure(form["flow_id"], {MODE: CONTROL})
    saved = {MODE: READ, c.CONF_T300_REFERENCE_STOPPED: True}
    hass.config_entries.async_update_entry(entry, options=saved)
    abort = await flow.async_configure(form["flow_id"], {"confirm": True})
    assert abort["reason"] == "options_changed"
    assert entry.options == saved


async def test_clock_is_a_separate_explicit_permission(hass):
    entry = entry_for(hass, {MODE: READ, D04: True})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    await flow.async_configure(form["flow_id"], {MODE: "individual"})
    confirm = await flow.async_configure(
        form["flow_id"], {MODE: c.T300_READ_ESPHOME_CLOCK}
    )
    assert set(confirm["data_schema"].schema) == {D06}
    rejected = await flow.async_configure(form["flow_id"], {})
    assert rejected["errors"] == {"base": "t300_clock_permission_required"}
    assert entry.options == {MODE: READ, D04: True}
    await flow.async_configure(form["flow_id"], {D06: True})
    assert entry.options == {MODE: c.T300_READ_ESPHOME_CLOCK, D04: True, D06: True}


@pytest.mark.parametrize("lang", ["de", "en"])
def test_profile_choices_and_diagnostics_are_localized(lang):
    path = Path("custom_components/proxon_hesp/translations") / f"{lang}.json"
    strings = json.loads(path.read_text())
    assert set(strings["selector"][MODE]["options"]) == {
        BASIC,
        READ,
        CONTROL,
        "individual",
    }
    assert set(strings["selector"]["t300_single"]["options"]) == {
        BASIC,
        c.T300_READ_ESPHOME_TARGET,
        c.T300_READ_ESPHOME_D04,
        c.T300_READ_ESPHOME_CLOCK,
    }
    assert OUTSIDE in strings["options"]["step"]["init"]["data"]
    for key in ("outdoor_temperature_deviation", "t300_settings_changed_after_gap"):
        assert strings["entity"]["binary_sensor"][key]["name"]


async def test_individual_menu_b_needs_an_explicit_grant(hass):
    entry = entry_for(hass, {MODE: READ})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    fid = form["flow_id"]
    single = await flow.async_configure(fid, {MODE: "individual"})
    assert single["step_id"] == "t300_single"
    empty = await flow.async_configure(fid, {})
    assert empty["errors"] == {"base": "select_permission"}
    confirm = await flow.async_configure(fid, {MODE: c.T300_READ_ESPHOME_TARGET})
    assert confirm["step_id"] == "t300_target"
    refused = await flow.async_configure(fid, {"confirm": False})
    assert refused["errors"] == {"base": "confirmation_required"}
    assert entry.options == {MODE: READ}
    await flow.async_configure(fid, {"confirm": True})
    assert entry.options == {MODE: c.T300_READ_ESPHOME_TARGET}
