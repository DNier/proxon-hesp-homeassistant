"""Use the native HA select against a synthetic P2 Eco receiver."""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.const import STALE_SECONDS
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import GRANTS, REF, create_entry, ids
from tests.test_bde_transaction import COMFORT, ECO2, ECO3, frame, query, reply

READ = query(0x196)
ACK = frame("13c000", 0x196)


class EcoPanel:
    def __init__(self, hass, session, writer, receive):
        self.hass = hass
        self.session = session
        self.writer = writer
        self.receive = receive
        self.entity = ids(hass)["eco_level"]
        self.turn = 0
        self.expected = []

    @property
    def state(self):
        return self.hass.states.get(self.entity).state

    @property
    def stored(self):
        return self.hass.states.get(self.entity).attributes["stored_level"]

    async def select(self, option):
        await self.hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": self.entity, "option": str(option)},
            blocking=True,
        )

    async def transition(self, before, after, *, conflict=None):
        """Exercise qualification, pre-read, one SET, cyclic and direct echo."""
        command = frame("314000", 0x196, after.level.to_bytes(2, "little"))
        exchanges = {
            4: (READ, reply(0x196, after.level if conflict == "pre" else before.level)),
            5: (command, ACK),
            6: (
                READ,
                reply(0x196, before.level if conflict == "post" else after.level),
            ),
        }
        task = asyncio.create_task(self.select(after.level))
        try:
            async with asyncio.timeout(5):
                while self.session._action is None:
                    if task.done():
                        await task
                        pytest.fail("The Eco action did not start")
                    await asyncio.sleep(0)
                for step in range(
                    5 if conflict in ("pre", "panel", "mode", "summer") else 7
                ):
                    state = before if step < 5 else after
                    if step == 4 and conflict == "panel":
                        # The panel changes 00E1 after the pre-read, before SET.
                        state = replace(after, controller=before.level)
                    if step == 4 and conflict == "mode":
                        state = COMFORT
                    if step == 4 and conflict == "summer":
                        state = replace(before, mode=1)
                    for index, raw in enumerate(replay.cycle(state)):
                        at = (
                            100
                            + self.turn * 4.9
                            + (index // 2 * 100 + index % 2 * 80) / 1000
                        )
                        await self.receive(at, raw)
                        if index == 0 and step in exchanges:
                            request, response = exchanges[step]
                            self.expected.append(call(request))
                            assert self.writer.write.call_args_list == self.expected
                            await self.receive(at + 0.021, response)
                    self.turn += 1
                    assert self.writer.write.call_args_list == self.expected
                    if step == 5:
                        # The cyclic request has changed but 0196 is still missing.
                        assert (
                            self.session.runtime.get("fan_level").value == after.level
                        )
                        assert self.state == str(after.level)
                        assert self.stored is None
                        assert not task.done()
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
async def panel(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, GRANTS["eco_level"]: True})
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, ECO3, timers=True) as (
        session,
        writer,
        receive,
    ):
        assert session.permissions == {"eco_level"}
        peer = EcoPanel(hass, session, writer, receive)
        assert hass.states.get(peer.entity).attributes["options"] == [
            "1",
            "2",
            "3",
            "4",
        ]
        yield peer
        writer.writelines.assert_not_called()


async def test_eco_winter_round_trip_checks_stored_selection_both_ways(panel):
    assert panel.state == "3" and panel.stored is None
    session = panel.session
    for count, (before, after) in enumerate(((ECO3, ECO2), (ECO2, ECO3)), 1):
        await panel.transition(before, after)
        assert panel.state == str(after.level)
        assert panel.stored == after.level
        assert session.attempted == session.confirmed == count
        assert session.status == session.journal.record.status == "confirmed"
        assert session.journal.record.previous == before.level
        assert session.journal.record.requested == after.level
        assert session.runtime.decoder.stats.bde_fan_replies == count * 2
        await panel.select(after.level)
        assert session.already_current == "eco_level"
        assert panel.writer.write.call_args_list == panel.expected


@pytest.mark.parametrize(
    ("conflict", "error", "attempts", "blocked"),
    [
        ("pre", "bde_control_aborted", 0, False),
        ("panel", "bde_control_aborted", 0, False),
        ("mode", "bde_control_aborted", 0, False),
        ("summer", "bde_control_aborted", 0, False),
        ("post", "bde_control_unconfirmed", 1, True),
    ],
)
async def test_conflicting_feedback_stops_without_retry(
    panel, conflict, error, attempts, blocked
):
    with pytest.raises(HomeAssistantError) as exc:
        await panel.transition(ECO3, ECO2, conflict=conflict)
    assert exc.value.translation_key == error
    assert panel.session.confirmed == 0
    assert panel.session.attempted == attempts
    assert panel.session.blocked is blocked
    expected_conflict = {"panel": "level", "mode": "mode", "summer": "mode"}.get(
        conflict, "eco_level"
    )
    assert panel.session.journal.record.conflict == expected_conflict
    assert panel.writer.write.call_args_list == panel.expected
    if not attempts:
        panel.writer.write.assert_called_once_with(READ)
        if conflict == "panel":
            assert panel.session.runtime.get("fan_level").value == 2
        if conflict == "mode":
            assert panel.session.runtime.get("operating_mode").value == "comfort"
            assert panel.state == "unavailable"
            # Even a later return to Eco Winter must not resume this command.
            await panel.receive(130, b"".join(replay.cycle(ECO3)))
            assert panel.state == "3"
            panel.writer.write.assert_called_once_with(READ)
    else:
        assert panel.writer.write.call_count == 3
        assert panel.state == "2"
        assert panel.hass.states.get(panel.entity).attributes["write_blocked"]


@pytest.mark.parametrize(
    "intervention",
    [
        reply(0x196, 2),
        reply(0x196, 5),
        frame("118000", 0xE1, b"\x02\0"),
        reply(0x196, 2) + reply(0x196, 3),
        frame("118000", 0xE1, b"\x02\0") + frame("118000", 0xE1, b"\x03\0"),
        reply(0x191, 3) + reply(0x191, 2),
        reply(0x19A, 1) + reply(0x19A, 0),
        reply(0x194, 20.5) + reply(0x194, 21.0),
        frame("118000", 0x20A, b"\x03\0") + frame("118000", 0x20A, b"\x02\0"),
    ],
    ids=[
        "different-selection",
        "unverified-selection",
        "new-request",
        "selection-restored",
        "request-restored",
        "direct-mode-restored",
        "boost-restored",
        "target-restored",
        "mode-restored",
    ],
)
async def test_panel_intervention_during_reservation_prevents_first_query(
    panel, monkeypatch, intervention
):
    session = panel.session
    reserve = session.journal.reserve

    async def reserve_and_receive(*args):
        await reserve(*args)
        assert session.pending is not None
        assert session._action is None
        await panel.receive(101, intervention)

    monkeypatch.setattr(session.journal, "reserve", reserve_and_receive)
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError) as exc:
            await panel.select(2)
    assert exc.value.translation_key == "bde_control_aborted"
    assert session.status == session.journal.record.status == "aborted"
    assert session.attempted == session.confirmed == 0
    assert session.pending is None
    assert not session.blocked
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "evidence", ["missing", "other-points", "invalidated", "stale", "contradictory"]
)
async def test_requested_three_alone_does_not_confirm_saved_three(
    panel, monkeypatch, evidence
):
    runtime = panel.session.runtime
    reserve = AsyncMock(side_effect=AssertionError("Unexpected reservation"))
    monkeypatch.setattr(panel.session.journal, "reserve", reserve)
    if evidence == "other-points":
        # Matching direct request and controller levels do not establish 0196.
        await panel.receive(
            101, frame("124000", 0x19D, b"\x03\0") + frame("124000", 0x192, b"\x03\0")
        )
    elif evidence == "invalidated":
        await panel.receive(101, reply(0x196, 3))
        assert panel.state == "3"
        await panel.receive(102, reply(0x196, 5))
    elif evidence == "stale":
        await panel.receive(101, reply(0x196, 3))
        assert panel.state == "3"
        await panel.receive(101 + STALE_SECONDS, b"".join(replay.cycle(ECO3)))
    elif evidence == "contradictory":
        await panel.receive(101, reply(0x196, 2))
    assert runtime.get("fan_level").value == 3
    assert panel.state == "3"
    assert panel.stored == (2 if evidence == "contradictory" else None)
    options = (3, 2) if evidence == "contradictory" else (3,)
    for option in options:
        with pytest.raises(HomeAssistantError) as exc:
            await panel.select(option)
        assert exc.value.translation_key == "bde_control_eco_unknown"
    assert panel.session.already_current is None
    reserve.assert_not_called()
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("state", "service"),
    [
        (replace(ECO3, level=4), "select_next"),
        (replace(ECO2, level=1), "select_previous"),
    ],
)
@pytest.mark.parametrize("confirmed", [False, True])
async def test_relative_selection_cannot_wrap_with_cycle_disabled(
    panel, monkeypatch, state, service, confirmed
):
    reserve = AsyncMock(side_effect=AssertionError("Unexpected reservation"))
    monkeypatch.setattr(panel.session.journal, "reserve", reserve)
    await panel.receive(101, b"".join(replay.cycle(state)))
    assert panel.state == str(state.level) and panel.stored is None
    if confirmed:
        await panel.receive(102, reply(0x196, state.level))
    try:
        await panel.hass.services.async_call(
            "select",
            service,
            {"entity_id": panel.entity, "cycle": False},
            blocking=True,
        )
    except HomeAssistantError as error:
        assert not confirmed and error.translation_key == "bde_control_eco_unknown"
    else:
        assert confirmed and panel.session.already_current == "eco_level"
    reserve.assert_not_called()
    panel.writer.write.assert_not_called()
    assert panel.state == str(state.level)


@pytest.mark.parametrize("option", ["0", "5", "auto"])
async def test_unverified_eco_options_are_rejected(panel, option):
    with pytest.raises(HomeAssistantError):
        await panel.select(option)
    with pytest.raises(HomeAssistantError) as exc:
        await panel.session.runtime.async_bde_control(
            "eco_level", int(option) if option.isdigit() else option
        )
    assert exc.value.translation_key == "bde_control_invalid"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


async def test_comfort_cannot_use_eco_select_even_with_fresh_reply(panel):
    await panel.receive(101, b"".join(replay.cycle(COMFORT)) + reply(0x196, 3))
    runtime = panel.session.runtime
    assert runtime.get("operating_mode").value == "comfort"
    assert panel.state == "unavailable"
    # HA skips unavailable targets. The runtime must independently reject them.
    await panel.select(2)
    with pytest.raises(HomeAssistantError) as exc:
        await runtime.async_bde_control("eco_level", 2)
    assert exc.value.translation_key == "bde_control_unavailable"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("mode", [1, 2])
async def test_fixed_levels_in_both_eco_modes(panel, mode):
    state = replace(ECO3, mode=mode)
    await panel.receive(100, b"".join(replay.cycle(state)))
    for level in (1, 4, 2, 3):
        after = replace(state, level=level)
        await panel.transition(state, after)
        assert panel.state == str(level)
        assert panel.stored == level
        assert (
            panel.hass.states.get(panel.entity).attributes["controller_level"] == level
        )
        assert panel.session.journal.record.previous == state.level
        assert panel.session.journal.record.status == "confirmed"
        assert panel.session.runtime.boost_status()["status"] == "off"
        state = after


@pytest.mark.parametrize("mode", [1, 2])
async def test_fixed_eco_request_during_controller_override(panel, mode):
    before = replace(ECO3, mode=mode, target=21.5, rpm=1900.0, controller=3)
    after = replace(before, level=1, rpm=2200.0)
    await panel.receive(100, b"".join(replay.cycle(before)))
    await panel.transition(before, after)
    assert panel.state == "1"
    assert panel.stored == 1
    assert panel.hass.states.get(panel.entity).attributes["controller_level"] == 3
    assert panel.session.journal.record.status == "confirmed"


@pytest.mark.parametrize(
    "mode,raw,stored",
    [(1, 1, 1), (2, 0, None), (1, 65535, None), (3, 2, 2), (3, 0, None)],
)
async def test_single_eco_read_independent_of_controller(panel, mode, raw, stored):
    demand = 3 if mode == 3 else 1
    state = replace(ECO3, mode=mode, level=demand, controller=3, rpm=1200.0)
    frames = replay.cycle(state)
    await panel.receive(100, b"".join(frames))
    assert panel.state == ("unavailable" if mode == 3 else str(demand))
    task = asyncio.create_task(
        panel.hass.services.async_call(
            "proxon_hesp",
            "read_bde_eco_level",
            {"config_entry_id": panel.session.entry.entry_id},
            blocking=True,
            return_response=True,
        )
    )
    async with asyncio.timeout(4):
        while panel.session._action is None:
            if task.done():
                await task
                pytest.fail("No Eco read")
            await asyncio.sleep(0)
        for turn in range(5):
            for i, packet in enumerate(frames):
                at = 100 + turn * 4.9 + (i // 2 * 100 + i % 2 * 80) / 1000
                await panel.receive(at, packet)
                if turn == 4 and i == 0:
                    panel.writer.write.assert_called_once_with(READ)
                    await panel.receive(at + 0.021, reply(0x196, raw))
                if turn == 4 and i == 1:
                    break
        result = await task
    assert result == {
        "mode": {1: "eco_summer", 2: "eco_winter", 3: "comfort"}[mode],
        "raw_0196": raw,
        "stored_level": stored,
        "requested_level": demand,
        "controller_level": 3,
    }
    if mode == 3:
        assert panel.state == "unavailable"
        assert panel.session.runtime.eco_selection() is None
    assert panel.session.journal.record is None
    assert panel.session.attempted == panel.session.confirmed == 0
    panel.writer.write.assert_called_once_with(READ)
