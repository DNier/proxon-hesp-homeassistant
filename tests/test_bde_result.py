"""Run the documented automation on HA with an isolated P2 byte stream."""

import asyncio
import json
import re
import struct
from copy import deepcopy
from pathlib import Path

import pytest
import voluptuous as vol
import yaml
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector, service
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.setup import async_setup_component

from custom_components.proxon_hesp.const import DOMAIN
from tests import test_bde_ha_replay as replay
from tests.test_bde_automation import DOC
from tests.test_bde_control_entities import ALL, REF, command_state, create_entry, ids
from tests.test_bde_eco_action_ha import READ, EcoPanel
from tests.test_bde_transaction import COMFORT, COOLER, ECO2, ECO3, frame, reply

EXAMPLE = yaml.safe_load(DOC.read_text().split("```yaml\n")[2].split("```")[0])


@pytest.fixture
async def panel(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, ECO3, timers=True) as (
        session,
        writer,
        receive,
    ):
        yield EcoPanel(hass, session, writer, receive)
        writer.writelines.assert_not_called()


async def _check(hass, context, key="mode", expected="eco_winter"):
    return await hass.services.async_call(
        DOMAIN,
        "require_bde_result",
        {"control": ids(hass)[key], "expected": expected},
        blocking=True,
        return_response=True,
        context=context,
    )


async def _select_mode(hass, context):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": ids(hass)["mode"], "option": "eco_winter"},
        blocking=True,
        context=context,
    )


@pytest.mark.parametrize(
    "when", ["before_check", "skipped", "during", "after", "confirmed", "unchanged"]
)
async def test_script_never_continues_after_panel_override(hass, panel, when):
    completed = []
    context = Context()
    entities = ids(hass)
    burst_complete = asyncio.Event()
    receive = panel.receive

    async def track_burst(at, raw):
        await receive(at, raw)
        if panel.turn == 6 and raw == replay.cycle(ECO2)[-1]:
            burst_complete.set()

    panel.receive = track_burst

    async def comfort(call):
        await panel.receive(
            140 if when == "after" else 105, b"".join(replay.cycle(COMFORT))
        )

    async def done(call):
        completed.append(call.data["result"])

    async def finish_rotation(call):
        # The synthetic transport feeds a new telegram on every loop turn.
        # Let it complete the scripted burst before the next panel event.
        await burst_complete.wait()

    hass.services.async_register("fake_panel", "finish_rotation", finish_rotation)
    hass.services.async_register("fake_panel", "comfort", comfort)
    hass.services.async_register("fake_panel", "done", done)

    async def run(option):
        assert option == 2
        actions = deepcopy(EXAMPLE["actions"])
        actions[0]["variables"].update(
            bde_modus=entities["mode"], bde_stufe=entities["eco_level"]
        )
        interrupt = {"before_check": 3, "skipped": 4, "after": 5}.get(when)
        if interrupt:
            actions.insert(interrupt, {"action": "fake_panel.comfort"})
        if when in ("confirmed", "after"):
            actions.insert(5, {"action": "fake_panel.finish_rotation"})
        actions.append(
            {
                "action": "fake_panel.done",
                "data": {"result": "{{ bde_ergebnis.status }}"},
            }
        )
        sequence = await async_validate_actions_config(hass, cv.SCRIPT_SCHEMA(actions))
        script = Script(
            hass,
            sequence,
            "P2",
            "automation",
            script_mode=EXAMPLE["mode"],
            log_exceptions=False,
        )
        await script.async_run(context=context)

    panel.select = run
    if when == "confirmed":
        await panel.transition(ECO3, ECO2)
        assert completed == ["confirmed"] and panel.session.confirmed == 1
        assert panel.session.sent_bytes == sum(len(c.args[0]) for c in panel.expected)
    elif when == "unchanged":
        # The mode selector requires stage 3. Exercise an already-satisfied
        # Eco request independently, with direct evidence for the saved choice.
        await panel.receive(101, reply(0x196, 3))
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": panel.entity, "option": "3"},
            blocking=True,
            context=context,
        )
        assert await _check(hass, context, "eco_level", "3") == {
            "setting": "eco_level",
            "value": "3",
            "status": "unchanged",
        }
        panel.writer.write.assert_not_called()
    else:
        with pytest.raises(HomeAssistantError) as error:
            if when in ("during", "after"):
                await panel.transition(
                    ECO3, ECO2, conflict="mode" if when == "during" else None
                )
            else:
                await run(2)
        assert error.value.translation_key == (
            "bde_control_aborted" if when == "during" else "bde_result_missing"
        )
        assert not completed
        if when == "during":
            panel.writer.write.assert_called_once_with(READ)
            assert command_state(hass) == ("aborted", "eco_level")
        elif when == "after":
            assert panel.session.confirmed == 1
            assert panel.writer.write.call_args_list == panel.expected
        else:
            panel.writer.write.assert_not_called()
        assert hass.states.is_state(entities["mode"], "comfort")
    with pytest.raises(HomeAssistantError):
        await _check(hass, context, "eco_level", "2")


async def test_own_context_only_and_no_second_confirmation(hass, panel):
    context = Context()
    await _select_mode(hass, context)
    with pytest.raises(HomeAssistantError):
        await _check(hass, Context())
    with pytest.raises(Unauthorized):
        await _check(hass, Context(user_id="missing"))
    assert await _check(hass, context) == {
        "status": "unchanged",
        "setting": "mode",
        "value": "eco_winter",
    }
    with pytest.raises(HomeAssistantError):
        await _check(hass, context)
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "event",
    [
        "old",
        "lost",
        "wrong_value",
        "wrong_control",
        "changed_back",
        "single_read",
        "direct",
        "new_context",
        "denied",
        "partial",
    ],
)
async def test_result_does_not_survive_loss_of_evidence(hass, panel, event):
    ctx = Context()
    await _select_mode(hass, ctx)
    key, expected = "mode", "eco_winter"
    if event == "lost":
        await panel.receive(101, None)
    elif event == "wrong_value":
        expected = "comfort"
    elif event == "wrong_control":
        key, expected = "eco_level", "3"
    elif event == "old":
        await panel.receive(130, b"".join(replay.cycle(ECO3)))
    elif event == "changed_back":
        await panel.receive(105, b"".join(replay.cycle(COMFORT)))
        await panel.receive(110, b"".join(replay.cycle(ECO3)))
    elif event == "single_read":
        await panel.receive(105, b"".join(replay.cycle(COMFORT) + replay.cycle(ECO3)))
    elif event == "direct":
        await panel.receive(105, reply(0x191, 3) + reply(0x191, 2))
    elif event == "new_context":
        await _select_mode(hass, Context())
    elif event == "partial":
        await panel.receive(105, reply(0x191, 3)[:-1])
    else:
        permissions = panel.session.permissions
        panel.session.configure(frozenset())
        panel.session.configure(permissions)
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx, key, expected)
    assert error.value.translation_key == "bde_result_missing"
    panel.writer.write.assert_not_called()


async def test_user_must_have_control_permission_even_for_result(
    hass, panel, hass_read_only_user, hass_admin_user
):
    user = Context(user_id=hass_admin_user.id)
    await _select_mode(hass, user)
    with pytest.raises(Unauthorized):
        await _check(hass, Context(user_id=hass_read_only_user.id))
    assert (await _check(hass, user))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("old_target", [False, True])
async def test_boost_waits_for_a_comfort_target_after_eco(hass, panel, old_target):
    frames = replay.cycle(COMFORT)
    await panel.receive(
        105,
        b"".join(f for i, f in enumerate(frames) if old_target or i != 53),
    )
    control = ids(hass)["boost"]
    # Even a 21 °C target in this batch precedes the return to Comfort.
    assert hass.states.get(control).state == "off"
    assert hass.states.get(control).attributes["write_blocked"]
    previous = Context()
    with pytest.raises(HomeAssistantError):
        await panel.session.runtime.async_bde_control("boost", False, context=previous)
    await panel.receive(105.5, frames[53])
    assert hass.states.get(control).state == "off"
    with pytest.raises(HomeAssistantError):
        await _check(hass, previous, "boost", "off")
    ctx = Context()
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": control}, blocking=True, context=ctx
    )
    assert (await _check(hass, ctx, "boost", "off"))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_target_matches_degrees_celsius_without_a_second_query(hass, panel):
    ctx = Context()
    await panel.receive(
        105,
        b"".join(replay.cycle(COMFORT))
        + frame("118000", 0x226, struct.pack("<f", 21.25)),
    )
    # The first 0227 preceded the change from Eco to Comfort.
    await panel.receive(105.5, replay.cycle(COMFORT)[53])
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": ids(hass)["target"], "value": 21.0},
        blocking=True,
        context=ctx,
    )
    assert await _check(hass, ctx, "target", "21.0") == {
        "setting": "target",
        "status": "unchanged",
        "value": "21.0",
    }
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("cut", list(range(1, 12)))
async def test_split_direct_counter_report_prevents_a_follow_up(hass, panel, cut):
    ctx = Context()
    await _select_mode(hass, ctx)
    raw = reply(0x191, 3)
    await panel.receive(101, raw[:cut])
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx)
    assert error.value.translation_key == "bde_result_missing"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("fault", ["closed", "error", "buffered"])
async def test_receiver_changes_before_the_follow_up(hass, panel, fault):
    ctx = Context()
    await _select_mode(hass, ctx)
    reader = panel.session.runtime._reader
    if fault == "closed":
        reader.feed_eof()
    elif fault == "error":
        reader.set_exception(ConnectionResetError())
    else:
        reader.feed_data(reply(0x191, 3))
    assert panel.session.consume_result(ctx, "mode", "eco_winter") is None
    panel.writer.write.assert_not_called()


def test_bde_result_uses_only_existing_entities_and_localized_fields():
    base = Path("custom_components/proxon_hesp")
    description = yaml.safe_load((base / "services.yaml").read_text())
    fields = description["require_bde_result"]["fields"]
    assert fields["control"]["selector"]["entity"]["filter"] == [
        {"integration": DOMAIN, "domain": ["select", "switch", "number"]}
    ]
    assert all(field["required"] for field in fields.values())
    for field in fields.values():
        selector.selector(field["selector"])
    expected = fields["expected"]["selector"]["select"]
    assert all(
        re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)*", key) for key in expected["options"]
    )
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        language = json.loads((base / name).read_text())
        assert set(language["services"]["require_bde_result"]["fields"]) == set(fields)
        assert set(language["selector"][expected["translation_key"]]["options"]) == set(
            expected["options"]
        )
        assert language["exceptions"]["bde_result_missing"]["message"]


async def test_result_schema_normalizes_all_panel_choices(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    schema = hass.services.async_services_for_domain(DOMAIN)[
        "require_bde_result"
    ].schema
    targets = [f"{i / 2:.1f}" for i in range(36, 61)]
    aliases = {f"target_{value.replace('.', '_')}": value for value in targets}
    actions = (await service.async_get_all_descriptions(hass))[DOMAIN]
    fields = actions["require_bde_result"]["fields"]
    options = fields["expected"]["selector"]["select"]["options"]
    assert set(options) == {
        "on",
        "off",
        "1",
        "2",
        "3",
        "4",
        "comfort",
        "eco_winter",
        "eco_summer",
        "stove",
        *aliases,
    }
    for value in [*options, *targets]:
        data = schema({"control": "number.target", "expected": value})
        assert data["expected"] == aliases.get(value, value)
    for invalid in ("17.5", "20.25", "30.5", "target_31_0", "auto", True):
        with pytest.raises(vol.Invalid):
            schema({"control": "number.target", "expected": invalid})


@pytest.mark.parametrize(
    "state,option", [(COMFORT, "target_21_0"), (COOLER, "target_20_5")]
)
async def test_temperature_selector_and_yaml_have_the_same_result(
    hass, monkeypatch, tmp_path, state, option
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, state) as (_, writer, receive):
        await receive(101, frame("118000", 0x226, struct.pack("<f", 21.25)))
        for expected in (option, str(state.target)):
            context = Context()
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": ids(hass)["target"], "value": state.target},
                blocking=True,
                context=context,
            )
            assert await _check(hass, context, "target", expected) == {
                "setting": "target",
                "status": "unchanged",
                "value": str(state.target),
            }
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
