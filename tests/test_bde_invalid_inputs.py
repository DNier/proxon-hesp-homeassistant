"""A rejected cyclic measurement cannot leave P2 commands using older data."""

import asyncio
import struct

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import ALL, GRANTS, edit, ids
from tests.test_bde_temperature_ha import _cycle
from tests.test_bde_transaction import COMFORT, ECO3, frame, reply


def sample(point, value):
    route = "224000" if point == 0x051C else "118000"
    return frame(route, point, struct.pack("<f", value))


TARGET = sample(0x0227, 21.0)
ROOM = sample(0x0226, 21.25)
STOPPED = sample(0x051C, 0.0)
BAD_MODE = frame("118000", 0x020A, struct.pack("<H", 0xFFFF))
BAD_TARGET = sample(0x0227, float("nan"))
BAD_ROOM = sample(0x0226, float("nan"))
BAD_RPM = sample(0x051C, float("nan"))


@pytest.fixture
async def controls(hass, monkeypatch, tmp_path, request):
    hass.config.config_dir = str(tmp_path)
    monkeypatch.setattr(replay, "cycle", _cycle)
    state = getattr(request, "param", COMFORT)
    async with replay.replay(hass, monkeypatch, state) as (session, writer, receive):
        await edit(hass, session.entry, ALL)
        assert session.permissions == GRANTS.keys()
        yield session.runtime, ids(hass), receive
        assert session.journal.record is None and session.pending is None
        assert session.runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()


async def assert_refused(runtime, key, value):
    # A cached service request must fail even if the UI has not yet updated.
    async with asyncio.timeout(2):
        with pytest.raises(HomeAssistantError) as error:
            await runtime.async_bde_control(key, value)
    assert error.value.translation_key == "bde_control_unavailable"
    assert runtime._bde_session.journal.record is None
    assert runtime._bde_session.command_status() == ("idle", None)


@pytest.mark.parametrize("batch", [False, True], ids=["separate", "same-receive"])
@pytest.mark.parametrize(
    ("valid", "invalid"),
    [
        (TARGET, BAD_TARGET),
        (TARGET, sample(0x0227, 31.0)),
        (ROOM, BAD_ROOM),
        (STOPPED, BAD_RPM),
        (
            frame("118000", 0x20A, struct.pack("<H", 3)),
            BAD_MODE,
        ),
        (
            frame("118000", 0xE1, struct.pack("<H", 3)),
            frame("118000", 0xE1, struct.pack("<H", 5)),
        ),
    ],
    ids=[
        "target-nan",
        "target-high",
        "room-nan",
        "rpm-nan",
        "invalid-mode",
        "invalid-level",
    ],
)
async def test_last_validated_sample_controls_availability(
    hass, controls, batch, valid, invalid
):
    runtime, entities, receive = controls
    assert hass.states.is_state(entities["target"], "21.0")
    await receive(101, valid + invalid if batch else invalid)
    assert hass.states.is_state(entities["target"], "unavailable")
    await assert_refused(runtime, "target", 21.0)  # No false "unchanged".
    await assert_refused(runtime, "target", 20.5)
    if invalid == BAD_ROOM:
        # The room measurement is an extra prerequisite only for temperature.
        assert hass.states.is_state(entities["boost"], "off")
        assert hass.states.is_state(entities["mode"], "comfort")
    else:
        assert hass.states.is_state(entities["boost"], "unavailable")
        assert hass.states.is_state(entities["mode"], "unavailable")
        await assert_refused(runtime, "boost", False)
        await assert_refused(runtime, "boost", True)
        await assert_refused(runtime, "mode", "comfort")
    await receive(102, valid)
    if invalid == BAD_MODE:
        # A fresh mode cannot assign an older 0227 to Comfort.
        assert hass.states.is_state(entities["boost"], "unavailable")
        await assert_refused(runtime, "boost", False)
        await assert_refused(runtime, "boost", True)
        assert hass.states.is_state(entities["mode"], "comfort")
        assert hass.states.is_state(entities["target"], "unavailable")
        await assert_refused(runtime, "target", 21.0)
        await assert_refused(runtime, "target", 20.5)
        await receive(103, TARGET)
    assert hass.states.is_state(entities["target"], "21.0")
    assert hass.states.is_state(entities["boost"], "off")
    assert hass.states.is_state(entities["mode"], "comfort")


async def test_independent_inputs_need_their_own_replacement(hass, controls):
    runtime, entities, receive = controls
    await receive(101, BAD_TARGET + BAD_ROOM + BAD_RPM)
    assert runtime.diagnostics()["bde_controls"]["rejected_inputs"] == [
        "compressor_rpm",
        "room_temperature",
        "target_temperature",
    ]
    assert runtime.get("target_temperature").value == 21.0
    # A direct read of 0194 must never stand in for the missing cyclic 0227.
    await receive(102, reply(0x0194, 21.0) + STOPPED)
    assert hass.states.is_state(entities["boost"], "unavailable")
    await receive(103, TARGET)
    assert hass.states.is_state(entities["boost"], "off")
    assert hass.states.is_state(entities["target"], "unavailable")
    await assert_refused(runtime, "target", 20.5)
    assert runtime.diagnostics()["bde_controls"]["rejected_inputs"] == [
        "room_temperature"
    ]
    await receive(104, BAD_ROOM + ROOM)
    assert "rejected_inputs" not in runtime.diagnostics()["bde_controls"]
    assert hass.states.is_state(entities["target"], "21.0")


async def test_cached_number_call_cannot_report_unchanged(hass, controls):
    runtime, entities, receive = controls
    await receive(101, TARGET + BAD_TARGET)
    # HA filters unavailable entities before dispatching number.set_value.
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entities["target"], "value": 21.0},
        blocking=True,
    )
    assert runtime._bde_session.command_status() == ("idle", None)
    assert hass.states.is_state(entities["target"], "unavailable")


@pytest.mark.parametrize("controls", [ECO3], ids=["eco-winter"], indirect=True)
@pytest.mark.parametrize(
    ("invalid", "valid"),
    [(BAD_TARGET, TARGET), (BAD_RPM, STOPPED)],
    ids=["target", "rpm"],
)
async def test_invalid_common_input_also_inhibits_eco(hass, controls, invalid, valid):
    runtime, entities, receive = controls
    assert hass.states.is_state(entities["eco_level"], "3")
    await receive(101, invalid)
    assert hass.states.is_state(entities["eco_level"], "unavailable")
    await assert_refused(runtime, "eco_level", 2)
    await receive(102, valid)
    assert hass.states.is_state(entities["eco_level"], "3")
