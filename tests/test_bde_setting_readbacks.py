"""Passive 0194/0195 replies are snapshots, never periodic P2 telemetry."""

import asyncio
import struct
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.bde_display import BdeDisplay
from custom_components.proxon_hesp.const import DOMAIN, STALE_SECONDS
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.decoder import Decoder, Reading
from custom_components.proxon_hesp.hesp.transport import NoSupportedData, probe
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import BOOST, COMFORT, frame, reply
from tests.test_intensive_ventilation import OFF

TARGET = "bde_target_readback"
DURATION = "bde_boost_duration_readback"
SETTINGS = reply(0x194, 20.5) + reply(0x195, 30)


@pytest.mark.parametrize(
    ("dp", "key", "value"),
    [(0x194, TARGET, 20.5), (0x194, TARGET, 21.0), (0x195, DURATION, 30)],
)
def test_isolated_setting_at_every_split(dp, key, value):
    raw = reply(dp, value)
    for split in range(len(raw) + 1):
        seen = []
        decoder = Decoder(lambda k, rs, seen=seen: seen.append((k, rs)))
        assert decoder.feed(raw[:split]) == []
        if split < len(raw):
            assert not seen
        assert decoder.feed(raw[split:]) == []
        assert seen == [(key, [Reading(key, value)])]
        assert type(seen[0][1][0].value) is type(value)
        assert decoder.stats.bde_target_replies == int(key == TARGET)
        assert decoder.stats.bde_duration_replies == int(key == DURATION)
        assert decoder.stats.bde_fan_replies == decoder.stats.bde_boost_replies == 0
        assert decoder.stats.accepted == decoder.stats.value_rejected == 0
        assert not decoder.buffer


@pytest.mark.parametrize(("dp", "value"), [(0x194, 21.0), (0x195, 30)])
def test_wrong_route_selector_length_or_checksum_cannot_publish(dp, value):
    good = reply(dp, value)
    payload = good[8:-2]
    routes = ("104000", "314000", "13c000", "224000", "118000", "12c000", "124001")
    invalid = [
        *(frame(route, dp, payload) for route in routes),
        frame("124000", dp | (1 << 16), payload),
        frame("124000", dp | (1 << 24), payload),
        frame("124000", dp, payload[:-1]),
        frame("124000", dp, payload + b"\0"),
        frame("124000", dp, b"\x1e\0"),
        good[:-1] + bytes([good[-1] ^ 1]),
    ]
    seen = []
    decoder = Decoder(lambda k, rs: seen.append(k))
    for bad in invalid:
        assert decoder.feed(bad) == []
        assert not seen
    assert decoder.stats.checksum_rejected == 1
    assert decoder.feed(good + OFF) == Decoder().feed(OFF)
    assert seen == [TARGET if dp == 0x194 else DURATION, "intensive_ventilation"]


@pytest.mark.parametrize(
    ("key", "invalid"),
    [
        *(
            (TARGET, reply(0x194, value))
            for value in (
                17.5,
                20.500002,
                20.75,
                20.999998,
                30.5,
                0,
                float("nan"),
                float("inf"),
            )
        ),
        (TARGET, frame("124000", 0x194, struct.pack(">f", 20.5))),
        *((DURATION, reply(0x195, value)) for value in (0, 1, 29, 31, 60, 120, 255)),
    ],
)
def test_unconfirmed_value_invalidates_only_its_own_setting(key, invalid):
    panel = BdeDisplay(p2_reference=True)
    now = 100
    decoder = Decoder(lambda k, rs: panel.observe(k, rs, now))
    assert decoder.feed(SETTINGS) == []
    now += 5
    assert decoder.feed(invalid) == []
    assert decoder.stats.value_rejected == 1
    assert decoder.stats.bde_target_replies == decoder.stats.bde_duration_replies == 1
    assert panel.setting_readback(key, now) is None
    if key == TARGET:
        assert panel.setting_readback(DURATION, now) == {
            "minutes": 30,
            "age_seconds": 5,
        }
    else:
        assert panel.setting_readback(TARGET, now) == {
            "temperature_c": 20.5,
            "age_seconds": 5,
        }


def test_independent_expiry_profile_and_connection_reset():
    panel = BdeDisplay()
    now = 100
    decoder = Decoder(lambda k, rs: panel.observe(k, rs, now))
    decoder.feed(SETTINGS)
    panel.configure_p2_reference(True)
    assert all(panel.setting_readback(k, now) is None for k in (TARGET, DURATION))
    decoder.feed(SETTINGS)
    assert all(panel.setting_readback(k, now - 1) is None for k in (TARGET, DURATION))
    now += 10
    decoder.feed(reply(0x194, 21.0))
    cutoff = 100 + STALE_SECONDS
    assert panel.setting_readback(DURATION, cutoff - 0.1)["minutes"] == 30
    assert panel.setting_readback(DURATION, cutoff) is None
    assert panel.setting_readback(TARGET, cutoff) == {
        "temperature_c": 21.0,
        "age_seconds": 20,
    }
    assert panel.setting_readback(TARGET, cutoff + 10) is None
    now = cutoff + 11
    decoder.feed(SETTINGS)
    panel.configure_p2_reference(False)
    panel.configure_p2_reference(True)
    assert all(panel.setting_readback(k, now) is None for k in (TARGET, DURATION))
    decoder.feed(SETTINGS)
    panel.reset()
    assert all(panel.setting_readback(k, now) is None for k in (TARGET, DURATION))


async def test_settings_alone_do_not_validate_gateway():
    reader = asyncio.StreamReader()
    reader.feed_data(SETTINGS * 3)
    writer = MagicMock()
    writer.wait_closed = AsyncMock()
    with patch(
        "custom_components.proxon_hesp.hesp.transport.open_stream",
        return_value=(reader, writer),
    ):
        with pytest.raises(NoSupportedData):
            await probe("gateway.test", 4196, timeout=0.02)
    writer.write.assert_not_called()
    writer.writelines.assert_not_called()


@pytest.mark.parametrize("before", [COMFORT, BOOST], ids=["off", "active-at-start"])
async def test_settings_do_not_update_target_timer_or_freshness(
    hass, monkeypatch, tmp_path, before
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before, timers=True) as (
        session,
        writer,
        receive,
    ):
        runtime = session.runtime
        original = runtime.values.copy()
        last_rx = runtime.last_valid_received
        assert all(runtime.diagnostics()[k] is None for k in (TARGET, DURATION))
        await receive(105, SETTINGS)
        info = await async_get_config_entry_diagnostics(hass, session.entry)
        assert info[TARGET] == {"temperature_c": 20.5, "age_seconds": 0}
        assert info[DURATION] == {"minutes": 30, "age_seconds": 0}
        assert {TARGET, DURATION}.isdisjoint(info["fresh_keys"])
        assert runtime.get("target_temperature").value == 21.0
        assert runtime.values == original
        registry = er.async_get(hass)
        status = registry.async_get_entity_id("sensor", DOMAIN, "panel_bde_boost_timer")
        minutes = registry.async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_boost_remaining"
        )
        assert hass.states.is_state(status, "active_unknown" if before.boost else "off")
        assert hass.states.is_state(minutes, "unknown" if before.boost else "0")
        await receive(101 + STALE_SECONDS, SETTINGS)
        assert runtime.last_valid_received == last_rx
        assert runtime.get("target_temperature") is None
        assert runtime.get("intensive_ventilation") is None
        assert runtime.diagnostics()[DURATION]["age_seconds"] == 0
        await receive(102 + STALE_SECONDS, None)
        assert all(runtime.diagnostics()[k] is None for k in (TARGET, DURATION))
        assert runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
