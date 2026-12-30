"""A withheld stop leaves the panel in charge of intensive ventilation."""

import asyncio
import json
from pathlib import Path

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_command_feedback import status
from tests.test_bde_control_entities import command_state
from tests.test_bde_ha_boost_transitions import PRESET, READ, BoostChange
from tests.test_bde_ha_replay import replay
from tests.test_bde_local_delay import sample
from tests.test_bde_operation_captures import prepare
from tests.test_bde_transaction import BOOST, COMFORT, TRIGGER, reply


@pytest.mark.parametrize("step", ["baseline", "set", "panel"])
async def test_failed_stop_after_confirmed_start(hass, monkeypatch, tmp_path, step):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT, timers=True) as peer:
        session, writer, receive = peer
        start = BoostChange(hass, *peer, COMFORT, BOOST)
        try:
            await prepare(start)
            await start.early_readback()
            await start.rotation(BOOST, converging=True)
            await start.confirmed()
            assert status(hass).attributes["boost_request"] == "on"
        finally:
            start.task.cancel()
            await asyncio.gather(start.task, return_exceptions=True)

        stop = BoostChange(
            hass, *peer, BOOST, COMFORT, initial_status=("confirmed", "boost")
        )
        stop.turn = start.turn
        stop.expected = start.expected.copy()
        try:
            await prepare(stop)
            assert status(hass).attributes["boost_request"] == "off"
            await stop.rotation(BOOST, PRESET, reply(0x195, 30))
            if step == "panel":
                # The panel reports OFF itself before HA can send the SET.
                await stop.rotation(COMFORT, READ, reply(0x19A, False))
            else:
                if step == "set":
                    await stop.rotation(BOOST, READ, reply(0x19A, True))
                at = 100 + stop.turn * 4.9
                if step == "set":
                    session._action.deadline = at + 23
                sample(session._lead, monkeypatch, at - 0.003)
                await receive(at, TRIGGER)
                stop.turn += 1
            with pytest.raises(HomeAssistantError) as err:
                await asyncio.wait_for(stop.task, 3)
        finally:
            stop.task.cancel()
            await asyncio.gather(stop.task, return_exceptions=True)
        assert command_state(hass) == ("aborted", "boost")
        assert status(hass).attributes["boost_request"] == "off"
        assert not session.blocked
        assert session.journal.record.status == "aborted"
        if step == "panel":
            assert err.value.translation_key == "bde_control_aborted"
            assert hass.states.is_state(stop.entity, "off")
        else:
            assert err.value.translation_key == "bde_control_boost_stop_aborted"
            assert session.diagnostics()["abort_step"] == step
            assert session.diagnostics()["abort_reason"] == "time_budget"
            assert hass.states.is_state(stop.entity, "on")
            for _ in range(3):
                await stop.rotation(BOOST)
            assert hass.states.is_state(stop.entity, "on")
        # A later manual stop updates telemetry only, never the aborted HA result.
        await stop.rotation(COMFORT)
        await hass.async_block_till_done()
        assert hass.states.is_state(stop.entity, "off")
        assert session.runtime.boost_status()["remaining_minutes"] == 0
        assert command_state(hass) == ("aborted", "boost")
        assert session.attempted == session.confirmed == 1
        assert writer.write.call_args_list == stop.expected
        writer.writelines.assert_not_called()


@pytest.mark.parametrize(
    "name", ["strings.json", "translations/de.json", "translations/en.json"]
)
def test_withheld_stop_guidance(name):
    path = Path("custom_components/proxon_hesp") / name
    strings = json.loads(path.read_text())
    labels = strings["exceptions"]
    message = labels["bde_control_boost_stop_aborted"]["message"]
    assert "BDE" in message
    assert message != labels["bde_control_unconfirmed"]["message"]
    assert message != labels["bde_control_aborted"]["message"]
    warning = labels["bde_control_boost_stop_unconfirmed"]["message"]
    assert "BDE" in warning and warning not in (
        message,
        labels["bde_control_unconfirmed"]["message"],
    )
    issue = strings["issues"]["bde_control_boost_stop_waiting"]
    assert "{name}" in issue["title"] and "BDE" in issue["description"]
    attrs = strings["entity"]["sensor"]["bde_command_status"]["state_attributes"]
    assert set(attrs["boost_request"]["state"]) == {"on", "off"}
    assert set(attrs["boost_observed"]["state"]) == {"on", "off"}
    binary = strings["entity"]["binary_sensor"]["intensive_ventilation"]
    feedback = binary["state_attributes"]
    switch = strings["entity"]["switch"]["bde_control_boost"]
    assert switch["state_attributes"].items() <= feedback.items()
    assert set(feedback["operating_limit"]["state"]) == {
        "missing",
        "mode",
        "compressor",
        "target",
        "level",
        "valves",
    }
