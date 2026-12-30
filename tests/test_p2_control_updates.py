"""Only refresh a P2 control on telemetry it uses or a change of access."""

import struct
from collections import Counter

import pytest
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const
from custom_components.proxon_hesp.bde_controls import BdeControl
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import ALL, DEFAULT, GRANTS, REF, create_entry, ids
from tests.test_bde_temperature_ha import _cycle
from tests.test_bde_transaction import COMFORT, ECO3, FILLER, frame, reply


@pytest.fixture
async def controls(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    reports = Counter()
    write = BdeControl.async_write_ha_state

    def counted(entity):
        reports[entity._key] += 1
        write(entity)

    monkeypatch.setattr(BdeControl, "async_write_ha_state", counted)
    async with replay.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        entities = ids(hass)
        await receive(101, b"".join(_cycle(COMFORT)))
        reports.clear()
        yield (
            session.runtime,
            receive,
            reports,
            lambda key: hass.states.get(entities[key]),
        )
        assert session.runtime.application_bytes_sent == 0
        assert not session.runtime._failed_listeners
        writer.write.assert_not_called()


async def test_irrelevant_read_does_not_report_controls(controls):
    rt, receive, reports, state = controls
    rt.capture.start()
    for i in range(10):
        await receive(102 + i * 0.05, FILLER)
    assert [b["hex"] for b in rt.capture.chunks] == [FILLER.hex()] * 10
    assert not reports
    assert state("target").state == "21.0"
    await receive(103, frame("118000", 0x0226, struct.pack("<f", 21.25)))
    assert reports == {"target": 1}
    reports.clear()
    await receive(104, COMFORT.telemetry()[1][1] + FILLER)
    assert reports == dict.fromkeys((*GRANTS, "duration"), 1)
    reports.clear()
    rt._notify()
    assert reports == dict.fromkeys((*GRANTS, "duration"), 1)
    await receive(105, None)
    assert all(state(key).state == "unavailable" for key in GRANTS)


@pytest.mark.parametrize(
    ("bad", "key", "expected"),
    [
        (frame("118000", 0x0226, bytes.fromhex("ffffffff")), "target", "21.0"),
        (frame("118000", 0x0227, bytes.fromhex("ffffffff")), "target", "unavailable"),
        (frame("118000", 0x020A, b"\xff\xff"), "mode", "unavailable"),
        (frame("118000", 0x00E1, b"\xff\xff"), "mode", "comfort"),
        (frame("224000", 0x051C, bytes.fromhex("ffffffff")), "boost", "off"),
        (frame("224000", 0x006C, bytes(4)), "boost", "off"),
        (frame("118000", 0x01F8, bytes.fromhex("ffffffff")), "boost", "unavailable"),
    ],
)
async def test_veto_in_a_mixed_read_is_visible(controls, bad, key, expected):
    _, receive, reports, state = controls
    assert state(key).state != "unavailable"
    await receive(102, bad + FILLER)
    assert state(key).state == expected
    if expected != "unavailable":
        assert state(key).attributes["write_blocked"]
    assert reports[key] == 1
    await receive(103, b"".join(_cycle(COMFORT)))
    assert state(key).state != "unavailable"
    assert "write_blocked" not in state(key).attributes


async def test_mode_survives_valve_transition_until_disconnect(controls):
    _, receive, _, state = controls
    for at, word in enumerate(("67000000", "47000000", "27000000"), 102):
        await receive(at, frame("224000", 0x006C, bytes.fromhex(word)))
        assert state("mode").state == "comfort"
        assert bool(state("mode").attributes.get("write_blocked")) == (at != 104)
    await receive(105, None)
    assert state("mode").state == "unavailable"


async def test_mode_expires_even_if_other_telemetry_continues(controls):
    _, receive, _, state = controls
    await receive(102, frame("224000", 0x006C, bytes.fromhex("67000000")))
    assert state("mode").state == "comfort"
    await receive(101 + const.STALE_SECONDS, FILLER)
    assert state("mode").state == "unavailable"


async def test_eco_reply_and_expiry_without_regular_telemetry(controls):
    _, receive, reports, state = controls
    await receive(102, b"".join(_cycle(ECO3)))
    assert state("eco_level").state == "3"
    reports.clear()
    await receive(102.1, reply(0x196, 3))
    assert state("eco_level").attributes["stored_level"] == 3
    assert reports == {"eco_level": 1}
    await receive(102.2, reply(0x196, 255) + FILLER)
    assert state("eco_level").attributes["stored_level"] is None
    await receive(102.3, reply(0x196, 3))
    assert state("eco_level").attributes["stored_level"] == 3
    await receive(109, FILLER)
    assert state("eco_level").attributes["stored_level"] is None
    await receive(102 + const.STALE_SECONDS, FILLER)
    assert state("eco_level").state == "unavailable"


async def test_failed_listener_retries_once_on_unrelated_telemetry(controls):
    rt, receive, _, _ = controls
    calls = 0

    def transient():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary reporting error")

    remove = rt.listen(transient, source="operating_mode")
    await receive(102, COMFORT.telemetry()[2][1])
    assert transient in rt._failed_listeners
    await receive(103, FILLER)
    assert calls == 2
    assert transient not in rt._failed_listeners
    await receive(104, FILLER)
    assert calls == 2
    remove()


async def test_conflicting_entry_on_unrelated_read_withdraws_access(hass, controls):
    rt, receive, reports, state = controls
    assert state("boost").state == "off"
    other = MockConfigEntry(domain=const.DOMAIN, unique_id="other", data=DEFAULT)
    other.add_to_hass(hass)
    with pytest.raises(HomeAssistantError):
        await rt.async_bde_control("boost", False)
    await receive(102, FILLER)
    assert all(state(key).state == "unavailable" for key in GRANTS)
    assert not rt._bde_session.reservations_started
    hass.config_entries.async_update_entry(other, data={**DEFAULT, "port": 5555})
    await receive(103, FILLER)
    assert state("boost").state == "off"
    assert state("target").state == "21.0"
    reports.clear()
    await receive(104, FILLER)
    assert not reports
