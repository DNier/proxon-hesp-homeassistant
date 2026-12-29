"""Observe prerequisites through the receiver while HA persists a BDE intent."""

import asyncio
import struct

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_control_entities import GRANTS, edit, ids
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import BOOST, COMFORT, frame, reply


def room(value):
    return frame("118000", 0x0226, struct.pack("<f", value))


@pytest.mark.parametrize(
    ("before", "key", "batch", "conflict"),
    [
        (COMFORT, "boost", reply(0x195, 60) + reply(0x195, 30), True),
        (BOOST, "boost", reply(0x195, 0) + reply(0x195, 30), True),
        (COMFORT, "target", room(float("nan")) + room(21.0), True),
        (COMFORT, "target", room(-20.25) + room(21.0), True),
        (COMFORT, "target", room(60.25) + room(21.0), True),
        (COMFORT, "target", room(20.25) + room(22.25), False),
        (COMFORT, "boost", reply(0x195, 30), False),
        (COMFORT, "target", reply(0x195, 60), False),
        (COMFORT, "boost", room(22.25), False),
    ],
    ids=[
        "boost-start-preset-restored",
        "boost-stop-preset-restored",
        "target-room-invalid-restored",
        "target-room-low-restored",
        "target-room-high-restored",
        "target-room-within-bounds",
        "boost-valid-preset",
        "target-independent-of-preset",
        "boost-independent-of-room",
    ],
)
async def test_reservation_checks_each_prerequisite_before_first_query(
    hass, monkeypatch, tmp_path, before, key, batch, conflict
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before) as (session, writer, receive):
        if key == "target":
            await receive(100, room(21.0))
            await edit(hass, session.entry, {GRANTS["target"]: True})
            domain, service, data = "number", "set_value", {"value": 20.5}
        else:
            domain, service = "switch", "turn_off" if before.boost else "turn_on"
            data = {}
        data["entity_id"] = ids(hass)[key]
        reserve = session.journal.reserve

        async def reserve_and_receive(*args):
            await reserve(*args)
            assert session._action is None and not session.pending.done()
            await receive(101, batch)
            assert session.pending.done() is conflict
            if not conflict:
                # The valid reservation would now start timing qualification.
                session.abort()

        monkeypatch.setattr(session.journal, "reserve", reserve_and_receive)
        async with asyncio.timeout(3):
            with pytest.raises(HomeAssistantError) as error:
                await hass.services.async_call(domain, service, data, blocking=True)
        assert error.value.translation_key == "bde_control_aborted"
        assert session.status == session.journal.record.status == "aborted"
        assert session.attempted == session.confirmed == 0
        assert session.pending is None and not session.blocked
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
