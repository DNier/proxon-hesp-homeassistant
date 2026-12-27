"""Passive 019A observations must stay independent of the regular 01F8 signal."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.bde_display import BdeDisplay
from custom_components.proxon_hesp.const import (
    CONF_P2_REFERENCE_DISPLAY,
    DOMAIN,
    PROFILE,
    STALE_SECONDS,
)
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.decoder import (
    BDE_BOOST_KEY,
    Decoder,
    Reading,
    decode_bde_boost,
)
from custom_components.proxon_hesp.hesp.transport import (
    NoSupportedData,
    ReceiptReader,
    probe,
)
from tests.test_intensive_ventilation import OFF, ON, checked_frame
from tools.replay_diagnosis import replay

# Minimal reference P2 responses, 2026-12-26. The two Off replies are identical.
DIRECT_OFF = bytes.fromhex("1240009a0100000200738e")
DIRECT_ON = bytes.fromhex("1240009a0100000201875f")
RESERVED = checked_frame(DIRECT_ON[:8] + b"\x02")


@pytest.mark.parametrize("reply,active", [(DIRECT_OFF, False), (DIRECT_ON, True)])
def test_observation_at_every_split_without_regular_readings(reply, active):
    for split in range(len(reply) + 1):
        seen = []
        decoder = Decoder(lambda k, rs, seen=seen: seen.append((k, rs)))
        assert decoder.feed(reply[:split]) + decoder.feed(reply[split:]) == []
        assert seen == [(BDE_BOOST_KEY, [Reading(BDE_BOOST_KEY, active)])]
        assert decoder.stats.bde_boost_replies == 1
        assert decoder.stats.accepted == decoder.stats.value_rejected == 0
        assert not decoder.buffer


def test_no_truthiness_or_extra_bytes():
    assert decode_bde_boost(b"\x00") is False
    assert decode_bde_boost(b"\x01") is True
    for byte in range(2, 256):
        assert decode_bde_boost(bytes([byte])) is None
    for payload in (b"", b"\x01\x00", b"\x00\x01", b"\x40\x00\x00\x00"):
        assert decode_bde_boost(payload) is None


@pytest.mark.parametrize(
    "bad",
    [
        # Queries, SETs, ACKs, controller and other endpoints, same DP.
        *(
            checked_frame(bytes.fromhex(h) + DIRECT_ON[3:-2])
            for h in ("104000", "314000", "134000", "224000", "12c000", "124001")
        ),
        checked_frame(bytes.fromhex("1240009b0100000201")),
        checked_frame(bytes.fromhex("1240009a0101000201")),
        checked_frame(bytes.fromhex("1240009a0100010201")),
        checked_frame(bytes.fromhex("1240009a01000000")),
        checked_frame(bytes.fromhex("1240009a010000040100")),
        DIRECT_ON[:-1] + bytes([DIRECT_ON[-1] ^ 1]),
    ],
)
def test_only_exact_valid_identity_and_stream_recovers(bad):
    seen = []
    decoder = Decoder(lambda k, rs: seen.append((k, rs)))
    assert decoder.feed(bad) == []
    assert not seen
    assert decoder.feed(DIRECT_OFF + ON) == Decoder().feed(ON)
    assert [k for k, _ in seen] == [BDE_BOOST_KEY, "intensive_ventilation"]
    assert seen[0][1][0].value is False


def test_replay_preserves_both_sources_and_repeated_off():
    # Selected, non-contiguous pairs. Replay does not infer a SET or its timing.
    frames = OFF + DIRECT_OFF + ON + DIRECT_ON + OFF + DIRECT_OFF
    result = replay(frames, len(frames))
    for size in (1, 2, 7, 11, 19):
        assert replay(frames, size) == result
    for key in ("intensive_ventilation", BDE_BOOST_KEY):
        assert result["readings"][key] == {"count": 3, "first": False, "last": False}
    assert result["statistics"]["bde_boost_replies"] == 3
    assert result["statistics"]["accepted"] == 3


def test_profile_age_reset_and_reserved_byte_in_same_batch():
    panel = BdeDisplay()
    decoder = Decoder(lambda key, rows: panel.observe(key, rows, 100))
    decoder.feed(DIRECT_ON)
    assert panel.boost_readback(100) is None
    panel.configure_p2_reference(True)
    assert panel.boost_readback(100) is None
    decoder.feed(DIRECT_OFF + RESERVED)
    assert panel.boost_readback(100) is None
    assert decoder.stats.value_rejected == 1
    decoder.feed(RESERVED + DIRECT_ON + OFF)
    assert panel.boost_readback(99) is None
    assert panel.boost_readback(129.9) == {"active": True, "age_seconds": 29}
    assert panel.boost_readback(100 + STALE_SECONDS) is None
    decoder.feed(DIRECT_OFF)
    panel.configure_p2_reference(False)
    panel.configure_p2_reference(True)
    assert panel.boost_readback(100) is None
    decoder.feed(DIRECT_ON)
    panel.reset()
    assert panel.boost_readback(100) is None


async def test_reply_only_cannot_validate_gateway():
    reader = asyncio.StreamReader()
    reader.feed_data(DIRECT_ON * 3)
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


async def test_real_ha_diagnostics_separate_from_sensor_and_transport(hass, frames):
    reader = ReceiptReader()
    reader.feed_data(frames["0xe1"] + OFF)
    writer = MagicMock()
    writer.wait_closed = AsyncMock()
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="PROXON",
        unique_id="panel-test",
        data={"host": "gateway.test", "port": 4196, "profile": PROFILE},
        options={CONF_P2_REFERENCE_DISPLAY: True},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.proxon_hesp.hesp.transport.open_stream",
        return_value=(reader, writer),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = entry.runtime_data
        sensor = er.async_get(hass).async_get_entity_id(
            "binary_sensor", DOMAIN, "panel-test_intensive_ventilation"
        )
        assert hass.states.get(sensor).state == "off"
        assert runtime.diagnostics()[BDE_BOOST_KEY] is None
        last_rx = runtime.last_valid_received
        last_flag = runtime.values["intensive_ventilation"]

        reader.feed_data(DIRECT_ON)
        await hass.async_block_till_done()
        info = await async_get_config_entry_diagnostics(hass, entry)
        assert info[BDE_BOOST_KEY]["active"] is True
        assert BDE_BOOST_KEY not in info["fresh_keys"]
        assert runtime.last_valid_received == last_rx
        assert runtime.values["intensive_ventilation"] == last_flag
        assert hass.states.get(sensor).state == "off"

        reader.feed_data(ON + DIRECT_OFF)
        await hass.async_block_till_done()
        assert runtime.diagnostics()[BDE_BOOST_KEY]["active"] is False
        assert hass.states.get(sensor).state == "on"
        reader.feed_data(DIRECT_ON + RESERVED)
        await hass.async_block_till_done()
        assert runtime.diagnostics()[BDE_BOOST_KEY] is None
        assert hass.states.get(sensor).state == "on"
        reader.feed_data(DIRECT_OFF)
        await hass.async_block_till_done()
        assert runtime.diagnostics()[BDE_BOOST_KEY]["active"] is False
        reader.feed_eof()
        await hass.async_block_till_done()
        assert runtime.diagnostics()[BDE_BOOST_KEY] is None
        assert hass.states.get(sensor).state == "unavailable"
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert runtime.diagnostics()["application_bytes_sent"] == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
