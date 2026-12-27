"""Scheduled and inherited button actions must never count as a direct press."""

from datetime import timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.proxon_hesp.const import (
    CONF_AUTO_CLOCK_SYNC,
    CONF_CAPTURE_DURATION,
    CONF_EVENT_CAPTURE,
    DOMAIN,
)
from custom_components.proxon_hesp.hesp.calendar import calendar_frame, calendar_payload
from tests.test_auto_clock_sync import (
    BERLIN_SPRING,
    calendar_response,
    configured_switch,
    fire_time,
)
from tests.test_config_flow import INPUT
from tests.test_dst_clock_blueprint import AUTOMATION, BLUEPRINT, SOURCE
from tests.test_endpoint_ownership import configure

DUE = BERLIN_SPRING.astimezone(ZoneInfo("Europe/Berlin"))
BEFORE = DUE - timedelta(hours=1)


def clock_entities(hass, entry):
    registry = er.async_get(hass)
    return {
        label: registry.async_get_entity_id(
            platform, DOMAIN, f"{entry.unique_id}_{key}"
        )
        for label, platform, key in (
            ("clock_sensor", "sensor", "device_datetime"),
            ("sync_button", "button", "clock_sync"),
        )
    }


@pytest.mark.parametrize(
    ("legacy", "pair", "move", "prior_alignment"),
    [
        (False, False, None, None),
        (False, True, None, None),
        (True, False, None, None),
        (True, True, None, None),
        (True, True, {"port": 4296}, None),
        (True, True, {"host": "replacement.test"}, None),
        (False, True, None, True),
        (False, True, None, False),
        (True, True, None, True),
        (True, True, None, False),
    ],
)
async def test_imported_blueprint_uses_real_button(
    hass, freezer, tmp_path, legacy, pair, move, prior_alignment
):
    # Recreate the 0.18.1 action condition. No Git
    # history or user blueprint directory is required in a source checkout.
    yaml = SOURCE.read_text()
    if legacy:
        yaml = yaml.replace(
            "and state_attr(sync_button, 'blueprint_ready') is sameas true", ""
        )
        yaml = yaml.replace(
            "'confirmed', 'aborted', 'unconfirmed'", "'confirmed', 'unconfirmed'"
        ).replace(
            "and (button_status != 'unconfirmed' or "
            "state_attr(sync_button, 'automatic_paused') is sameas false)",
            "",
        )
        assert "blueprint_ready" not in yaml and "automatic_paused" not in yaml
    path = tmp_path / "blueprints" / "automation" / BLUEPRINT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml)
    async with configured_switch(
        hass,
        freezer,
        start=BERLIN_SPRING - timedelta(seconds=5),
        calendar=BEFORE,
        clock_entities=True,
        pair=pair,
    ) as (entry, _, streams):
        reader, writer = streams[0]
        writer.write.side_effect = lambda frame: reader.feed_data(
            calendar_response(frame[8:12])
        )
        runtime = entry.runtime_data
        ids = clock_entities(hass, entry)
        assert hass.states.is_state(
            ids["clock_sensor"], BEFORE.strftime("%Y-%m-%dT%H:%M")
        )
        if prior_alignment is not None:
            # Simulate the saved outcome of a different day's interruption.
            journal = runtime.clock.journal
            await journal.reserve(entry, DUE - timedelta(days=2), "reconnect")
            await journal.resolve(aligned=prior_alignment)
            runtime.clock_sync_status = journal.record.status
            runtime._notify_diagnostics()
            assert runtime.clock_sync_status == "unconfirmed"
        assert hass.states.get(ids["sync_button"]).attributes["blueprint_ready"] is (
            pair and prior_alignment is not False
        )
        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": [
                    {
                        "alias": "DST clock sync test",
                        "id": "dst_clock_sync_test",
                        "use_blueprint": {"path": BLUEPRINT, "input": ids},
                    }
                ]
            },
        )
        await hass.async_block_till_done()
        try:
            assert hass.states.is_state(AUTOMATION, "on")
            if move:
                # The old automation still targets the same entity IDs. Give
                # the replacement a valid pair so only the profile blocks it.
                with patch("custom_components.proxon_hesp.config_flow.probe") as probe:
                    result = await configure(hass, {**INPUT, **move}, entry)
                    assert result["step_id"] == "p2_capture_backup"
                    probe.assert_not_awaited()
                    result = await hass.config_entries.flow.async_configure(
                        result["flow_id"], {"saved": True}
                    )
                    probe.assert_awaited_once()
                    await hass.async_block_till_done()
                assert result["reason"] == "reconfigure_successful"
                assert len(streams) == 2 and entry.runtime_data is not runtime
                assert clock_entities(hass, entry) == ids
                freezer.move_to(BERLIN_SPRING - timedelta(seconds=1))
                streams[1][1].write.side_effect = lambda frame: streams[1][0].feed_data(
                    calendar_response(frame[8:12])
                )
                streams[1][0].feed_data(calendar_response(calendar_payload(BEFORE)))
                await hass.async_block_till_done()
            await fire_time(hass, freezer, BERLIN_SPRING)
            if move:
                for _, endpoint_writer in streams:
                    endpoint_writer.write.assert_not_called()
                assert entry.options == {
                    CONF_CAPTURE_DURATION: 120,
                    CONF_EVENT_CAPTURE: True,
                }
                assert hass.states.is_state(ids["sync_button"], "unavailable")
                assert not entry.runtime_data.clock.blueprint_ready
                assert entry.runtime_data.clock.journal.record is None
                with pytest.raises(HomeAssistantError, match="unverified_profile"):
                    await entry.runtime_data.sync_clock()
                streams[1][1].write.assert_not_called()
            elif prior_alignment is False:
                writer.write.assert_not_called()
                assert runtime.clock.journal.automatic_paused
                assert runtime.clock_sync_status == "unconfirmed"
            elif pair:
                writer.write.assert_called_once_with(calendar_frame(DUE))
                assert runtime.clock_sync_status == "confirmed"
                assert runtime.clock.journal.record.source == "scheduled_button"
                assert runtime.clock.journal.automatic_attempted(DUE)
                assert not runtime.clock.blueprint_ready
            else:
                writer.write.assert_not_called()
                assert runtime.clock.journal.record is None
                if legacy:
                    assert runtime.clock.last_check["source"] == "scheduled_button"
                    assert runtime.clock.last_check["result"] == "waiting_for_calendar"
                else:
                    assert runtime.clock.last_check is None
        finally:
            await hass.services.async_call(
                "automation", "turn_off", {"entity_id": AUTOMATION}, blocking=True
            )


@pytest.fixture
def hass_config_dir(tmp_path):
    return str(tmp_path)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("other_time", "unexpected_dst_offset"),
        ("wrong_direction", "unexpected_dst_offset"),
        ("already_scheduled", "builtin_schedule_enabled"),
        ("uncertain", "previous_attempt_not_confirmed"),
        ("inherited_user", "waiting_for_calendar"),
        ("enable_while_saving", "state_changed"),
    ],
)
async def test_indirect_press_rechecks_eligibility(
    hass, freezer, hass_admin_user, monkeypatch, case, reason
):
    start = (
        BERLIN_SPRING + timedelta(minutes=1) if case == "other_time" else BERLIN_SPRING
    )
    async with configured_switch(
        hass,
        freezer,
        start=start,
        calendar=DUE + timedelta(hours=1) if case == "wrong_direction" else BEFORE,
        enabled=case == "already_scheduled",
        pair=case != "inherited_user",
        clock_entities=True,
    ) as (entry, _, streams):
        runtime = entry.runtime_data
        clock = runtime.clock
        if case == "uncertain":
            runtime.clock_sync_status = "unconfirmed"
            assert not clock.blueprint_ready
        if case == "enable_while_saving":
            reserve = clock.journal.reserve

            async def change_schedule(*args):
                await reserve(*args)
                hass.config_entries.async_update_entry(
                    entry, options={**entry.options, CONF_AUTO_CLOCK_SYNC: True}
                )

            monkeypatch.setattr(clock.journal, "reserve", change_schedule)
        context = (
            Context(user_id=hass_admin_user.id, parent_id=Context().id)
            if case == "inherited_user"
            else Context()
        )
        with pytest.raises(HomeAssistantError, match=reason):
            await hass.services.async_call(
                "button",
                "press",
                {"entity_id": clock_entities(hass, entry)["sync_button"]},
                blocking=True,
                context=context,
            )
        streams[0][1].write.assert_not_called()
        if case == "enable_while_saving":
            assert clock.journal.record.status == "aborted"
        else:
            assert clock.journal.record is None
