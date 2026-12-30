"""HA must show only the evidence belonging to this panel and request."""

import json
from pathlib import Path

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import CONF_P2_BINDING
from custom_components.proxon_hesp.p2_binding import binding_for
from tests import test_bde_ha_replay as replay
from tests.test_bde_command_attribution import panel as panel
from tests.test_bde_command_attribution import select
from tests.test_bde_command_feedback import status
from tests.test_bde_control_entities import ALL, REF, command_state, create_entry
from tests.test_bde_result import _check
from tests.test_bde_transaction import ECO3, reply


@pytest.mark.parametrize("old_status", ["aborted", "confirmed", "reconciled"])
async def test_old_gateway_does_not_hide_new_requests(
    hass, monkeypatch, tmp_path, old_status
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {})
    old = BdeJournal()
    await old.open(hass, entry)
    await old.reserve(entry, "boost", True, False)
    if old_status == "reconciled":
        await old.resolve("passive", False)
    else:
        await old.finish(old_status, None)
    # Model a permitted gateway move followed by explicit new consent.
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "host": "other.test"}
    )
    hass.config_entries.async_update_entry(
        entry, options={REF: True, **ALL, CONF_P2_BINDING: binding_for(entry)}
    )
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, ECO3) as (session, writer, receive):
        assert command_state(hass) == ("idle", None)
        await receive(101, reply(0x19A, 1))
        with pytest.raises(HomeAssistantError) as err:
            await select(hass, "mode", "comfort", Context())
        assert err.value.translation_key == "bde_control_panel_conflict"
        assert command_state(hass) == ("refused", "mode")
        assert "resolution" not in status(hass).attributes
        assert status(hass).attributes["refusal_reason"] == "intensive_ventilation"
        await receive(102, b"".join(replay.cycle(ECO3)))
        context = Context()
        await select(hass, "mode", "eco_winter", context)
        assert command_state(hass) == ("unchanged", "mode")
        assert (await _check(hass, context))["status"] == "unchanged"
        assert "missing_confirmation" not in status(hass).attributes
        assert session.journal.record == old.record
        writer.write.assert_not_called()


async def test_status_distinguishes_different_refusals_and_clears_on_new_result(
    panel, hass
):
    await panel.receive(100.5, reply(0x19A, 1))
    for key, option, reason in [
        ("mode", "comfort", "intensive_ventilation"),
        ("eco_level", "3", "eco_unknown"),
    ]:
        with pytest.raises(HomeAssistantError):
            await select(hass, key, option, Context())
        assert status(hass).attributes["refusal_reason"] == reason
        if key == "mode":
            await panel.receive(100.8, b"".join(replay.cycle(ECO3)))
    await panel.receive(101, reply(0x196, 3))
    await panel.select(3)
    assert status(hass).state == "unchanged"
    assert "refusal_reason" not in status(hass).attributes
    assert "conflict" not in status(hass).attributes
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "name", ["strings.json", "translations/de.json", "translations/en.json"]
)
def test_status_detail_labels_cover_all_supported_values(name):
    strings = json.loads((Path("custom_components/proxon_hesp") / name).read_text())
    attrs = strings["entity"]["sensor"]["bde_command_status"]["state_attributes"]
    expected = {
        "abort_step": {"prerequisite", "baseline", "set", "readback"},
        "abort_reason": {
            "previous_processing",
            "no_empty_sample",
            "timing_order",
            "pending_input",
            "transport_not_ready",
            "time_budget",
            "no_window",
        },
        "refusal_reason": {
            "duration",
            "mode_preservation",
            "eco_unknown",
            "pending_input",
            "operating_mode",
            "intensive_ventilation",
            "target_temperature",
            "fan_level",
            "controller_fan_level",
            "eco_level",
            "fan_controls",
        },
        "missing_confirmation": {
            "unknown",
            "acknowledgement",
            "readback",
            "cyclic_values",
        },
        "resolution": {"panel", "manual", "passive"},
    }
    for key, labels in expected.items():
        assert attrs[key]["name"]
        assert set(attrs[key]["state"]) == labels
        assert all(attrs[key]["state"].values())
