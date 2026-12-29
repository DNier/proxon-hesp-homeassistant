"""Check the P2 entity overview against the actual in-memory HA registry."""

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory

from tests.test_bde_control_entities import (
    GRANTS,
    REF,
    command_state,
    edit,
    panel_state,
    setup_panel,
)

DISABLED = er.RegistryEntryDisabler.INTEGRATION
CAPTURE = {
    "capture_start",
    "capture_stop",
    "capture_clear",
    "event_capture_clear",
}
CLOCK = {
    "clock_sync": ("button", DISABLED),
    "auto_clock_sync": ("switch", None),
    "reconnect_clock_sync": ("switch", DISABLED),
}


def panel_entities(hass, entry):
    """Include disabled entities as well as those with a current state."""
    records = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    return {row.translation_key: row for row in records}


def interactive_keys(rows):
    return {
        key
        for key, row in rows.items()
        if row.domain not in {"sensor", "binary_sensor"}
    }


@pytest.mark.parametrize("reference", [False, True])
async def test_p2_displays_and_actions_without_control_rights(hass, frames, reference):
    async with setup_panel(hass, frames, {REF: reference}) as (entry, command):
        rows = panel_entities(hass, entry)
        assert interactive_keys(rows) == CAPTURE | CLOCK.keys()
        assert "bde_command_status" not in rows
        for key in CAPTURE:
            row = rows[key]
            assert row.domain == "button"
            assert row.entity_category == EntityCategory.DIAGNOSTIC
            assert row.disabled_by is None
        for key, (domain, disabled) in CLOCK.items():
            row = rows[key]
            assert row.domain == domain
            assert row.entity_category == EntityCategory.CONFIG
            assert row.disabled_by == disabled
        for key, domain in {
            "operating_mode": "sensor",
            "fan_level": "sensor",
            "target_temperature": "sensor",
            "intensive_ventilation": "binary_sensor",
        }.items():
            row = rows[key]
            assert row.domain == domain
            assert row.entity_category is None
            assert row.disabled_by is None
        for key in (
            "bde_eco_selection",
            "fan_level_comparison",
            "bde_boost_timer",
            "bde_boost_remaining",
        ):
            row = rows[key]
            assert row.domain == "sensor"
            assert row.entity_category is None
            assert row.disabled_by == DISABLED
        for key in ("controller_fan_level", "bde_operating_display", "bde_green_led"):
            assert rows[key].entity_category == EntityCategory.DIAGNOSTIC
            assert rows[key].disabled_by == DISABLED
        command.assert_not_awaited()


@pytest.mark.parametrize(
    ("right", "domain", "key", "current"),
    [
        ("mode", "select", "bde_control_mode", "comfort"),
        ("eco_level", "select", "bde_control_eco_level", "3"),
        ("target", "number", "bde_control_target", "21.0"),
        ("boost", "switch", "bde_control_boost", "off"),
    ],
)
async def test_p2_revocation_preserves_identity_and_status_across_reload(
    hass, frames, right, domain, key, current
):
    async with setup_panel(hass, frames, {REF: True}, expected_connections=2) as (
        entry,
        command,
    ):
        registry = er.async_get(hass)
        initial = panel_entities(hass, entry)
        mode = "eco_winter" if right == "eco_level" else "comfort"
        await edit(hass, entry, {GRANTS[right]: True})
        panel_state(entry.runtime_data, mode=mode)
        granted = panel_entities(hass, entry)
        controls = {key}
        if right == "boost":
            controls.add("bde_control_duration")
        assert granted.keys() - initial.keys() == controls | {"bde_command_status"}
        assert interactive_keys(granted) == CAPTURE | CLOCK.keys() | controls
        status = granted["bde_command_status"]
        assert status.domain == "sensor"
        assert status.entity_category == EntityCategory.DIAGNOSTIC
        assert status.disabled_by is None
        control = granted[key]
        assert control.domain == domain
        assert control.device_id is not None
        assert control.unique_id == f"panel_{key}"
        assert control.entity_category is None
        assert control.disabled_by is None
        assert (
            control.device_id == status.device_id == initial["operating_mode"].device_id
        )
        assert hass.states.is_state(control.entity_id, current)

        renamed = registry.async_update_entity(
            control.entity_id, new_entity_id=f"{domain}.custom_panel", name="Meine P2"
        )
        await hass.async_block_till_done()
        await edit(hass, entry, {GRANTS[right]: False})
        assert hass.states.is_state(renamed.entity_id, "unavailable")
        assert hass.states.is_state(initial["operating_mode"].entity_id, mode)
        assert command_state(hass) == ("idle", None)
        assert entry.runtime_data.application_bytes_sent == 0

        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert not entry.runtime_data.bde_permissions
        panel_state(entry.runtime_data, mode=mode)
        assert hass.states.is_state(initial["operating_mode"].entity_id, mode)
        state = hass.states.get(renamed.entity_id)
        assert state is None or state.state == "unavailable"
        assert command_state(hass) == ("idle", None)
        assert (
            panel_entities(hass, entry)["bde_command_status"].entity_id
            == status.entity_id
        )
        await edit(hass, entry, {GRANTS[right]: True})
        panel_state(entry.runtime_data, mode=mode)
        restored = panel_entities(hass, entry)[key]
        assert restored.entity_id == renamed.entity_id
        assert restored.unique_id == control.unique_id
        assert restored.name == "Meine P2"
        assert hass.states.is_state(restored.entity_id, current)
        assert entry.runtime_data.application_bytes_sent == 0
        command.assert_not_awaited()
