"""Replay the central room number through HA, the receiver and synthetic P2 frames."""

import asyncio
import struct
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import call

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import GRANTS, edit, ids
from tests.test_bde_ha_replay import cycle as base_cycle
from tests.test_bde_transaction import COMFORT, COOLER, frame, query, reply

READ = query(0x0194)
ACK = frame("13c000", 0x0194)


def _cycle(state, room=21.25):
    # Include the observed room, independently of the adjacent 0227 setpoint.
    frames = base_cycle(state)
    frames[51] = frame("118000", 0x0226, struct.pack("<f", room))
    return frames


class Panel:
    def __init__(self, hass, session, writer, receive):
        self.hass = hass
        self.session = session
        self.writer = writer
        self.receive = receive
        self.entity = ids(hass)["target"]
        self.expected = []
        self.turn = 0

    def state(self):
        return self.hass.states.get(self.entity).state

    async def set_value(self, value):
        await self.hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": self.entity, "value": value},
            blocking=True,
        )

    @asynccontextmanager
    async def change(self, before, after):
        task = asyncio.create_task(self.set_value(after.target))
        try:
            async with asyncio.timeout(5):
                while self.session._action is None:
                    if task.done():
                        await task
                        pytest.fail("No P2 transaction started")
                    await asyncio.sleep(0)
                for _ in range(4):
                    await self.cycle(before)
                yield task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def cycle(
        self, state, request=None, response=None, *, room=21.25, delay=0.021
    ):
        initial = self.state()
        timely_ack = response == ACK and delay < 0.060
        for index, raw in enumerate(_cycle(state, room)):
            at = 100 + self.turn * 4.9 + (index // 2 * 100 + index % 2 * 80) / 1000
            await self.receive(at, raw)
            if index == 0 and request is not None:
                self.expected.append(call(request))
                assert self.writer.write.call_args_list == self.expected
                await self.receive(at + delay, response)
            if timely_ack and index < 53:
                assert self.state() == initial
                assert not self.session.pending.done()
            if index == 53:  # The passive 0227 broadcast supplies the HA value.
                assert raw[3:5] == b"\x27\x02"
                if timely_ack:
                    assert self.state() == str(state.target)
                    assert not self.session.pending.done()
        self.turn += 1
        assert self.writer.write.call_args_list == self.expected


@pytest.fixture
async def panel(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    # Use the same synthetic frame fingerprint at setup and on every turn.
    monkeypatch.setattr(replay, "cycle", _cycle)
    async with replay.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        await edit(
            hass, session.entry, {GRANTS["target"]: True, GRANTS["boost"]: False}
        )
        assert session.permissions == {"target"}
        peer = Panel(hass, session, writer, receive)
        assert peer.state() == "21.0"
        writer.write.assert_not_called()
        yield peer


async def test_central_target_round_trip_uses_one_set_per_change(panel):
    session = panel.session
    for count, (before, after) in enumerate(((COMFORT, COOLER), (COOLER, COMFORT)), 1):
        async with panel.change(before, after) as task:
            await panel.cycle(before, READ, reply(0x0194, before.target))
            assert panel.state() == str(before.target)
            command = frame("314000", 0x0194, struct.pack("<f", after.target))
            await panel.cycle(after, command, ACK)
            assert not task.done()
            await panel.cycle(after, READ, reply(0x0194, after.target))
            await task
        assert session.attempted == session.confirmed == count
        assert session.status == session.journal.record.status == "confirmed"
        attrs = panel.hass.states.get(panel.entity).attributes
        assert attrs["panel_target_c"] == after.target
        assert attrs["target_comparison"] == "matching"
        assert panel.state() == str(after.target)
        # A second click for the displayed value must not even perform a read.
        await panel.set_value(after.target)
        assert panel.writer.write.call_args_list == panel.expected
    assert session.runtime.get("target_temperature").value == 21.0
    assert session.runtime.get("room_temperature").value == 21.25


async def test_return_requires_a_new_request_after_a_lost_window(panel):
    # The original 20.5 → 21.0 run lost alignment after its first pre-read.
    # A subsequent complete rotation must not resurrect this intention.
    await panel.cycle(COOLER)
    async with panel.change(COOLER, COMFORT) as task:
        await panel.cycle(COOLER, READ, reply(0x0194, 20.5))
        await panel.receive(100 + panel.turn * 4.9, _cycle(COOLER)[1])
        with pytest.raises(HomeAssistantError) as error:
            await asyncio.wait_for(task, 2)
    assert error.value.translation_key == "bde_control_aborted"
    panel.turn += 1
    for _ in range(5):
        await panel.cycle(COOLER)
    assert panel.state() == "20.5"
    assert panel.session.attempted == panel.session.confirmed == 0
    assert not panel.session.blocked
    panel.writer.write.assert_called_once_with(READ)


async def test_ack_alone_cannot_replace_the_delayed_panel_broadcast(panel):
    async with panel.change(COMFORT, COOLER) as task:
        await panel.cycle(COMFORT, READ, reply(0x0194, 21.0))
        command = frame("314000", 0x0194, struct.pack("<f", 20.5))
        await panel.cycle(COMFORT, command, ACK)
        await panel.cycle(COMFORT)
        assert panel.state() == "21.0"
        assert not task.done()
        await panel.cycle(COOLER)
        assert panel.state() == "20.5"
        assert panel.writer.write.call_args_list == [call(READ), call(command)]
        assert not task.done()
        await panel.cycle(COOLER, READ, reply(0x0194, 20.5))
        await task
    assert panel.session.confirmed == panel.session.attempted == 1


@pytest.mark.parametrize("value", [17.5, 20.75, 30.5, float("nan"), float("inf")])
async def test_invalid_ha_target_never_starts_a_transaction(panel, value):
    with pytest.raises(HomeAssistantError):
        await panel.set_value(value)
    assert panel.session.journal.record is None
    assert panel.state() == "21.0"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("readback", "cyclic", "room"),
    [
        (20.5, COMFORT, 21.25),
        (21.0, COOLER, 21.25),
        (21.0, replace(COMFORT, target=20.75), 21.25),
        (21.0, COMFORT, float("nan")),
        (21.0, COMFORT, 61.0),
    ],
    ids=["direct-conflict", "manual-change", "off-grid", "room-invalid", "room-high"],
)
async def test_intervention_or_invalid_feedback_aborts_before_set(
    panel, readback, cyclic, room
):
    async with panel.change(COMFORT, COOLER) as task:
        await panel.cycle(cyclic, READ, reply(0x0194, readback), room=room)
        with pytest.raises(HomeAssistantError) as error:
            await task
    assert error.value.translation_key == "bde_control_aborted"
    assert panel.session.attempted == panel.session.confirmed == 0
    assert not panel.session.blocked
    panel.writer.write.assert_called_once_with(READ)
    if cyclic == COOLER:
        assert panel.state() == "20.5"


async def test_contradictory_direct_readback_blocks_without_retry(panel):
    async with panel.change(COMFORT, COOLER) as task:
        await panel.cycle(COMFORT, READ, reply(0x0194, 21.0))
        await panel.cycle(COOLER, frame("314000", 0x0194, struct.pack("<f", 20.5)), ACK)
        await panel.cycle(COOLER, READ, reply(0x0194, 21.0))
        with pytest.raises(HomeAssistantError) as error:
            await task
    assert error.value.translation_key == "bde_control_unconfirmed"
    assert panel.session.attempted == 1 and panel.session.confirmed == 0
    assert panel.session.blocked and panel.state() == "20.5"
    assert panel.hass.states.get(panel.entity).attributes["write_blocked"]
    assert panel.session.runtime.get("target_temperature").value == 20.5
    assert panel.writer.write.call_count == 3


@pytest.mark.parametrize("sent", [False, True], ids=["before-set", "after-echo"])
@pytest.mark.parametrize("field", ["target", "mode", "room"])
async def test_restored_conditions_in_one_receive_cannot_resume_target(
    panel, field, sent
):
    """A final matching cache cannot erase a contradictory earlier rotation."""
    async with panel.change(COMFORT, COOLER) as task:
        await panel.cycle(COMFORT, READ, reply(0x0194, 21.0))
        if sent:
            await panel.cycle(
                COOLER, frame("314000", 0x0194, struct.pack("<f", 20.5)), ACK
            )
        current = COOLER if sent else COMFORT
        contrary = {
            "target": _cycle(COMFORT if sent else COOLER),
            "mode": _cycle(replace(current, mode=2)),
            "room": _cycle(current, room=float("nan")),
        }[field]
        block = b"".join(contrary + _cycle(current))
        assert len(block) <= 4096
        await panel.receive(100 + panel.turn * 4.9, block)
        with pytest.raises(HomeAssistantError) as error:
            await task
    status = "unconfirmed" if sent else "aborted"
    assert error.value.translation_key == "bde_control_" + status
    record = panel.session.journal.record
    assert record.status == status and record.conflict == field
    assert panel.session.blocked is sent
    assert panel.session.attempted == int(sent) and panel.session.confirmed == 0
    assert panel.session.runtime.get("target_temperature").value == current.target
    assert panel.writer.write.call_args_list == panel.expected


@pytest.mark.parametrize(("delay", "accepted"), [(0.059999, True), (0.060, False)])
async def test_return_to_21_requires_timely_ack_even_with_matching_echo(
    panel, delay, accepted
):
    await panel.cycle(COOLER)
    async with panel.change(COOLER, COMFORT) as task:
        await panel.cycle(COOLER, READ, reply(0x0194, 20.5))
        command = frame("314000", 0x0194, struct.pack("<f", 21.0))
        await panel.cycle(COMFORT, command, ACK, delay=delay)
        if accepted:
            await panel.cycle(COMFORT, READ, reply(0x0194, 21.0))
            await task
            assert panel.session.confirmed == 1
        else:
            with pytest.raises(HomeAssistantError) as error:
                await task
            assert error.value.translation_key == "bde_control_unconfirmed"
            assert (
                panel.session.journal.record.missing_confirmation == "acknowledgement"
            )
            assert panel.session.confirmed == 0
    assert panel.session.runtime.get("target_temperature").value == 21.0
    assert panel.session.attempted == 1
    assert panel.writer.write.call_args_list == panel.expected


async def test_direct_and_regular_target_have_independent_freshness(panel):
    sensor = er.async_get(panel.hass).async_get_entity_id(
        "sensor", DOMAIN, "panel_target_temperature"
    )
    rt = panel.session.runtime

    def check(value, direct=None):
        for entity in (sensor, panel.entity):
            state = panel.hass.states.get(entity)
            assert float(state.state) == value
            assert state.attributes.get("panel_target_c") == direct
            if direct is None:
                assert "target_comparison" not in state.attributes
            else:
                assert state.attributes["target_comparison"] == (
                    "matching" if value == direct else "different"
                )

    sample = rt.values["target_temperature"]
    await panel.receive(101, reply(0x194, 20.5))
    check(21.0, 20.5)
    assert rt.values["target_temperature"] == sample
    with pytest.raises(HomeAssistantError):
        await panel.set_value(20.5)
    await panel.receive(102, _cycle(COOLER)[53])
    check(20.5, 20.5)
    await panel.receive(103, reply(0x194, 20.5) + reply(0x194, 21.0))
    check(20.5)
    await panel.receive(104, reply(0x194, 20.5))
    check(20.5, 20.5)
    await panel.receive(105, reply(0x194, 0.0))
    check(20.5)
    await panel.receive(106, reply(0x194, 20.5))
    # Keep Comfort current so only the direct readback expires.
    await panel.receive(120, b"".join(_cycle(COOLER)))
    await panel.receive(130, b"".join(_cycle(COOLER)))
    check(20.5, 20.5)
    await panel.receive(136, _cycle(COOLER)[51])
    check(20.5)
    assert not panel.session.reservations_started
    panel.writer.write.assert_not_called()
