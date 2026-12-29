"""A matching last BDE response cannot rescue a superseded HA script step."""

import asyncio
import struct

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.hesp.bde_transaction import (
    BdeTransaction,
    FeedbackMismatch,
)
from tests.test_bde_control_entities import ids
from tests.test_bde_eco_observation import demand
from tests.test_bde_ha_replay import cycle
from tests.test_bde_receiver_latency import queued
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import COMFORT, ECO2, ECO3, frame, query, reply
from tests.test_bde_transaction_blocks import regular as regular
from tests.test_bde_window import _time


@pytest.mark.parametrize(
    "answer",
    [
        reply(0x191, 2),
        frame("124000", 0x192, b"\x03\x00"),
        reply(0x194, 21.0),
        reply(0x196, 3),
        reply(0x19A, False),
        frame("124000", 0x19D, b"\x03\x00"),
    ],
    ids=["mode", "controller", "target", "eco", "boost", "request"],
)
async def test_matching_but_undated_reply_vetoes_reserved_eco_change(
    panel, monkeypatch, answer
):
    session = panel.session
    reserve = session.journal.reserve

    async def interrupted(*args):
        await reserve(*args)
        await panel.receive(101, answer[:7])
        await panel.receive(102, answer[7:] + answer)
        # A second clear report must not restart this request.
        await panel.receive(103, b"".join(cycle(ECO3)) + reply(0x196, 3))

    monkeypatch.setattr(session.journal, "reserve", interrupted)
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError) as error:
            await panel.select(2)
    assert error.value.translation_key == "bde_control_aborted"
    assert session.status == session.journal.record.status == "aborted"
    assert session.journal.record.conflict is None
    assert session.confirmed == session.attempted == 0
    assert not session.blocked
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("key", "answer", "relevant"),
    [
        ("mode", reply(0x195, 30), False),
        ("mode", reply(0x196, 3), True),
        ("boost", reply(0x195, 30), True),
        ("boost", reply(0x196, 3), False),
        ("boost", reply(0x194, 21.0), True),
    ],
)
async def test_fragmented_reply_only_cancels_dependent_continuation(
    hass, panel, key, answer, relevant
):
    ctx = Context()
    if key == "mode":
        await _select_mode(hass, ctx)
        expected = "eco_winter"
    else:
        await panel.receive(101, b"".join(cycle(COMFORT)))
        await panel.receive(101.5, cycle(COMFORT)[53])
        await hass.services.async_call(
            "switch",
            "turn_off",
            {"entity_id": ids(hass)["boost"]},
            blocking=True,
            context=ctx,
        )
        expected = "off"
    await panel.receive(102, answer[:5])
    await panel.receive(103, answer[5:] + answer)
    if relevant:
        with pytest.raises(HomeAssistantError) as error:
            await _check(hass, ctx, key, expected)
        assert error.value.translation_key == "bde_result_missing"
    else:
        assert (await _check(hass, ctx, key, expected))["status"] == "unchanged"
    assert panel.session.command_status() == ("unchanged", key)
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("before", "after", "mode"),
    [(ECO3, COMFORT, "comfort"), (COMFORT, ECO3, "eco_winter")],
)
def test_mode_switch_requires_stored_three_throughout(regular, before, after, mode):
    # Protocol simulation only. The HA service still requires independent
    # evidence for preservation of both central permissions before switching.
    tx = BdeTransaction("mode", mode, _time(0))
    with pytest.raises(FeedbackMismatch) as error:
        tx.check_reservation(reply(0x196, 2))
    assert error.value.field == "eco_level"
    tx.check_reservation(reply(0x196, 3))
    exchanges = {
        4: (query(0x196), reply(0x196, 3)),
        5: (query(0x191), reply(0x191, before.mode)),
        6: (frame("314000", 0x191, bytes([after.mode, 0])), frame("13c000", 0x191)),
        7: (query(0x191), reply(0x191, after.mode)),
    }
    initial, final = cycle(before), cycle(after)
    for i in range(7 * 98 + 2):
        turn, pos = divmod(i, 98)
        outgoing = tx.feed((initial if turn < 6 else final)[pos], _time(i))
        if pos == 0 and turn in exchanges:
            request, response = exchanges[turn]
            assert outgoing == request
            assert tx.feed(response, _time(i) + 0.021) is None
        else:
            assert outgoing is None
    assert tx.confirmed
    tx.check_reservation(reply(0x196, 3), final=True)
    with pytest.raises(FeedbackMismatch) as error:
        tx.check_reservation(reply(0x196, 2), final=True)
    assert error.value.field == "eco_level"


@pytest.mark.parametrize("changed", [2, 4], ids=["other", "unsupported"])
@pytest.mark.parametrize("cut", [0, 7, 12], ids=["same-read", "split", "separate"])
async def test_stored_level_interruption_before_eco_follow_up(
    hass, panel, changed, cut
):
    """The documented mode → level sequence starts in Eco winter, fixed 3."""
    ctx = Context()
    await panel.receive(101, reply(0x196, 3))
    await _select_mode(hass, ctx)
    # The last reply agrees with demand, even if the stored choice changed.
    raw = reply(0x196, changed) + reply(0x196, 3)
    if cut:
        await panel.receive(102, raw[:cut])
    await panel.receive(103, raw[cut:])
    assert panel.state == "3" and panel.stored == 3
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx)
    assert error.value.translation_key == "bde_result_missing"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


async def test_matching_selection_allows_the_same_script_to_continue(hass, panel):
    ctx = Context()
    await _select_mode(hass, ctx)
    await panel.receive(101, reply(0x196, 3) * 2)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("new_reply", [False, True])
async def test_extra_same_demand_revokes_an_eco_continuation(hass, panel, new_reply):
    ctx = Context()
    await panel.receive(101, reply(0x196, 3))
    await _select_mode(hass, ctx)
    await panel.receive(102, demand(3) + (reply(0x196, 3) if new_reply else b""))
    assert panel.state == "3"
    assert panel.stored == (3 if new_reply else None)
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx)
    assert error.value.translation_key == "bde_result_missing"
    if not new_reply:
        await panel.receive(105, b"".join(cycle(ECO3)))
        assert panel.stored is None
        with pytest.raises(HomeAssistantError) as error:
            await panel.select(3)
        assert error.value.translation_key == "bde_control_eco_unknown"
        await panel.receive(106, reply(0x196, 3))
    await panel.select(3)
    assert panel.stored == 3
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


async def test_regular_eco_rotation_keeps_the_stored_choice(hass, panel):
    ctx = Context()
    await panel.receive(101, reply(0x196, 3))
    await _select_mode(hass, ctx)
    await panel.receive(105, b"".join(cycle(ECO3)))
    assert panel.stored == 3
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_backdated_reply_revokes_only_the_old_eco_continuation(
    hass, panel, monkeypatch
):
    ctx = Context()
    await panel.receive(101, reply(0x196, 3))
    await _select_mode(hass, ctx)
    await queued(panel.receive, monkeypatch, 100.9, reply(0x196, 3), 0.2)
    assert panel.stored is None
    await panel.receive(101.3, reply(0x196, 3))
    assert panel.stored == 3
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx)
    assert error.value.translation_key == "bde_result_missing"
    fresh = Context()
    await _select_mode(hass, fresh)
    assert (await _check(hass, fresh))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_extra_same_demand_during_reservation_cannot_be_undone(
    panel, monkeypatch
):
    session = panel.session
    reserve = session.journal.reserve
    await panel.receive(101, reply(0x196, 3))

    async def interrupted(*args):
        await reserve(*args)
        await panel.receive(102, demand(3) + reply(0x196, 3))

    monkeypatch.setattr(session.journal, "reserve", interrupted)
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError) as error:
            await panel.select(2)
    assert error.value.translation_key == "bde_control_aborted"
    assert session.status == session.journal.record.status == "aborted"
    assert session.attempted == 0
    panel.writer.write.assert_not_called()


async def test_staying_in_comfort_preserves_independent_eco_choice(hass, panel):
    ctx = Context()
    await panel.receive(101, b"".join(cycle(COMFORT)) + reply(0x196, 2))
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": ids(hass)["mode"], "option": "comfort"},
        blocking=True,
        context=ctx,
    )
    await panel.receive(102, reply(0x196, 2))
    assert (await _check(hass, ctx, "mode", "comfort"))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_new_stored_level_does_not_rewrite_confirmed_eco_result(hass, panel):
    ctx = Context()

    async def select(option):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": panel.entity, "option": str(option)},
            blocking=True,
            context=ctx,
        )

    panel.select = select
    await panel.transition(ECO3, ECO2)
    record = panel.session.journal.record
    assert record.status == "confirmed"
    await panel.receive(135, reply(0x196, 3) + reply(0x196, 2))
    assert panel.state == "2" and panel.stored == 2
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx, "eco_level", "2")
    assert error.value.translation_key == "bde_result_missing"
    assert panel.session.journal.record == record
    assert panel.writer.write.call_args_list == panel.expected


@pytest.mark.parametrize(
    ("key", "domain", "action", "options", "expected", "burst"),
    [
        (
            "target",
            "number",
            "set_value",
            {"value": 21.0},
            "21.0",
            reply(0x194, 20.5) + reply(0x194, 21.0),
        ),
        (
            "boost",
            "switch",
            "turn_off",
            {},
            "off",
            reply(0x19A, True) + reply(0x19A, False),
        ),
        ("boost", "switch", "turn_off", {}, "off", reply(0x195, 60) + reply(0x195, 30)),
    ],
)
async def test_restored_comfort_readback_stops_script(
    hass, panel, key, domain, action, options, expected, burst
):
    ctx = Context()
    room = frame("118000", 0x226, struct.pack("<f", 21.25))
    await panel.receive(101, b"".join(cycle(COMFORT)) + room)
    # Both operations require 0227 after the change from Eco to Comfort.
    await panel.receive(101.5, cycle(COMFORT)[53])
    await hass.services.async_call(
        domain,
        action,
        {"entity_id": ids(hass)[key], **options},
        blocking=True,
        context=ctx,
    )
    assert panel.session.command_status() == ("unchanged", key)
    await panel.receive(102, burst)
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx, key, expected)
    assert error.value.translation_key == "bde_result_missing"
    panel.writer.write.assert_not_called()
