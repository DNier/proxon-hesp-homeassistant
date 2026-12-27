"""Conservative 01F8 handling from raw diagnostics to the simulated HA entry."""

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp.bde_feedback import cyclic_sample
from custom_components.proxon_hesp.hesp.bde_transaction import FeedbackMismatch
from custom_components.proxon_hesp.hesp.decoder import Decoder, intensive_flag
from tests.test_audit_bde_boost import OFF, ON, PRESET, _export, _flag
from tests.test_bde_control_entities import ids
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import BOOST, COMFORT, Trace
from tools.audit_bde_boost import audit

UNKNOWN = _flag(0xFFFFFFFF)


def test_all_ones_preserves_raw_observation_across_every_split():
    for split in range(len(UNKNOWN) + 1):
        decoder = Decoder()
        readings = decoder.feed(UNKNOWN[:split]) + decoder.feed(UNKNOWN[split:])
        assert [(r.key, r.value) for r in readings] == [("raw_118000_01f8", "ffffffff")]
    for invalid in [b"", b"\x40", b"\x40\0\0", b"\x40\0\0\0\0", b"\xff" * 4]:
        assert intensive_flag(invalid) is None
        assert Decoder._value("intensive_ventilation", invalid) is None


@pytest.mark.parametrize("word", [0, 0x40, 0x840, 0x800, 0xFFFFFFFE, 0xFFFFFFBF])
def test_other_combinations_preserve_request_bit_and_raw_word(word):
    packet = _flag(word)
    expected = bool(word & 64)
    assert intensive_flag(packet[8:-2]) is expected
    assert cyclic_sample(packet) == ("boost", bytes([word & 64]))
    values = {r.key: r.value for r in Decoder().feed(packet)}
    assert values == {
        "intensive_ventilation": expected,
        "raw_118000_01f8": packet[8:-2].hex(),
    }


@pytest.mark.parametrize("state", [COMFORT, BOOST])
@pytest.mark.parametrize("merged", [True, False])
async def test_unknown_flag_invalidates_both_previous_states(
    hass, monkeypatch, tmp_path, state, merged
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, state, timers=True) as (session, writer, feed):
        rt = session.runtime
        registry = er.async_get(hass)
        binary = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )
        timer = registry.async_get_entity_id("sensor", DOMAIN, "panel_bde_boost_timer")
        switch = ids(hass)["boost"]
        expected = "on" if state.boost else "off"
        valid = ON if state.boost else OFF
        for entity in binary, switch:
            assert hass.states.is_state(entity, expected)
        await feed(101, valid + UNKNOWN if merged else UNKNOWN)
        assert rt.get("raw_118000_01f8").value == "ffffffff"
        assert rt.get("intensive_ventilation") is None
        assert rt.validated_input("intensive_ventilation") is None
        assert rt.boost_status() is None
        for entity in binary, switch, timer:
            assert hass.states.is_state(entity, "unavailable")
        await feed(102, UNKNOWN + valid if merged else valid)
        for entity in binary, switch:
            assert hass.states.is_state(entity, expected)
        assert rt.validated_input("intensive_ventilation").value is state.boost
        writer.write.assert_not_called()


@pytest.mark.parametrize("desired", [True, False])
def test_invalid_flag_is_a_veto_for_reservation_and_follow_up(desired):
    tx = Trace("boost", desired).tx
    for final in [False, True]:
        with pytest.raises(FeedbackMismatch) as err:
            tx.check_reservation(UNKNOWN, final=final)
        assert err.value.field == "boost"


@pytest.mark.parametrize(
    "sequence",
    [
        [OFF, PRESET, UNKNOWN, ON, OFF],
        [OFF, PRESET, ON, UNKNOWN, OFF],
        [OFF, PRESET, UNKNOWN, OFF],
    ],
)
def test_audit_cannot_infer_edges_across_an_unknown_word(tmp_path, sequence):
    path = _export(
        tmp_path / "capture", [(i * 1000, f) for i, f in enumerate(sequence)]
    )
    report = audit([path])
    assert report["on_reports"] == sequence.count(ON)
    assert report["off_reports"] == sequence.count(OFF)
    assert report["invalid_flag_values"] == 1
    assert report["complete_runs"] == 0
    assert report["starts"] == int(sequence[2] == ON)
    assert report["stops"] == int(sequence[-2] == ON)
