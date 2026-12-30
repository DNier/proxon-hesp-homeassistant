"""HA number and bounded duration exchanges without a live sender."""

import asyncio
from dataclasses import replace
from unittest.mock import call

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp import bde_preset
from custom_components.proxon_hesp.hesp.bde_preset import PresetChange
from custom_components.proxon_hesp.hesp.bde_transaction import BdeTransaction
from tests import test_bde_transaction
from tests.test_bde_control_entities import GRANTS, edit, ids
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ, BoostChange
from tests.test_bde_ha_replay import await_query, cycle, read_selection, replay
from tests.test_bde_operation_captures import prepare
from tests.test_bde_transaction import BOOST, COMFORT, NEXT, Trace, frame, query, reply


class TestPresetExchange:
    # Restrict the abbreviated slots to Trace. The HA replay uses full rotations.
    slots = staticmethod(test_bde_transaction.slots)

    @pytest.mark.parametrize("state", [COMFORT, BOOST])
    @pytest.mark.parametrize(
        "old,new", [(35, 30), *((30, n) for n in range(35, 121, 5))]
    )
    def test_preset_alone_requires_readback(self, old, new, state):
        tx = PresetChange(old, new).prepare(100, active=state.boost)
        trace = Trace("boost", True)
        trace.tx = tx
        assert trace.start(state) == query(0x195)
        trace.answer(reply(0x195, old))
        assert trace.cycle(state) == frame("314000", 0x195, bytes([new]))
        trace.answer(frame("13c000", 0x195))
        assert tx.verified_minutes is None
        assert trace.cycle(state) == query(0x195)
        trace.answer(reply(0x195, new))
        assert tx.verified_minutes == new

    def test_next_start_uses_the_confirmed_preset(self):
        trace = Trace("boost", True)
        assert trace.start(COMFORT) == query(0x195)
        trace.answer(reply(0x195, 35))
        assert trace.cycle(COMFORT) == query(0x19A)
        trace.answer(reply(0x19A, 0))
        assert trace.cycle(COMFORT) == frame("314000", 0x19A, bytes([1]))
        trace.answer(frame("13c000", 0x19A))
        assert trace.cycle(BOOST) == query(0x19A)
        trace.answer(reply(0x19A, 1))
        assert trace.tx.confirmed_boost[2] == 35

    @pytest.mark.parametrize("point", ["before", "panel", "readback"])
    def test_duration_conflict_stops_trial(self, point):
        tx = PresetChange(30, 35).prepare(100, active=False)
        trace = Trace("boost", True)
        trace.tx = tx
        assert trace.start(COMFORT) == query(0x195)
        with pytest.raises(ValueError):
            trace.answer(reply(0x195, 40 if point == "before" else 30))
            trace.cycle(BOOST if point == "panel" else COMFORT)
            trace.answer(frame("13c000", 0x195))
            trace.cycle(COMFORT)
            trace.answer(reply(0x195, 30))
        assert tx.write_attempted is (point == "readback")
        assert tx.verified_minutes is None


def test_duration_requires_a_known_previous_value():
    with pytest.raises(ValueError):
        BdeTransaction("duration", 35, 100)


@pytest.mark.parametrize(
    "requested,state", [(35, COMFORT), (120, BOOST), (35, replace(COMFORT, rpm=3480.0))]
)
async def test_duration_number_in_isolated_home_assistant(
    hass, monkeypatch, tmp_path, requested, state
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        entity_id = er.async_get(hass).async_get_entity_id(
            "number", DOMAIN, "panel_bde_control_duration"
        )

        async def change(value):
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": entity_id, "value": value},
                blocking=True,
            )

        assert entity_id and hass.states.is_state(entity_id, "unavailable")
        assert session.permissions == {"boost"}
        start = 100
        if state.boost:
            start = 105
            await receive(104.9, b"".join(cycle(BOOST)))
            session.runtime.confirm_boost_start(103, 104.9, 30)
        rotation = cycle(state)
        if state.rpm:
            rotation[31] = frame("224000", 0x6C, bytes.fromhex("27000000"))
            rotation[66] = frame("224000", 0x208, bytes.fromhex("1a130080"))
            start = 105
            await receive(104.9, b"".join(rotation))
        await receive(start, reply(0x195, 30))
        assert float(hass.states.get(entity_id).state) == 30
        attrs = hass.states.get(entity_id).attributes
        assert (attrs["min"], attrs["max"], attrs["step"]) == (30, 120, 5)
        for invalid in (31, 125):  # Off grid or beyond the supported range.
            with pytest.raises((HomeAssistantError, ValueError)):
                await change(invalid)
        writer.write.assert_not_called()

        exchanges = {
            4: (query(0x195), reply(0x195, 30)),
            5: (frame("314000", 0x195, bytes([requested])), frame("13c000", 0x195)),
            6: (query(0x195), reply(0x195, requested)),
        }
        expected = []
        task = asyncio.create_task(change(requested))
        try:
            async with asyncio.timeout(5):
                while session._action is None:
                    if task.done():
                        await task
                        pytest.fail("No duration transaction started")
                    await asyncio.sleep(0)
                for turn in range(7):
                    for index, raw in enumerate(rotation):
                        offset = (index // 2 * 100 + index % 2 * 80) / 1000
                        at = start + turn * 4.9 + offset
                        await receive(at, raw)
                        if index == 0 and turn in exchanges:
                            request, response = exchanges[turn]
                            expected.append(call(request))
                            assert writer.write.call_args_list == expected
                            await receive(at + 0.021, response)
                    if turn == 5:
                        assert not task.done()
                        assert float(hass.states.get(entity_id).state) == 30
                await task
                assert session.attempted == session.confirmed == 1
                assert float(hass.states.get(entity_id).state) == requested
                await change(requested)
                assert writer.write.call_args_list == expected
                switch = ids(hass)["boost"]
                timer = hass.states.get(switch).attributes
                assert timer["preset_readback_minutes"] == requested
                if state.boost:
                    assert timer["duration_at_start_minutes"] == 30
                    assert timer["remaining_minutes"] == 30
                    assert timer["time_status"] == "active_estimated"
                else:
                    assert timer["remaining_minutes"] == 0
                    assert "duration_at_start_minutes" not in timer
                await edit(hass, session.entry, {GRANTS["boost"]: False})
                assert not session.permissions
                for entity in (switch, entity_id):
                    assert hass.states.is_state(entity, "unavailable")
                with pytest.raises(HomeAssistantError):
                    await session.runtime.async_bde_control("duration", 30)
                assert writer.write.call_args_list == expected
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_boost_in_heating_uses_direct_preset_for_this_run(hass, monkeypatch):
    before = replace(COMFORT, rpm=2900.0, target=20.5)
    after = replace(BOOST, rpm=3200.0, target=20.5)
    async with replay(hass, monkeypatch, before) as peer:
        change = BoostChange(hass, *peer, before, after)
        try:
            await prepare(change)
            await change.rotation(before, PRESET, reply(0x195, 35))
            await change.rotation(before, READ, reply(0x19A, False))
            await change.rotation(change.lagging, change.command, ACK)
            await change.rotation(after, READ, reply(0x19A, True))
            await asyncio.wait_for(change.task, 3)
            timer = change.session.runtime.boost_status()
            assert timer["status"] == "active_estimated"
            assert timer["duration_at_start_minutes"] == 35
            assert timer["remaining_minutes"] == 35
        finally:
            change.task.cancel()
            await asyncio.gather(change.task, return_exceptions=True)


async def test_direct_read_only_reconciles_pending_preset(
    hass, monkeypatch, hass_admin_user, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        await session.journal.reserve(session.entry, "duration", 35, 30)
        await receive(100, reply(0x195, 30))
        assert session.blocked
        task = asyncio.create_task(read_selection(hass, session, hass_admin_user))
        async with asyncio.timeout(4):
            at = await await_query(session, writer, receive, task, COMFORT, 0x195)
            await receive(at + 0.021, reply(0x195, 45))
            await receive(at + 0.080, NEXT)
            assert (await task)["preset_readback_minutes"] == 45
        writer.write.assert_called_once_with(query(0x195))
        assert not session.blocked
        record = session.journal.record
        assert record.status == "unconfirmed"
        assert record.resolution == "panel" and record.observed == 45


async def test_only_field_verified_unsolicited_presets_are_available(hass, monkeypatch):
    assert list(bde_preset.MINUTES) == list(range(30, 121, 5))
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        registry = er.async_get(hass)
        switch = ids(hass)["boost"]
        active = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )
        number = registry.async_get_entity_id(
            "number", DOMAIN, "panel_bde_control_duration"
        )
        assert number and hass.states.is_state(number, "unavailable")
        for at, code in enumerate([*bde_preset.MINUTES, 25, 31, 125], 101):
            await receive(at, reply(0x195, code))
            for entity in (switch, active):
                attrs = hass.states.get(entity).attributes
                assert attrs.get("preset_readback_minutes") == (
                    code if code in (30, 35) else None
                )
                assert attrs.get("unconfirmed_preset_code") == (
                    code if code in range(40, 121, 5) else None
                )
                assert "duration_at_start_minutes" not in attrs
                assert attrs["remaining_minutes"] == 0
            if code in (30, 35):
                assert float(hass.states.get(number).state) == code
            else:
                assert hass.states.is_state(number, "unavailable")
                with pytest.raises(HomeAssistantError):
                    await session.runtime.async_bde_control("duration", code)
        await receive(124, reply(0x195, 35) + reply(0x195, 30))
        assert not {"unconfirmed_preset_code", "preset_readback_minutes"} & (
            hass.states.get(active).attributes.keys()
        )
        await receive(125, reply(0x195, 35))
        await receive(126, b"".join(cycle(BOOST)))
        assert hass.states.get(active).attributes["time_status"] == "active_unknown"
        await receive(155, b"".join(cycle(BOOST)))
        assert "unconfirmed_preset_code" not in hass.states.get(active).attributes
        assert session.reservations_started == 0
        writer.write.assert_not_called()
