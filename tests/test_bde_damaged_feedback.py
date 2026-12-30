"""Damaged feedback cannot qualify or silently preserve an HA operation."""

import asyncio

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_control_entities import ALL, REF, edit, ids
from tests.test_bde_ha_replay import cycle
from tests.test_bde_invalid_inputs import ROOM
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import COMFORT, ECO3, frame, reply

ECO = cycle(ECO3)
MODE, TARGET, FLAG = reply(0x191, 3), reply(0x194, 20.5), reply(0x19A, True)
STORED, DURATION = reply(0x196, 2), reply(0x195, 30)
DIRECT = {
    "0191": (MODE, 59),
    "0192": (frame("124000", 0x192, b"\x02\0"), 66),
    "0194": (TARGET, 53),
    "019a": (FLAG, 67),
    "019d": (frame("124000", 0x19D, b"\x02\0"), 69),
}
CYCLIC = {
    "006c": 31,
    "051c": 34,
    "0227": 53,
    "020a": 59,
    "0208": 66,
    "01f8": 67,
    "00e1": 69,
    "00d7": 76,
}
SAMPLES = {**DIRECT, **{k: (ECO[i], i) for k, i in CYCLIC.items()}}


def damaged(raw, kind="checksum"):
    if kind == "length":
        return raw[:7] + bytes([raw[7] ^ 2]) + raw[8:]
    return raw[:-1] + bytes([raw[-1] ^ 1])


async def no_result(hass, context, *args):
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, context, *args)
    assert error.value.translation_key == "bde_result_missing"


@pytest.mark.parametrize("kind", ["checksum", "length"])
@pytest.mark.parametrize("source", SAMPLES)
async def test_bad_feedback_vetoes_old_mode_baseline(hass, panel, source, kind):
    raw, pos = SAMPLES[source]
    session = panel.session
    # Use the runtime directly because HA might silently skip an unavailable entity.
    await panel.receive(101, damaged(raw, kind))
    ctx = Context()
    with pytest.raises(HomeAssistantError):
        await session.runtime.async_bde_control("mode", "eco_winter", context=ctx)
    await panel.receive(102, ECO[pos])
    await no_result(hass, ctx)
    fresh = Context()
    await _select_mode(hass, fresh)
    assert (await _check(hass, fresh))["status"] == "unchanged"
    assert session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("source", SAMPLES)
async def test_bad_feedback_revokes_continuation_even_with_repair(hass, panel, source):
    raw, pos = SAMPLES[source]
    ctx = Context()
    await _select_mode(hass, ctx)
    await panel.receive(101, damaged(raw) + ECO[pos])
    await no_result(hass, ctx)
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "raw",
    [MODE, ECO[59], ECO[31], ECO[76], STORED],
    ids=["0191", "020a", "006c", "00d7", "0196"],
)
async def test_damaged_feedback_cancels_reserved_eco_change(panel, monkeypatch, raw):
    session = panel.session
    reserve = session.journal.reserve

    async def interrupted(*args):
        await reserve(*args)
        await panel.receive(101, damaged(raw) + b"".join(ECO) + reply(0x196, 3))
        assert session.pending.done()

    monkeypatch.setattr(session.journal, "reserve", interrupted)
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError) as error:
            await panel.select(2)
    assert error.value.translation_key == "bde_control_aborted"
    assert session.status == session.journal.record.status == "aborted"
    assert session.attempted == session.confirmed == 0
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("kind", ["checksum", "length"])
async def test_damaged_eco_reply_needs_a_new_stored_choice(hass, panel, kind):
    await panel.receive(101, reply(0x196, 3))
    assert panel.stored == 3
    ctx = Context()
    await _select_mode(hass, ctx)
    await panel.receive(102, damaged(STORED, kind))
    assert panel.stored is None
    await panel.receive(105, b"".join(ECO))
    assert panel.stored is None
    await no_result(hass, ctx)
    with pytest.raises(HomeAssistantError):
        await panel.session.runtime.async_bde_control("eco_level", 3)
    await panel.receive(106, reply(0x196, 3))
    assert panel.stored == 3
    fresh = Context()
    await panel.session.runtime.async_bde_control("eco_level", 3, context=fresh)
    assert (await _check(hass, fresh, "eco_level", "3"))["status"] == "unchanged"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("key", "value", "expected", "raw"),
    [("target", 21.0, "21.0", ROOM), ("boost", False, "off", DURATION)],
    ids=["0226", "0195"],
)
async def test_damage_cancels_only_dependent_steps(
    hass, panel, key, value, expected, raw
):
    await panel.receive(101, b"".join(cycle(COMFORT)) + ROOM)
    # Both operations require 0227 after the change from Eco to Comfort.
    await panel.receive(101.5, cycle(COMFORT)[53])
    ctx = Context()
    await panel.session.runtime.async_bde_control(key, value, context=ctx)
    await panel.receive(102, damaged(raw) + raw)
    await no_result(hass, ctx, key, expected)
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "raw",
    [
        ROOM,
        DURATION,
        frame("124000", 0x22A, b"\x01\0"),
        frame("118000", 0x3B6, bytes(4)),
        frame("118007", 0x191, bytes(2)),
    ],
    ids=["0226", "0195", "022a", "03b6", "other-route-0191"],
)
async def test_unrelated_damage_does_not_veto_mode_or_follow_up(hass, panel, raw):
    ctx = Context()
    await panel.receive(101, damaged(raw))
    await _select_mode(hass, ctx)
    await panel.receive(102, damaged(raw))
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_corrupt_eco_choice_does_not_affect_comfort(hass, panel):
    await panel.receive(101, b"".join(cycle(COMFORT)))
    ctx = Context()
    await panel.session.runtime.async_bde_control("mode", "comfort", context=ctx)
    await panel.receive(102, damaged(STORED))
    assert (await _check(hass, ctx, "mode", "comfort"))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("index", [31, 34, 53, 59, 67, 69])
async def test_panel_reselection_needs_fresh_operating_inputs(hass, panel, index):
    session = panel.session
    runtime = session.runtime
    entry = session.entry
    await panel.receive(101, MODE)
    with pytest.raises(HomeAssistantError):
        await _select_mode(hass, Context())
    # Turning the reference display off and back on clears the direct
    # conflict. It must not qualify the earlier cyclic baseline again.
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    await flow.async_configure(form["flow_id"], {REF: False})
    await hass.async_block_till_done()
    await edit(hass, entry, ALL)
    assert runtime.get("operating_mode").value == "eco_winter"
    entity = ids(hass)["mode"]
    assert hass.states.is_state(entity, "unavailable")
    await panel.receive(102, b"".join(ECO[:index] + ECO[index + 1 :]))
    if index == 59:  # The operating mode itself is missing.
        assert hass.states.is_state(entity, "unavailable")
    else:
        state = hass.states.get(entity)
        assert state.state == "eco_winter" and state.attributes["write_blocked"]
    with pytest.raises(HomeAssistantError):
        await runtime.async_bde_control("mode", "eco_winter", context=Context())
    await panel.receive(103, ECO[index])
    assert hass.states.is_state(entity, "eco_winter")
    ctx = Context()
    await _select_mode(hass, ctx)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    assert session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("source", SAMPLES)
async def test_damage_needs_a_later_delivery(panel, source):
    raw, pos = SAMPLES[source]
    session = panel.session
    await panel.receive(101, damaged(raw) + ECO[pos])
    with pytest.raises(HomeAssistantError):
        await session.runtime.async_bde_control("mode", "eco_winter")
    await panel.receive(102, ECO[pos])
    await session.runtime.async_bde_control("mode", "eco_winter")
    assert session.command_status() == ("unchanged", "mode")
    panel.writer.write.assert_not_called()
