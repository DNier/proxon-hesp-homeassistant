"""Direct 0191 answers are independent of node 30 and periodic mode telemetry."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.proxon_hesp.bde_display import BdeDisplay
from custom_components.proxon_hesp.const import STALE_SECONDS
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.decoder import Decoder, Reading
from custom_components.proxon_hesp.hesp.transport import NoSupportedData, probe
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, ECO3, frame, reply

MODE = "bde_mode_readback"
TARGET = "bde_target_readback"
COMFORT_REPLY = reply(0x191, 3)
ECO_REPLY = reply(0x191, 2)


@pytest.mark.parametrize(
    ("raw", "mode"), [(ECO_REPLY, "eco_winter"), (COMFORT_REPLY, "comfort")]
)
def test_direct_mode_is_an_observation_at_every_split(raw, mode):
    for split in range(len(raw) + 1):
        seen = []
        decoder = Decoder(lambda k, rs, seen=seen: seen.append((k, rs)))
        assert decoder.feed(raw[:split]) == []
        if split < len(raw):
            assert not seen
        assert decoder.feed(raw[split:]) == []
        assert seen == [(MODE, [Reading(MODE, mode)])]
        assert decoder.stats.bde_mode_replies == 1
        assert decoder.stats.bde_fan_replies == decoder.stats.bde_boost_replies == 0
        assert (
            decoder.stats.bde_target_replies == decoder.stats.bde_duration_replies == 0
        )
        assert decoder.stats.accepted == decoder.stats.value_rejected == 0
        assert not decoder.buffer


def test_same_point_on_node_30_stays_raw_and_mode_comes_from_020a():
    panel = BdeDisplay(p2_reference=True)
    decoder = Decoder(lambda k, rs: panel.observe(k, rs, 100))
    node_30 = frame("118007", 0x191, b"\x02\0")
    regular = frame("118000", 0x20A, b"\x04\0")
    assert decoder.feed(node_30) == [Reading("raw_118007_0191", "0200")]
    assert panel.setting_readback(MODE, 100) is None
    assert decoder.feed(COMFORT_REPLY + node_30 + regular) == [
        Reading("raw_118007_0191", "0200"),
        Reading("operating_mode", "stove"),
    ]
    assert panel.setting_readback(MODE, 100) == {"mode": "comfort", "age_seconds": 0}
    assert decoder.stats.accepted == 3
    assert decoder.stats.bde_mode_replies == 1


def test_route_selectors_length_and_checksum_must_match():
    payload = b"\x02\0"
    routes = ("104000", "314000", "13c000", "224000", "118000", "12c000", "124001")
    invalid = [
        *(frame(route, 0x191, payload) for route in routes),
        frame("124000", 0x10191, payload),
        frame("124000", 0x1000191, payload),
        *(frame("124000", 0x191, data) for data in (b"", b"\x02", payload + b"\0\0")),
        ECO_REPLY[:-1] + bytes([ECO_REPLY[-1] ^ 1]),
    ]
    seen = []
    decoder = Decoder(lambda k, rs: seen.append((k, rs)))
    assert decoder.feed(b"".join(invalid) + COMFORT_REPLY) == []
    assert seen == [(MODE, [Reading(MODE, "comfort")])]
    assert decoder.stats.checksum_rejected == decoder.stats.bde_mode_replies == 1


@pytest.mark.parametrize("code", (0, 1, 4, 5, 0x102, 0x200, 0x300, 0xFFFF))
def test_unconfirmed_code_clears_only_the_mode_snapshot(code):
    panel = BdeDisplay(p2_reference=True)
    now = 100
    decoder = Decoder(lambda k, rs: panel.observe(k, rs, now))
    assert decoder.feed(COMFORT_REPLY + reply(0x194, 21.0)) == []
    assert panel.setting_readback(MODE, now)["mode"] == "comfort"
    now += 4
    assert decoder.feed(reply(0x191, code)) == []
    assert decoder.stats.value_rejected == decoder.stats.bde_mode_replies == 1
    assert panel.setting_readback(MODE, now) is None
    assert panel.setting_readback(TARGET, now) == {
        "temperature_c": 21.0,
        "age_seconds": 4,
    }


def test_mode_is_reference_only_and_expires_independently():
    panel = BdeDisplay()
    now = 100
    decoder = Decoder(lambda k, rs: panel.observe(k, rs, now))
    decoder.feed(ECO_REPLY)
    assert panel.setting_readback(MODE, now) is None
    panel.configure_p2_reference(True)
    decoder.feed(ECO_REPLY)
    assert panel.setting_readback(MODE, now - 1) is None
    cutoff = now + STALE_SECONDS
    now += 10
    decoder.feed(reply(0x195, 30))
    assert panel.setting_readback(MODE, cutoff - 0.1) == {
        "mode": "eco_winter",
        "age_seconds": 29,
    }
    assert panel.setting_readback(MODE, cutoff) is None
    now = cutoff + 1
    decoder.feed(COMFORT_REPLY)
    panel.configure_p2_reference(False)
    panel.configure_p2_reference(True)
    assert panel.setting_readback(MODE, now) is None
    decoder.feed(COMFORT_REPLY)
    panel.reset()
    assert panel.setting_readback(MODE, now) is None


async def test_mode_replies_alone_cannot_validate_gateway():
    reader = asyncio.StreamReader()
    reader.feed_data(COMFORT_REPLY + ECO_REPLY + COMFORT_REPLY)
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


@pytest.mark.parametrize(
    ("before", "regular", "raw", "observed"),
    [
        (COMFORT, "comfort", ECO_REPLY, "eco_winter"),
        (ECO3, "eco_winter", COMFORT_REPLY, "comfort"),
    ],
)
async def test_ha_mode_reply_cannot_override_or_refresh_regular_mode(
    hass, monkeypatch, tmp_path, before, regular, raw, observed
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before, timers=True) as (
        session,
        writer,
        receive,
    ):
        runtime = session.runtime
        last_rx = runtime.last_valid_received
        original = runtime.values.copy()
        assert runtime.diagnostics()[MODE] is None
        await receive(105, raw)
        info = await async_get_config_entry_diagnostics(hass, session.entry)
        assert info[MODE] == {"mode": observed, "age_seconds": 0}
        assert info["statistics"]["bde_mode_replies"] == 1
        assert MODE not in info["fresh_keys"]
        assert runtime.values == original
        assert runtime.get("operating_mode").value == regular
        await receive(101 + STALE_SECONDS, raw)
        assert runtime.last_valid_received == last_rx
        assert runtime.get("operating_mode") is None
        assert runtime.diagnostics()[MODE] == {"mode": observed, "age_seconds": 0}
        await receive(102 + STALE_SECONDS, None)
        assert runtime.diagnostics()[MODE] is None
        assert runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
