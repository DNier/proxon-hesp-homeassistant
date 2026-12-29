"""Check the documented roles against HA registration, including disabled rows."""

import json
import re
from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_entities import CLOCK_CHECK
from custom_components.proxon_hesp.t300_permissions import SETTING_KEYS
from custom_components.proxon_hesp.t300_settings import SETTINGS
from custom_components.proxon_hesp.telemetry_migration import RAW_SENSOR_REPLACEMENTS
from tests.test_bde_control_entities import ALL, REF, setup_panel
from tests.test_rooms import ROOM
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / c.DOMAIN

# Separate reported observations from estimates, local tools and operations.
# A new field must be assigned a purpose before it enters the UI.
PANEL = {
    "sensor": {
        "operating_mode",
        "fan_level",
        "controller_fan_level",
        "room_temperature",
        "target_temperature",
        "filter_days",
        "temperature_supply",
        "temperature_extract",
        "temperature_exhaust",
        "temperature_fresh",
        "temperature_before_evaporator",
        "temperature_evaporator",
        "temperature_after_preheater",
        "temperature_before_condenser",
        "temperature_condenser",
        "temperature_compressor",
        "compressor_rpm",
        "compressor_command_percent",
        "max_heating_output",
        "max_cooling_output",
        "cooling_threshold",
        "heat_pump_start_threshold",
        "heat_pump_continuous_run_threshold",
        "device_clock",
        "device_date",
        "device_datetime",
        "device_clock_difference",
        "device_clock_check_status",
        "bde_operating_display",
        "bde_eco_selection",
        *(f"counter_02d{i}" for i in (0, 1, 2, 3, 4, 5, 7, 9)),
        *(
            f"fan_{side}_{key}"
            for side in ("supply", "extract")
            for key in (
                "rpm",
                "control_percent",
                "stage_1",
                "stage_2",
                "stage_3",
                "stage_4",
            )
        ),
    },
    "binary_sensor": {
        "bypass_status",
        "intensive_ventilation",
        "compressor_running",
        "heat_cool_valve",
        "defrost_valve",
        "bde_green_led",
    },
}
RAW = {
    "sensor": {
        "raw_051e",
        "raw_006c",
        "raw_00ee",
        "raw_0168",
        "raw_01f5",
        "raw_0105",
        "raw_0206",
        "raw_0519",
        "raw_0123",
        "raw_020f",
        "raw_051d",
        "raw_0208",
        "raw_118000_01f8",
        "raw_118000_03b6",
        "raw_118007_0191",
    },
    "binary_sensor": {f"experimental_0208_bit_{bit}" for bit in (8, 9, 28)},
}
LOCAL = {
    "sensor": {
        "capture_status",
        "event_capture_status",
        "last_valid_received",
        "bde_command_status",
        "fan_level_comparison",
        "bde_boost_timer",
        "bde_boost_remaining",
        "heat_recovery_estimate",
        "room_power",
    },
    "binary_sensor": {
        "connection",
        "outdoor_temperature_deviation",
        "room_reachable",
        "room_actuator_on",
        "room_heating",
    },
    "button": {"capture_start", "capture_stop", "capture_clear", "event_capture_clear"},
}
CLOCK = {
    "button": {"clock_sync"},
    "switch": {"auto_clock_sync", "reconnect_clock_sync"},
}
BDE = {
    "select": {"bde_control_mode", "bde_control_eco_level"},
    "number": {"bde_control_target"},
    "switch": {"bde_control_boost", "bde_control_ptc"},
}
TANK = {
    "sensor": {
        "t300_tank_bottom",
        "t300_tank_middle",
        "t300_temp_before_evaporator",
        "t300_temp_evaporator",
        "t300_temp_compressor",
        "t300_temp_suction",
        "t300_fan_percent",
        "t300_software",
    },
    "binary_sensor": {
        "t300_compressor_relay",
        "t300_heat_rod_relay",
        "t300_fan_relay",
        "t300_defrost_relay",
        "t300_auxiliary_pump_relay",
        "t300_modbus_write_enabled",
    },
}
TANK_DERIVED = {
    "sensor": {
        "t300_heating_end_estimate",
        "t300_clock_observed_local",
        "t300_clock_difference_at_check",
        "t300_clock_check_status",
    },
    "binary_sensor": {"t300_settings_changed_after_gap"},
}


def inventory(*groups):
    """Match by domain too. Many numeric controls share a name with their sensor."""
    found = set()
    for group in groups:
        for domain, keys in group.items():
            for key in keys:
                assert (domain, key) not in found
                found.add((domain, key))
    return found


def registry(hass, config_entry):
    rows = er.async_entries_for_config_entry(er.async_get(hass), config_entry.entry_id)
    records = {(row.domain, row.translation_key): row for row in rows}
    # These setups contain one instance per function, including one room.
    assert len(records) == len(rows)
    return records


async def test_panel_inventory_includes_disabled_entities_and_retirements(hass, frames):
    options = {REF: True, **ALL, "rooms": [ROOM]}
    async with setup_panel(hass, frames, options) as (panel, command):
        rows = registry(hass, panel)
        assert rows.keys() == inventory(PANEL, RAW, LOCAL, CLOCK, BDE)
        for key in inventory(RAW):
            assert rows[key].entity_category == EntityCategory.DIAGNOSTIC
            assert rows[key].disabled_by == er.RegistryEntryDisabler.INTEGRATION
        guide = (ROOT / "docs" / "DATA_POINTS.md").read_text()
        table = guide.split("| Retired key |", 1)[1].split("\n\n", 1)[0]
        migrated = {}
        for line in table.splitlines():
            if line.startswith("| `"):
                old, *replacements = re.findall(r"`([a-z_0-9]+)`", line)
                migrated[old] = tuple(replacements)
        assert migrated == RAW_SENSOR_REPLACEMENTS
        for old, replacements in RAW_SENSOR_REPLACEMENTS.items():
            assert ("sensor", old) not in rows
            assert set(replacements) <= PANEL["sensor"]
        assert ALL.keys() == {key for _, key in inventory(BDE)}
        command.assert_not_awaited()


def tank_pairs():
    """Each grant pairs a read-only entity with one separately enabled control."""
    for grant, setting in SETTINGS.items():
        flag = setting.kind == "flag"
        control = ("switch" if flag else "number", f"t300_{grant}")
        reading = ("binary_sensor" if flag else "sensor", f"t300_{setting.data_key}")
        yield control, reading


async def test_tank_pairs_controls_with_readbacks_only_for_menu_grants(
    hass, entry, peer
):
    rows = registry(hass, entry)
    expected = inventory(TANK, TANK_DERIVED)
    assert SETTINGS.keys() == SETTING_KEYS == entry.runtime_data.control_capabilities
    for control, reading in tank_pairs():
        assert not {control, reading} & expected
        assert rows[control].device_id is not None
        assert rows[control].device_id == rows[reading].device_id
        assert rows[control].entity_category == EntityCategory.CONFIG
        expected.update((control, reading))
    assert rows.keys() == expected
    assert not peer.calls


def documented_actions():
    guide = (ROOT / "docs" / "CONTROL_DIAGNOSTICS.md").read_text()
    table = guide.split("| Aktion |", 1)[1].split("\n\n", 1)[0]
    return {
        key
        for line in table.splitlines()
        if line.startswith("| `")
        for key in re.findall(r"`([a-z_0-9]+)`", line.split("|")[1])
    }


async def test_published_actions_are_accounted_for(hass, frames):
    async with setup_panel(hass, frames, {}) as (_, command):
        actions = hass.services.async_services_for_domain(c.DOMAIN)
        assert actions.keys() == documented_actions()
        assert "qualify_t300_clock_minute" not in actions
        command.assert_not_awaited()


# Rated by the effect of saving the form. Confirmations never carry a new grant.
INACTIVE = {"remove_clock_minute", "remove_inactive_legionella"}
OPTIONS = {
    "init": {
        "capture_duration",
        "event_capture_enabled",
        "p2_reference_display",
        "configure_bde_controls",
        "outdoor_temperature_sensor",
    },
    "bde_controls": ALL.keys(),
    "t300": {"t300_read_strategy", "t300_reference_reset", *INACTIVE},
    "t300_read": {
        "t300_control_settings",
        "t300_select_all",
        "t300_reference_recovery",
    },
    "t300_controls": {"confirm"},
    "t300_permissions": {"remove_legionella"},
    "t300_restore_readonly": {"confirm"},
}


def check_form(result, step, *, hidden=frozenset()):
    assert result["step_id"] == step
    assert set(result["data_schema"].schema) == OPTIONS[step] - hidden


async def test_panel_grants_are_separate_from_display_and_capture(hass):
    item = MockConfigEntry(
        domain=c.DOMAIN,
        unique_id="panel",
        data={c.CONF_PROFILE: c.PROFILE, "host": "gateway.test", "port": 4196},
    )
    item.add_to_hass(hass)
    flow = hass.config_entries.options
    form = await flow.async_init(item.entry_id)
    check_form(form, "init")
    confirm = await flow.async_configure(
        form["flow_id"],
        {"capture_duration": 60, REF: True, "configure_bde_controls": True},
    )
    check_form(confirm, "bde_controls")
    assert not item.options


@pytest.mark.parametrize(
    ("saved", "step"),
    [
        ({}, "t300_read"),
        ({c.CONF_T300_LEGIONELLA_CONTROL: True}, "t300_permissions"),
        (
            {
                c.CONF_T300_READ_STRATEGY: c.T300_READ_STANDARD,
                c.CONF_T300_CONTROL_SETTINGS: ["boost_configured"],
            },
            "t300_restore_readonly",
        ),
        (
            {
                c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
                c.CONF_T300_REFERENCE_STOPPED: True,
            },
            "reset",
        ),
    ],
)
async def test_tank_menu_distinguishes_legacy_and_active_grants(hass, saved, step):
    item = MockConfigEntry(
        domain=c.DOMAIN,
        data={c.CONF_PROFILE: c.PROFILE_T300},
        options=saved,
        disabled_by=ConfigEntryDisabler.USER if step == "reset" else None,
    )
    item.add_to_hass(hass)
    flow = hass.config_entries.options
    form = await flow.async_init(item.entry_id)
    if step == "reset":
        check_form(form, "t300", hidden=INACTIVE)
    elif step == "t300_restore_readonly":
        check_form(form, step)
    else:
        check_form(form, "t300", hidden={"t300_reference_reset", *INACTIVE})
        read = c.T300_READ_ESPHOME_REFERENCE
        basic = c.T300_READ_STANDARD
        profile = c.CONF_T300_READ_STRATEGY
        assert set(form["data_schema"].schema[profile].config["options"]) == {
            read,
            basic,
        }
        fid = form["flow_id"]
        menu = await flow.async_configure(
            fid, {profile: read if step == "t300_read" else basic}
        )
        check_form(menu, step)
        if step == "t300_read":
            field = menu["data_schema"].schema[c.CONF_T300_CONTROL_SETTINGS]
            assert set(field.config["options"]) == SETTING_KEYS
            review = await flow.async_configure(fid, {"t300_select_all": True})
            check_form(review, "t300_controls")
            assert review["description_placeholders"] == dict.fromkeys(
                SETTING_KEYS, "– → ✓"
            )
    assert item.options == saved


@pytest.mark.parametrize(
    ("catalogue", "warning"),
    [
        ("strings.json", "provisional"),
        ("translations/en.json", "provisional"),
        ("translations/de.json", "vorläufig"),
    ],
)
def test_t300_provisional_limits_visible_before_and_after_grant_all(catalogue, warning):
    """Grant all bypasses the individual labels, so both pages must flag limits."""
    labels = json.loads((COMPONENT / catalogue).read_text())
    steps = labels["options"]["step"]
    provisional = {
        key: setting
        for key, setting in SETTINGS.items()
        if ":provisional-" in setting.source_id
    }
    assert provisional.keys() == {"heat_rod_target", "display_standby"}
    for step in ("t300_read", "t300_controls"):
        paragraphs = steps[step]["description"].split("\n\n")
        (notice,) = [p for p in paragraphs if warning in p]
        for setting in provisional.values():
            low = setting.decode(setting.minimum)
            high = setting.decode(setting.maximum)
            unit = {"temperature": "°C", "minutes": "min"}[setting.kind]
            assert f"{setting.menu} ({low:g}–{high:g} {unit})" in notice


@pytest.mark.parametrize("language", ["de", "en"])
def test_inventory_localized_without_exposing_dormant_clock(language):
    labels = json.loads((COMPONENT / "translations" / f"{language}.json").read_text())
    statuses = labels["entity"]["sensor"][CLOCK_CHECK.translation_key]["state"]
    assert statuses.keys() == set(CLOCK_CHECK.options)
    assert all(value.strip() for value in statuses.values())
    fan = labels["entity"]["sensor"]["fan_level_comparison"]["state_attributes"]
    for key in (
        "requested_level",
        "controller_level",
        "stored_level",
        "selection_match",
    ):
        assert fan[key]["name"].strip()
    matches = fan["selection_match"]["state"]
    assert matches.keys() == {"both", "request_only", "controller_only", "neither"}
    assert len({value.strip() for value in matches.values() if value.strip()}) == 4
    localized = {
        step: set(body["data"]) for step, body in labels["options"]["step"].items()
    }
    assert localized == OPTIONS
    assert labels["services"].keys() == documented_actions()
    connection = {"host", "port", "profile", "unit_id", "name"}
    assert {
        step: set(body["data"]) for step, body in labels["config"]["step"].items()
    } == {
        "user": connection,
        "reconfigure": connection,
        "p2_capture_backup": {"saved"},
    }
    room = labels["config_subentries"]
    assert room.keys() == {"room"}
    assert {step: set(body["data"]) for step, body in room["room"]["step"].items()} == {
        "user": {"area", "name", "actuators", "power_sensors"},
        "references": {"thermostat", "temperature", "humidity"},
        "advanced": {"threshold", "max_age"},
    }
    described = inventory(PANEL, RAW, LOCAL, CLOCK, BDE, TANK, TANK_DERIVED)
    for pair in tank_pairs():
        described.update(pair)
    # The release registers neither the clock placeholder nor the isolated
    # duration trial. The latter uses the existing switch permission.
    assert inventory(labels["entity"]) == described | {
        ("datetime", "t300_device_datetime"),
        ("number", "bde_control_duration"),
    }
    target = labels["entity"]["sensor"]["target_temperature"]["state_attributes"]
    assert (
        target == labels["entity"]["number"]["bde_control_target"]["state_attributes"]
    )
    assert target["target_comparison"]["state"].keys() == {"matching", "different"}
