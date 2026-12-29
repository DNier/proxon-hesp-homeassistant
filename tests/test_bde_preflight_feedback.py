"""A panel reply may precede the HA service call and its result guard."""

import struct
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests import test_bde_ha_replay as replay
from tests.test_bde_command_feedback import status
from tests.test_bde_control_entities import ALL, REF, command_state, create_entry, ids
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import BOOST, COMFORT, ECO3, frame, reply

ROOM = frame("118000", 0x226, struct.pack("<f", 21.25))


@pytest.mark.parametrize(("state", "expected"), [(COMFORT, "off"), (BOOST, "on")])
@pytest.mark.parametrize("conflict", ["other", "burst", "split", "damaged", "expires"])
async def test_recent_preset_conflict_blocks_only_a_boost_confirmation(
    hass, monkeypatch, tmp_path, state, expected, conflict
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, state, timers=True) as (
        session,
        writer,
        receive,
    ):

        async def repeat(ctx):
            await hass.services.async_call(
                "switch",
                f"turn_{expected}",
                {"entity_id": ids(hass)["boost"]},
                blocking=True,
                context=ctx,
            )

        preset = reply(0x195, 30)
        other = reply(0x195, 60)
        if conflict == "split":
            await receive(100.9, preset[:-1])
            await receive(101, preset[-1:])
        elif conflict == "damaged":
            await receive(101, preset[:-1] + bytes([preset[-1] ^ 1]))
        else:
            await receive(101, other + (preset if conflict == "burst" else b""))
        ctx = Context()
        with pytest.raises(HomeAssistantError) as error:
            await repeat(ctx)
        assert error.value.translation_key == "bde_control_panel_conflict"
        assert session.diagnostics()["panel_conflict"] == "duration"
        with pytest.raises(HomeAssistantError) as error:
            await _check(hass, ctx, "boost", expected)
        assert error.value.translation_key == "bde_result_missing"
        if conflict == "expires":
            for now in range(105, 132, 5):
                await receive(now, b"".join(replay.cycle(state)))
            with pytest.raises(HomeAssistantError):
                await repeat(Context())
            await receive(131, ROOM)
        else:
            await receive(102, preset)
        retry = Context()
        await repeat(retry)
        assert (await _check(hass, retry, "boost", expected))["status"] == "unchanged"
        assert session.journal.record is None
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("key", "changed", "expected", "service", "args"),
    [
        (
            "mode",
            reply(0x191, 2),
            "comfort",
            "select.select_option",
            {"option": "comfort"},
        ),
        ("boost", reply(0x19A, True), "off", "switch.turn_off", {}),
        ("target", reply(0x194, 20.5), "21.0", "number.set_value", {"value": 21.0}),
    ],
)
async def test_newer_direct_setting_vetoes_old_noop_and_automation(
    hass, monkeypatch, tmp_path, key, changed, expected, service, args
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        control = ids(hass)[key]

        async def request(context):
            await hass.services.async_call(
                *service.split("."),
                {"entity_id": control, **args},
                context=context,
                blocking=True,
            )

        await receive(101, ROOM + changed)
        ctx = Context()
        with pytest.raises(HomeAssistantError) as error:
            await request(ctx)
        assert error.value.translation_key == "bde_control_panel_conflict"
        assert command_state(hass) == ("refused", key)
        assert session.already_current is None
        with pytest.raises(HomeAssistantError) as error:
            await _check(hass, ctx, key, expected)
        assert error.value.translation_key == "bde_result_missing"

        # Another complete periodic update can settle the mismatch before
        # the 30-second panel diagnostics expire. Never retry the old call.
        await receive(105, b"".join(replay.cycle(COMFORT)) + ROOM)
        with pytest.raises(HomeAssistantError):
            await _check(hass, ctx, key, expected)
        retry = Context()
        await request(retry)
        assert (await _check(hass, retry, key, expected))["status"] == "unchanged"
        assert session.diagnostics()["panel_conflict"] is None
        assert session.journal.record is None
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("response", "cause"),
    [
        (reply(0x191, 3), "operating_mode"),
        (reply(0x191, 5), "operating_mode"),
        (reply(0x19A, True), "intensive_ventilation"),
        (reply(0x194, 20.5), "target_temperature"),
        (frame("124000", 0x19D, b"\x02\0"), "fan_level"),
        (frame("124000", 0x192, b"\x02\0"), "controller_fan_level"),
        (reply(0x196, 2), "eco_level"),
        (reply(0x191, 3)[:-1], "pending_input"),
        (reply(0x191, 3) + reply(0x191, 2), "operating_mode"),
    ],
)
async def test_mode_step_cannot_release_eco_follow_up_on_disagreement(
    hass, panel, response, cause
):
    await panel.receive(101, response)
    ctx = Context()
    with pytest.raises(HomeAssistantError) as error:
        await _select_mode(hass, ctx)
    assert error.value.translation_key == "bde_control_panel_conflict"
    assert panel.session.diagnostics()["panel_conflict"] == cause
    assert status(hass).attributes["refusal_reason"] == cause
    assert "missing_confirmation" not in status(hass).attributes
    assert "conflict" not in status(hass).attributes
    with pytest.raises(HomeAssistantError):
        await _check(hass, ctx)
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("cut", [0, 7])
async def test_conflict_survives_same_delivery_and_split_feedback(hass, panel, cut):
    direct = reply(0x191, 3)
    regular = ECO3.telemetry()[2][1]
    await panel.receive(101, direct + regular[:cut])
    if cut:
        await panel.receive(102, regular[cut:])
    with pytest.raises(HomeAssistantError):
        await _select_mode(hass, Context())
    await panel.receive(105, regular)
    ctx = Context()
    await _select_mode(hass, ctx)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_conflict_stops_new_change_before_the_journal(hass, panel, monkeypatch):
    reserve = AsyncMock(side_effect=AssertionError("unexpected journal write"))
    monkeypatch.setattr(panel.session.journal, "reserve", reserve)
    await panel.receive(101, reply(0x191, 3))
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(2)
    assert error.value.translation_key == "bde_control_panel_conflict"
    reserve.assert_not_called()
    panel.writer.write.assert_not_called()


async def test_matching_direct_reports_cannot_turn_into_a_blanket_block(hass, panel):
    await panel.receive(
        101,
        reply(0x191, 2)
        + reply(0x194, 21.0)
        + reply(0x19A, False)
        + frame("124000", 0x19D, b"\x03\0")
        + frame("124000", 0x192, b"\x03\0")
        + reply(0x196, 3),
    )
    ctx = Context()
    await _select_mode(hass, ctx)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_only_the_conflicting_source_can_settle_it(hass, panel):
    await panel.receive(101, reply(0x191, 3) + reply(0x19A, True))
    await panel.receive(102, ECO3.telemetry()[2][1])
    with pytest.raises(HomeAssistantError):
        await _select_mode(hass, Context())
    assert panel.session.diagnostics()["panel_conflict"] == "intensive_ventilation"
    await panel.receive(103, ECO3.telemetry()[4][1])
    ctx = Context()
    await _select_mode(hass, ctx)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("conflict", "matching", "source", "regular"),
    [
        (reply(0x191, 3), reply(0x191, 2), "operating_mode", 2),
        (frame("124000", 0x191, b"\x05\0"), reply(0x191, 2), "operating_mode", 2),
        (reply(0x19A, True), reply(0x19A, False), "intensive_ventilation", 4),
        (reply(0x194, 20.5), reply(0x194, 21.0), "target_temperature", 1),
        (
            frame("124000", 0x192, b"\x02\0"),
            frame("124000", 0x192, b"\x03\0"),
            "controller_fan_level",
            3,
        ),
        (
            frame("124000", 0x19D, b"\x02\0"),
            frame("124000", 0x19D, b"\x03\0"),
            "fan_level",
            5,
        ),
    ],
    ids=["mode", "invalid-mode", "boost", "target", "controller", "requested"],
)
async def test_second_direct_reply_cannot_clear_a_conflict(
    hass, panel, conflict, matching, source, regular
):
    session = panel.session
    await panel.receive(101, conflict)
    await panel.receive(102, matching)
    await panel.receive(103, matching)
    if source == "operating_mode":
        assert session.diagnostics()["panel_options"] is None
    with pytest.raises(HomeAssistantError) as error:
        await _select_mode(hass, Context())
    assert error.value.translation_key == "bde_control_panel_conflict"
    assert session.diagnostics()["panel_conflict"] == source
    await panel.receive(104, ECO3.telemetry()[regular][1])
    assert session.diagnostics()["panel_options"]["mode"] == "eco_winter"
    ctx = Context()
    await _select_mode(hass, ctx)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    assert session.journal.record is None
    panel.writer.write.assert_not_called()
