"""An intervening fan change must survive a matching final HA batch value."""

import asyncio
import struct

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_control_entities import ids
from tests.test_bde_eco_action_ha import panel as panel
from tests.test_bde_ha_boost_transitions import BoostChange
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import BOOST, COMFORT, ECO2, ECO3, frame

DIRECTIONS = [(COMFORT, BOOST), (BOOST, COMFORT)]
CONFLICTS = {"019d": "level", "0192": "stage", "0208": "stage", "00d7": "drive"}
DIRECT_CHANGES = ("019d", "0192")
CONTROLLER_CHANGES = (
    "0208-level",
    "0208-same-level",
    "00d7-supply",
    "00d7-extract",
    "00d7-invalid-supply",
    "00d7-invalid-extract",
)


def _feedback(before, after, change):
    """Provide one conflicting sample immediately followed by its baseline."""
    if change in ("019d", "0192"):
        dp = int(change, 16)
        return b"".join(
            frame("124000", dp, state.level.to_bytes(2, "little"))
            for state in (after, before)
        )
    baseline = cycle(before)
    if change == "0208-level":
        return cycle(after)[66] + baseline[66]
    if change == "0208-same-level":
        # Both alternatives decode to the very same controller level.
        word = 0x80001122 if before.level == 4 else 0x8000131A
        return frame("224000", 0x208, word.to_bytes(4, "little")) + baseline[66]
    pair = list(struct.unpack("<ff", baseline[76][8:-2]))
    index = 0 if change.endswith("-supply") else 1
    pair[index] = (
        float("nan")
        if "invalid" in change
        else struct.unpack("<ff", cycle(after)[76][8:-2])[index]
    )
    return frame("224000", 0xD7, struct.pack("<ff", *pair)) + baseline[76]


def _during_reservation(monkeypatch, session, receive, batch, *, conflict=True):
    reserve = session.journal.reserve

    async def reserve_and_receive(*args):
        await reserve(*args)
        assert session._action is None and not session.pending.done()
        await receive(100, batch)
        assert session.pending.done() is conflict

    monkeypatch.setattr(session.journal, "reserve", reserve_and_receive)


async def _aborted(command, session, writer, change):
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError) as error:
            await command
    assert error.value.translation_key == "bde_control_aborted"
    assert session.status == session.journal.record.status == "aborted"
    assert session.journal.record.conflict == CONFLICTS[change[:4]]
    assert session.attempted == session.confirmed == 0
    assert session.pending is None and not session.blocked
    writer.write.assert_not_called()
    writer.writelines.assert_not_called()


@pytest.mark.parametrize(("before", "after"), DIRECTIONS, ids=["on", "off"])
@pytest.mark.parametrize("change", DIRECT_CHANGES + CONTROLLER_CHANGES)
async def test_boost_change_during_reservation(
    hass, monkeypatch, tmp_path, before, after, change
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before) as (session, writer, receive):
        batch = _feedback(before, after, change)
        _during_reservation(monkeypatch, session, receive, batch)
        command = hass.services.async_call(
            "switch",
            "turn_on" if after.boost else "turn_off",
            {"entity_id": ids(hass)["boost"]},
            blocking=True,
        )
        await _aborted(command, session, writer, change)


@pytest.mark.parametrize("change", DIRECT_CHANGES)
async def test_eco_change_during_reservation(panel, monkeypatch, change):
    batch = _feedback(ECO3, ECO2, change)
    _during_reservation(monkeypatch, panel.session, panel.receive, batch)
    await _aborted(panel.select(2), panel.session, panel.writer, change)


@pytest.mark.parametrize("change", CONTROLLER_CHANGES)
async def test_controller_feedback_cannot_stand_in_for_eco_demand(
    panel, monkeypatch, change
):
    # Neither the controller word nor the fan drive pair carries the
    # saved level. The transaction still needs both 0196 checks and 00E1.
    batch = _feedback(ECO3, ECO2, change)
    _during_reservation(
        monkeypatch, panel.session, panel.receive, batch, conflict=False
    )
    await panel.transition(ECO3, ECO2)
    assert panel.session.journal.record.status == "confirmed"
    assert panel.state == "2" and panel.stored == 2


@pytest.mark.parametrize(("before", "after"), DIRECTIONS, ids=["on", "off"])
async def test_matching_feedback_still_needs_full_boost_confirmation(
    hass, monkeypatch, tmp_path, before, after
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before, timers=True) as peer:
        session, writer, receive = peer
        baseline = cycle(before)
        batch = b"".join(
            frame("124000", dp, before.level.to_bytes(2, "little"))
            for dp in (0x19D, 0x192)
        )
        batch += baseline[66] + baseline[76]
        _during_reservation(monkeypatch, session, receive, batch, conflict=False)
        action = BoostChange(hass, *peer, before, after)
        try:
            async with asyncio.timeout(5):
                while session._action is None:
                    if action.task.done():
                        await action.task
                        pytest.fail("No switch action started")
                    await asyncio.sleep(0)
                for _ in range(4):
                    await action.rotation(before)
                await action.early_readback()
                await action.rotation(after, converging=True)
                await action.confirmed()
            assert session.journal.record.conflict is None
            assert writer.write.call_args_list == action.expected
            writer.writelines.assert_not_called()
        finally:
            action.task.cancel()
            await asyncio.gather(action.task, return_exceptions=True)
