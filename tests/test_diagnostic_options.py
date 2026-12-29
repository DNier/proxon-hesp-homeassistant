"""Public HA options flows only, without connecting to a gateway."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.data_entry_flow import InvalidData
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_permissions import SETTING_KEYS

OUTSIDE = c.CONF_OUTDOOR_TEMPERATURE_SENSOR
MODE = c.CONF_T300_READ_STRATEGY
D04 = c.CONF_T300_LEGIONELLA_CONTROL
D06 = c.CONF_T300_CLOCK_MINUTE_QUALIFICATION
RECOVERY = c.CONF_T300_REFERENCE_RECOVERY
BASIC = c.T300_READ_STANDARD
READ = c.T300_READ_ESPHOME_REFERENCE
CONTROL = c.T300_READ_ESPHOME_COMBINED
SETTINGS = c.CONF_T300_CONTROL_SETTINGS
EXTRA = "t300_extra_readings"
ALL = "t300_select_all"
REMOVE_CLOCK = "remove_clock_minute"
REMOVE_INACTIVE_D04 = "remove_inactive_legionella"
CONFIRM_CLOCK = "confirm_clock_removal"
AUTO_CLOCK = c.CONF_T300_CLOCK_AUTO_SYNC
BASIC_SELECTION = {EXTRA: False, SETTINGS: [], RECOVERY: False}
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


def suggestion(form, field):
    key = next(k for k in form["data_schema"].schema if k == field)
    return key.description["suggested_value"]


@pytest.mark.parametrize(
    ("old", "effective", "retry"),
    [
        (BASIC, ["legionella_config"], False),
        (READ, [], True),
        (CONTROL, sorted(SETTING_KEYS), True),
        (c.T300_READ_ESPHOME_TARGET, ["target_temperature"], False),
        (c.T300_READ_ESPHOME_D04, ["legionella_config"], False),
        (c.T300_READ_ESPHOME_CLOCK, [], False),
    ],
)
@pytest.mark.parametrize("submit_suggestions", [False, True])
async def test_t300_initial_choices_and_unchanged_profiles(
    hass, old, effective, retry, submit_suggestions
):
    saved = {MODE: old, D04: True, D06: True, RECOVERY: old != CONTROL}
    entry = entry_for(hass, saved)
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    schema = form["data_schema"].schema
    assert form["step_id"] == "t300"
    fields = {
        EXTRA,
        SETTINGS,
        ALL,
        RECOVERY,
        REMOVE_CLOCK,
        AUTO_CLOCK,
        *c.T300_CLOCK_CHECKS,
    }
    if old in (READ, c.T300_READ_ESPHOME_CLOCK, c.T300_READ_ESPHOME_TARGET):
        fields.add(REMOVE_INACTIVE_D04)
    assert set(schema) == fields
    assert set(schema[SETTINGS].config["options"]) == SETTING_KEYS
    assert schema[SETTINGS].config["multiple"] is True
    assert suggestion(form, EXTRA) is (old != BASIC)
    assert suggestion(form, SETTINGS) == effective
    assert suggestion(form, RECOVERY) is retry
    unchanged = {EXTRA: old != BASIC, SETTINGS: effective, RECOVERY: retry, ALL: False}
    done = await flow.async_configure(
        form["flow_id"], unchanged if submit_suggestions else {}
    )
    assert done["type"] == "create_entry"
    assert entry.options == saved


@pytest.mark.parametrize("old", [CONTROL, c.T300_READ_ESPHOME_TARGET, READ])
async def test_clearing_required_readings_preserves_legacy_options(hass, old):
    saved = {MODE: old, D04: True, D06: True, RECOVERY: old == READ}
    entry = entry_for(hass, saved)
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(form["flow_id"], {EXTRA: False})
    assert result["type"] == "create_entry"
    assert entry.options == saved


@pytest.mark.parametrize(
    ("selection", "grants", "retry"),
    [
        ({EXTRA: True}, [], False),
        ({EXTRA: False, RECOVERY: True}, [], True),
        ({EXTRA: False, SETTINGS: ["boost_configured"]}, ["boost_configured"], False),
        ({EXTRA: False, ALL: True}, sorted(SETTING_KEYS), False),
    ],
)
async def test_extra_readings_follow_required_features(hass, selection, grants, retry):
    entry = entry_for(hass, {})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    fid = form["flow_id"]
    result = await flow.async_configure(fid, selection)
    if grants:
        assert result["step_id"] == "t300_controls"
        assert entry.options == {}
        result = await flow.async_configure(fid, {"confirm": True})
    assert result["type"] == "create_entry"
    assert entry.options[MODE] == READ
    assert entry.options[SETTINGS] == grants
    assert entry.options.get(RECOVERY, False) is retry
    assert EXTRA not in entry.options and ALL not in entry.options
    reopened = await flow.async_init(entry.entry_id)
    assert suggestion(reopened, EXTRA) is True
    assert suggestion(reopened, SETTINGS) == grants
    assert suggestion(reopened, RECOVERY) is retry


async def test_combined_requires_confirmation_and_preserves_recording(hass):
    entry = entry_for(hass, {})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    confirm = await flow.async_configure(form["flow_id"], {ALL: True})
    assert confirm["step_id"] == "t300_controls"
    summary = confirm["description_placeholders"]
    assert summary == dict.fromkeys(SETTING_KEYS, "– → ✓") | dict.fromkeys(
        c.T300_CLOCK_CHECKS, "– → –"
    )
    refused = await flow.async_configure(form["flow_id"], {"confirm": False})
    assert refused["errors"] == {"base": "confirmation_required"}
    assert refused["description_placeholders"] == summary
    assert entry.options == {}
    entry.runtime_data = SimpleNamespace(acquisition=SimpleNamespace(recording=True))
    blocked = await flow.async_configure(form["flow_id"], {"confirm": True})
    assert blocked["errors"] == {"base": "t300_acquisition_active"}
    assert entry.options == {}


@pytest.mark.parametrize(
    ("old", "selected", "retry"),
    [
        (CONTROL, sorted(SETTING_KEYS - {"display_standby"}), True),
        (c.T300_READ_ESPHOME_TARGET, ["boost_configured"], False),
        (c.T300_READ_ESPHOME_D04, [], False),
    ],
)
async def test_edited_legacy_rights_keep_effective_retry(hass, old, selected, retry):
    saved = {MODE: old, D04: True, D06: True, RECOVERY: not retry, "other": 1}
    entry = entry_for(hass, saved)
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    review = await flow.async_configure(fid, {SETTINGS: selected})
    assert set(review["data_schema"].schema) == {"confirm"}
    assert entry.options == saved
    await flow.async_configure(fid, {"confirm": True})
    assert entry.options == {
        **saved,
        MODE: READ,
        D04: False,
        D06: False,
        RECOVERY: retry,
        SETTINGS: selected,
    }


@pytest.mark.parametrize(
    "original",
    [
        {MODE: CONTROL, D04: True, D06: True},
        {MODE: READ, D04: True, D06: True},
        {MODE: READ, SETTINGS: ["target_temperature"]},
    ],
)
async def test_basic_never_reactivates_saved_permissions(hass, original):
    saved = {**original, RECOVERY: True, "other": 1}
    entry = entry_for(hass, saved)
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    result = await flow.async_configure(fid, BASIC_SELECTION)
    if original[MODE] == CONTROL or SETTINGS in original:
        assert result["step_id"] == "t300_controls"
        assert entry.options == saved
        fail = await flow.async_configure(fid, {})
        assert fail["errors"] == {"base": "confirmation_required"}
        await flow.async_configure(fid, {"confirm": True})
    else:
        assert result["type"] == "create_entry"
    assert entry.options[MODE] == BASIC
    assert entry.options[RECOVERY] is False
    assert entry.options["other"] == 1
    assert not entry.options.get(D04) and not entry.options.get(D06)
    assert SETTINGS not in entry.options


@pytest.mark.parametrize(
    "key",
    [
        D04,
        D06,
        "remove_legionella",
        c.CONF_T300_REFERENCE_RESET,
        REMOVE_CLOCK,
        REMOVE_INACTIVE_D04,
    ],
)
async def test_hidden_values_cannot_be_submitted_on_primary_page(hass, key):
    entry = entry_for(hass, {})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await flow.async_configure(form["flow_id"], {key: True})
    assert entry.options == {}


@pytest.mark.parametrize("change", ["stop", "in_place", "endpoint", "disabled"])
async def test_stale_step_cannot_clear_a_new_stop_or_grant_control(hass, change):
    entry = entry_for(hass, {MODE: READ, SETTINGS: ["target_temperature"]})
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {ALL: True})
    if change == "stop":
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, c.CONF_T300_REFERENCE_STOPPED: True}
        )
    elif change == "in_place":
        entry.options[SETTINGS].clear()
    elif change == "endpoint":
        hass.config_entries.async_update_entry(entry, data={**entry.data, "port": 4001})
    else:
        await hass.config_entries.async_set_disabled_by(
            entry.entry_id, ConfigEntryDisabler.USER
        )
    saved = dict(entry.options)
    abort = await flow.async_configure(fid, {"confirm": True})
    assert abort["reason"] == "options_changed"
    assert entry.options == saved


@pytest.mark.parametrize("choice", [{ALL: True}, {RECOVERY: True}, BASIC_SELECTION])
async def test_clock_profile_cannot_transfer_dormant_permissions(hass, choice):
    saved = {MODE: c.T300_READ_ESPHOME_CLOCK, D04: True, D06: True}
    entry = entry_for(hass, saved)
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    review = await flow.async_configure(fid, choice)
    if ALL in choice:
        assert review["description_placeholders"] == dict.fromkeys(
            SETTING_KEYS, "– → ✓"
        ) | dict.fromkeys(c.T300_CLOCK_CHECKS, "– → –")
        assert set(review["data_schema"].schema) == {"confirm"}
        incomplete = await flow.async_configure(fid, {})
        assert incomplete["errors"] == {"base": "confirmation_required"}
        assert entry.options == saved
        await flow.async_configure(fid, {"confirm": True})
    else:
        assert review["type"] == "create_entry"
    assert entry.options[D04] is False and entry.options[D06] is False
    if choice == BASIC_SELECTION:
        assert entry.options[MODE] == BASIC
        assert SETTINGS not in entry.options
    else:
        assert entry.options[MODE] == READ
        assert entry.options[SETTINGS] == (
            sorted(SETTING_KEYS) if ALL in choice else []
        )


@pytest.mark.parametrize("lang", ["de", "en"])
def test_t300_choices_and_diagnostics_are_localized(lang):
    path = Path("custom_components/proxon_hesp/translations") / f"{lang}.json"
    strings = json.loads(path.read_text())
    assert MODE not in strings["selector"]
    labels = strings["selector"][SETTINGS]["options"]
    assert set(labels) == SETTING_KEYS
    steps = strings["options"]["step"]
    assert MODE not in steps["t300"]["data"]
    for key in (
        EXTRA,
        ALL,
        RECOVERY,
        REMOVE_CLOCK,
        REMOVE_INACTIVE_D04,
        AUTO_CLOCK,
        *c.T300_CLOCK_CHECKS,
    ):
        assert steps["t300"]["data"][key]
        assert steps["t300"]["data_description"][key]
    assert CONFIRM_CLOCK not in steps["t300_controls"]["data"]
    assert "qualify_t300_clock_minute" not in strings["services"]
    assert "reconcile_t300_clock_minute" in strings["services"]
    summary = steps["t300_controls"]["description"]
    assert "{clock_minute}" not in summary
    for key in SETTING_KEYS:
        assert "{" + key + "}" in summary
    assert OUTSIDE in steps["init"]["data"]
    for key in ("outdoor_temperature_deviation", "t300_settings_changed_after_gap"):
        assert strings["entity"]["binary_sensor"][key]["name"]


@pytest.mark.parametrize(
    "strategy", [BASIC, READ, "individual", CONTROL, c.T300_READ_ESPHOME_CLOCK]
)
async def test_no_hidden_legacy_profile_choices_or_unreviewed_grants(hass, strategy):
    entry = entry_for(hass, {MODE: READ})
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    with pytest.raises(InvalidData):
        await flow.async_configure(fid, {MODE: strategy})
    for malformed in (
        {D06: True},
        {SETTINGS: ["clock_minute_qualification"]},
        {ALL: 1},
        {EXTRA: 1},
        {RECOVERY: 1},
    ):
        with pytest.raises(InvalidData):
            await flow.async_configure(fid, malformed)
    duplicated = await flow.async_configure(fid, {SETTINGS: ["display_standby"] * 2})
    assert duplicated["errors"] == {"base": "invalid_input"}
    confirm = await flow.async_configure(fid, {SETTINGS: ["target_temperature"]})
    assert confirm["step_id"] == "t300_controls"
    with pytest.raises(InvalidData):
        await flow.async_configure(fid, {"confirm": True, ALL: True})
    assert entry.options == {MODE: READ}
    await flow.async_configure(fid, {"confirm": True})
    assert entry.options == {MODE: READ, SETTINGS: ["target_temperature"]}


@pytest.mark.parametrize(
    "options", [{MODE: "unknown"}, {MODE: READ, SETTINGS: [], D04: True}]
)
async def test_corrupt_options_cannot_be_implicitly_repaired(hass, options):
    entry = entry_for(hass, options)
    abort = await hass.config_entries.options.async_init(entry.entry_id)
    assert abort["reason"] == "invalid_t300_options"
    assert entry.options == options


async def test_rights_survive_reopening_and_recovery_only_change(hass):
    original = {
        MODE: READ,
        D04: True,
        D06: True,
        c.CONF_T300_CONTROL_GUARD_CREATED: True,
    }
    entry = entry_for(hass, original)
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    chosen = ["target_temperature", "heat_rod_target"]
    review = await flow.async_configure(fid, {SETTINGS: chosen})
    assert set(review["data_schema"].schema) == {"confirm"}
    assert review["description_placeholders"]["legionella_config"] == "– → –"
    assert "clock_minute" not in review["description_placeholders"]
    await flow.async_configure(fid, {"confirm": True})
    expected = {**original, SETTINGS: sorted(chosen), D04: False, D06: False}
    assert entry.options == expected
    details = await flow.async_init(entry.entry_id)
    fid = details["flow_id"]
    assert suggestion(details, SETTINGS) == sorted(chosen)
    result = await flow.async_configure(fid, {RECOVERY: True})
    assert result["type"] == "create_entry"
    assert entry.options == {**expected, RECOVERY: True}


async def test_stopped_entry_reset_preserves_sorted_selection_and_guard(hass):
    stopped = c.CONF_T300_REFERENCE_STOPPED
    saved = {
        MODE: READ,
        SETTINGS: ["heat_rod_target", "target_temperature"],
        c.CONF_T300_CONTROL_GUARD_CREATED: True,
        RECOVERY: True,
        stopped: True,
    }
    entry = MockConfigEntry(
        domain=c.DOMAIN,
        data={c.CONF_PROFILE: c.PROFILE_T300},
        options=saved,
        disabled_by=ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    reset = {c.CONF_T300_REFERENCE_RESET: True}
    with pytest.raises(InvalidData):
        await flow.async_configure(fid, {**reset, SETTINGS: []})
    assert entry.options == saved
    await flow.async_configure(fid, reset)
    assert entry.options == {**saved, stopped: False}
    assert entry.disabled_by == ConfigEntryDisabler.USER


@pytest.mark.parametrize("check", c.T300_CLOCK_CHECKS)
@pytest.mark.parametrize("old", [BASIC, c.T300_READ_ESPHOME_CLOCK, CONTROL])
async def test_clock_checks_are_independent_of_grants(hass, check, old):
    saved = {MODE: old, D06: True} if old != BASIC else {}
    item = entry_for(hass, saved)
    flow = hass.config_entries.options
    form = await flow.async_init(item.entry_id)
    assert all(suggestion(form, name) is False for name in c.T300_CLOCK_CHECKS)
    result = await flow.async_configure(form["flow_id"], {check: True})
    assert result["type"] == "create_entry"
    if old == BASIC:
        assert item.options[MODE] == READ
        assert item.options[SETTINGS] == []
    else:
        assert item.options == {**saved, check: True}
    assert [key for key in c.T300_CLOCK_CHECKS if item.options.get(key)] == [check]
    form = await flow.async_init(item.entry_id)
    await flow.async_configure(form["flow_id"], {check: False})
    assert item.options[check] is False


async def test_basic_reader_does_not_activate_dormant_checks_on_profile_change(hass):
    item = entry_for(hass, dict.fromkeys(c.T300_CLOCK_CHECKS, True))
    flow = hass.config_entries.options
    form = await flow.async_init(item.entry_id)
    assert all(suggestion(form, name) is False for name in c.T300_CLOCK_CHECKS)
    await flow.async_configure(form["flow_id"], {EXTRA: True})
    assert item.options[MODE] == READ
    assert not item.options.keys() & set(c.T300_CLOCK_CHECKS)


async def test_t300_clock_auto_sync_needs_distinct_confirmation(hass):
    gap, dst = c.T300_CLOCK_CHECKS
    flow = hass.config_entries.options
    entry = entry_for(hass, {MODE: CONTROL, D06: True})
    form = await flow.async_init(entry.entry_id)
    assert suggestion(form, AUTO_CLOCK) is False
    fid = form["flow_id"]
    missing = await flow.async_configure(fid, {AUTO_CLOCK: True})
    assert missing["errors"] == {"base": "t300_clock_auto_requirements"}
    review = await flow.async_configure(fid, {AUTO_CLOCK: True, gap: True})
    assert review["step_id"] == "t300_controls"
    assert review["description_placeholders"][gap] == "– → ✓"
    assert review["description_placeholders"][dst] == "– → –"
    assert AUTO_CLOCK not in entry.options
    await flow.async_configure(fid, {"confirm": True})
    assert entry.options[AUTO_CLOCK] is True and entry.options[gap] is True
    form = await flow.async_init(entry.entry_id)
    assert suggestion(form, AUTO_CLOCK) is True
    review = await flow.async_configure(form["flow_id"], {dst: True})
    assert review["description_placeholders"][dst] == "– → ✓"
    assert dst not in entry.options
    await flow.async_configure(form["flow_id"], {"confirm": True})
    form = await flow.async_init(entry.entry_id)
    review = await flow.async_configure(form["flow_id"], {SETTINGS: []})
    assert review["description_placeholders"][gap] == "✓ → –"
    await flow.async_configure(form["flow_id"], {"confirm": True})
    assert entry.options[AUTO_CLOCK] is False and entry.options[dst]
