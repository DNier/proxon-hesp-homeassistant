"""Run the documented automation actions in HA with simulated P2 traffic."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Context, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.script import Script, async_validate_actions_config

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.switch import BdeBoost
from tests.test_bde_control_entities import command_state, ids
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import BOOST, COMFORT, frame, reply

DOC = Path(__file__).parents[1] / "docs" / "BDE_AUTOMATION.md"
EXAMPLE = yaml.safe_load(DOC.read_text().split("```yaml\n")[1].split("```")[0])


def status_id(hass):
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "panel_bde_command_status"
    )


async def run(hass, context, target=None):
    """Only substitute the local IDs and target, then append a marker action."""
    actions = deepcopy(EXAMPLE["actions"])
    actions[0]["variables"].update(
        bde_schalter=ids(hass)["boost"], bde_status=status_id(hass)
    )
    if target is not None:
        actions[0]["variables"]["bde_ziel"] = target
    actions.append({"variables": {"continued": True}})
    sequence = await async_validate_actions_config(hass, cv.SCRIPT_SCHEMA(actions))
    script = Script(
        hass,
        sequence,
        "P2",
        "automation",
        script_mode=EXAMPLE["mode"],
        log_exceptions=False,
    )
    result = await script.async_run(context=context)
    return result.variables.get("continued", False)


@pytest.fixture
def calls(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    seen = []

    @callback
    def observe(event):
        if event.data["domain"] == "switch":
            seen.append((event.data["service"], event.context.id))

    unsubscribe = hass.bus.async_listen(EVENT_CALL_SERVICE, observe)
    try:
        yield seen
    finally:
        unsubscribe()


@pytest.mark.parametrize("before,after", [(COMFORT, BOOST), (BOOST, COMFORT)])
@pytest.mark.parametrize("reversal", [False, True], ids=["confirmed", "reversed"])
async def test_script_waits_for_its_own_confirmation(
    hass, monkeypatch, calls, before, after, reversal
):
    async with replay(hass, monkeypatch, before) as (session, writer, receive):
        target = "on" if after.boost else "off"
        opposite = "off" if after.boost else "on"
        context = Context()
        task = asyncio.create_task(run(hass, context, target))
        try:
            async with asyncio.timeout(5):
                while session._action is None:
                    if task.done():
                        await task
                        pytest.fail("The documented actions stopped before the request")
                    await asyncio.sleep(0)
                exchanges = {
                    4: reply(0x195, 30),
                    5: reply(0x19A, before.boost),
                    6: ACK,
                    7: reply(0x19A, after.boost),
                }
                lagging = replace(after, controller=before.level)
                for turn in range(8):
                    state = before if turn < 6 else lagging
                    for index, raw in enumerate(cycle(state)):
                        offset = (index // 2 * 100 + index % 2 * 80) / 1000
                        at = 100 + turn * 4.9 + offset
                        await receive(at, raw)
                        if index == 0 and turn in exchanges:
                            await receive(at + 0.021, exchanges[turn])
                assert hass.states.is_state(ids(hass)["boost"], target)
                assert command_state(hass) == ("confirming", "boost")
                assert not task.done()
                # Another automation must not intervene during delayed 0208.
                assert not await run(hass, Context(), opposite)
                final = cycle(after)
                if reversal:
                    final[67:] = cycle(before)[67:]
                await receive(100 + 8 * 4.9, b"".join(final))
                if reversal:
                    with pytest.raises(HomeAssistantError) as error:
                        await task
                    assert error.value.translation_key == (
                        "bde_control_boost_stop_unconfirmed"
                        if before.boost
                        else "bde_control_unconfirmed"
                    )
                else:
                    assert await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        status = hass.states.get(status_id(hass))
        assert status.context.id == context.id
        assert [c.args[0] for c in writer.write.call_args_list] == [
            PRESET,
            READ,
            frame("314000", 0x19A, bytes([after.boost])),
            READ,
        ]
        assert calls == [(f"turn_{target}", context.id)]
        if reversal:
            assert command_state(hass) == ("unconfirmed", "boost")
            assert session.blocked
            switch = hass.states.get(ids(hass)["boost"])
            assert switch.state == opposite and switch.attributes["write_blocked"]
            return

        # A previous success must not let the next step run if HA would skip
        # the opposite service call because the switch is now unavailable.
        assert command_state(hass) == ("confirmed", "boost")
        # The documentation's local guard consumed the one-shot result.
        assert session.consume_result(context, "boost", target) is None
        await receive(145, b"".join(cycle(replace(after, rpm=3000.0))))
        assert hass.states.is_state(ids(hass)["boost"], target)
        # A running compressor is permitted. Leaving Comfort invalidates
        # the switch independently of the earlier successful action.
        await receive(146, frame("118000", 0x020A, b"\x02\0"))
        assert hass.states.is_state(ids(hass)["boost"], "unavailable")
        assert not await run(hass, context, opposite)
        assert command_state(hass) == ("confirmed", "boost")
        assert len(calls) == 1 and writer.write.call_count == 4


@pytest.mark.parametrize("target", ["off", "invalid"])
async def test_no_attempt_for_satisfied_or_invalid_target(
    hass, monkeypatch, calls, target
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        assert not await run(hass, Context(), target)
        assert not calls and session.journal.record is None
        writer.write.assert_not_called()


async def test_panel_change_during_reservation_stops_script(hass, monkeypatch, calls):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        reserve = session.journal.reserve
        context = Context()

        async def panel_start(*args):
            await reserve(*args)
            await receive(101, b"".join(cycle(BOOST)))

        monkeypatch.setattr(session.journal, "reserve", panel_start)
        with pytest.raises(HomeAssistantError) as error:
            await run(hass, context)
        assert error.value.translation_key == "bde_control_aborted"
        assert command_state(hass) == ("aborted", "boost")
        assert hass.states.get(status_id(hass)).context.id == context.id
        assert hass.states.is_state(ids(hass)["boost"], "on")
        assert calls == [("turn_on", context.id)]
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    "conflict",
    ["other_context", "opposite", "other_setting", "stale_same_context", "same_state"],
)
async def test_successful_service_return_is_not_confirmation(
    hass, monkeypatch, calls, conflict
):
    """Simulate competing feedback after dispatch, before the final condition."""
    async with replay(hass, monkeypatch, COMFORT) as (_, writer, _):
        context = Context()
        status = status_id(hass)
        if conflict == "stale_same_context":
            hass.states.async_set(
                status, "confirmed", {"setting": "boost"}, context=context
            )

        async def intervene(self, **kwargs):
            if conflict != "opposite":
                hass.states.async_set(self.entity_id, "on")
            if conflict != "stale_same_context":
                hass.states.async_set(
                    status,
                    "confirmed",
                    {"setting": "target" if conflict == "other_setting" else "boost"},
                    context=Context() if conflict == "other_context" else context,
                )

        monkeypatch.setattr(BdeBoost, "async_turn_on", intervene)
        with pytest.raises(HomeAssistantError) as error:
            await run(hass, context)
        assert error.value.translation_key == "bde_result_missing"
        assert calls == [("turn_on", context.id)]
        assert hass.states.is_state(
            ids(hass)["boost"], "off" if conflict == "opposite" else "on"
        )
        assert command_state(hass) == (
            "confirmed",
            "target" if conflict == "other_setting" else "boost",
        )
        writer.write.assert_not_called()
