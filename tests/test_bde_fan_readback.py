"""Direct P2 replies are independent snapshots, including during boost."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.bde_display import BdeDisplay
from custom_components.proxon_hesp.const import (
    CONF_P2_REFERENCE_DISPLAY,
    DOMAIN,
    PROFILE,
    STALE_SECONDS,
)
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.decoder import Decoder, Reading
from custom_components.proxon_hesp.hesp.transport import (
    NoSupportedData,
    ReceiptReader,
    probe,
)
from tests.test_bde_boost_readback import DIRECT_ON
from tests.test_intensive_ventilation import OFF, checked_frame
from tools.replay_diagnosis import replay

CONTROLLER = "bde_controller_fan_level_readback"
REQUEST = "bde_requested_fan_level_readback"
ECO = "bde_eco_fan_level_readback"

# Minimal reference P2 responses, 2026-12-26. No query or write is needed.
REPLIES = {
    CONTROLLER: {
        2: bytes.fromhex("124000920100000402002c8d"),
        3: bytes.fromhex("12400092010000040300d00d"),
        4: bytes.fromhex("12400092010000040400978e"),
    },
    REQUEST: {
        2: bytes.fromhex("1240009d010000040200d656"),
        3: bytes.fromhex("1240009d0100000403002ad6"),
        4: bytes.fromhex("1240009d0100000404006d55"),
    },
    ECO: {
        2: bytes.fromhex("1240009601000004020092b5"),
        3: bytes.fromhex("124000960100000403006e35"),
    },
}


@pytest.mark.parametrize("key", REPLIES)
def test_recorded_levels_at_every_split(key):
    for level, frame in REPLIES[key].items():
        for split in range(len(frame) + 1):
            seen = []
            decoder = Decoder(lambda k, rs, seen=seen: seen.append((k, rs)))
            assert decoder.feed(frame[:split]) + decoder.feed(frame[split:]) == []
            assert seen == [(key, [Reading(key, level)])]
            assert decoder.stats.bde_fan_replies == 1
            assert decoder.stats.accepted == decoder.stats.bde_boost_replies == 0
            assert not decoder.buffer


@pytest.mark.parametrize("key", REPLIES)
def test_exact_route_full_point_length_and_checksum(key):
    good = REPLIES[key][3]
    invalid = [
        *(
            checked_frame(bytes.fromhex(h) + good[3:-2])
            for h in (
                "104000",
                "314000",
                "13c000",
                "224000",
                "e24100",
                "12c000",
                "124001",
            )
        ),
        checked_frame(good[:5] + b"\x01" + good[6:-2]),
        checked_frame(good[:6] + b"\x01" + good[7:-2]),
        checked_frame(good[:7] + b"\x02\x03"),
        checked_frame(good[:7] + b"\x08\x03\x00\x00\x00"),
        good[:-1] + bytes([good[-1] ^ 1]),
    ]
    for bad in invalid:
        seen = []
        decoder = Decoder(lambda k, rs, seen=seen: seen.append((k, rs)))
        assert decoder.feed(bad + good + OFF) == Decoder().feed(OFF)
        assert seen[0] == (key, [Reading(key, 3)])
        assert [k for k, _ in seen] == [key, "intensive_ventilation"]
        assert decoder.stats.bde_fan_replies == 1


@pytest.mark.parametrize("key", REPLIES)
def test_unsupported_level_clears_only_its_own_snapshot(key):
    for level in (0, 1, 4, 5, 0x300, 0x103, 0xFFFF):
        if level in REPLIES[key] or (key == ECO and level in (1, 4)):
            continue
        panel = BdeDisplay(p2_reference=True)
        decoder = Decoder(lambda k, rs, p=panel: p.observe(k, rs, 12))
        invalid = checked_frame(REPLIES[key][3][:8] + level.to_bytes(2, "little"))
        valid = b"".join(row[3] for row in REPLIES.values())
        assert decoder.feed(DIRECT_ON + valid + invalid) == []
        assert decoder.stats.value_rejected == 1
        assert decoder.stats.bde_fan_replies == 3
        assert panel.boost_readback(13) == {"active": True, "age_seconds": 1}
        for source in REPLIES:
            expected = None if source == key else {"level": 3, "age_seconds": 1}
            assert panel.fan_readback(source, 13) == expected


def test_independent_expiry_profile_and_connection_reset():
    panel = BdeDisplay()
    now = 100
    decoder = Decoder(lambda k, rs: panel.observe(k, rs, now))
    decoder.feed(REPLIES[REQUEST][3])
    panel.configure_p2_reference(True)
    assert panel.fan_readback(REQUEST, now) is None
    decoder.feed(REPLIES[REQUEST][4])
    assert panel.fan_readback(REQUEST, 99) is None
    now += 10
    decoder.feed(REPLIES[CONTROLLER][3])
    assert panel.fan_readback(REQUEST, 129.9) == {"level": 4, "age_seconds": 29}
    assert panel.fan_readback(REQUEST, 100 + STALE_SECONDS) is None
    assert panel.fan_readback(CONTROLLER, 130) == {"level": 3, "age_seconds": 20}
    panel.configure_p2_reference(False)
    panel.configure_p2_reference(True)
    assert panel.fan_readback(CONTROLLER, now) is None
    decoder.feed(REPLIES[ECO][2])
    panel.reset()
    assert panel.fan_readback(ECO, now) is None


def test_eco_and_stable_boost_replay():
    # Selected independent observations from stable phases, not a timed trace.
    data = b"".join(
        REPLIES[key][level]
        for levels in ((3, 3, 3), (2, 2, 2), (3, 3, 3), (4, 4, 3), (3, 3, 3))
        for key, level in zip((CONTROLLER, REQUEST, ECO), levels, strict=True)
    )
    result = replay(data, len(data))
    assert result["statistics"]["bde_fan_replies"] == 15
    assert result["statistics"]["accepted"] == 0
    assert result["readings"] == {
        key: {"count": 5, "first": 3, "last": 3} for key in REPLIES
    }
    for size in (1, 2, 7, 11, 12, 127):
        assert replay(data, size) == result


async def test_direct_replies_alone_cannot_validate_a_gateway():
    reader = asyncio.StreamReader()
    reader.feed_data(b"".join(row[3] for row in REPLIES.values()))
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


async def test_transition_readbacks_are_diagnostics_only(hass):
    reader = ReceiptReader()
    request3 = checked_frame(bytes.fromhex("118000e1000000040300"))
    status3 = checked_frame(bytes.fromhex("22400008020000081a100080"))
    reader.feed_data(request3 + status3 + OFF)
    writer = MagicMock()
    writer.wait_closed = AsyncMock()
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="PROXON",
        unique_id="fan-panel-test",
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
        assert all(runtime.diagnostics()[key] is None for key in REPLIES)
        last_rx = runtime.last_valid_received
        original = runtime.values.copy()
        assert original["fan_level"][0].value == 3
        assert original["controller_fan_level"][0].value == 3
        # Deliberately hold regular telemetry still to expose any cross-feed.
        for pairs in (
            [(REQUEST, 4), (CONTROLLER, 3)],
            [(REQUEST, 3), (CONTROLLER, 4)],
            [(CONTROLLER, 4), (REQUEST, 3)],
        ):
            reader.feed_data(b"".join(REPLIES[key][level] for key, level in pairs))
            await hass.async_block_till_done()
            info = await async_get_config_entry_diagnostics(hass, entry)
            for key, level in pairs:
                assert info[key]["level"] == level
                assert 0 <= info[key]["age_seconds"] < STALE_SECONDS
            assert info[ECO] is None
            assert set(REPLIES).isdisjoint(info["fresh_keys"])
            assert runtime.last_valid_received == last_rx
            assert runtime.values == original
        reader.feed_data(REPLIES[ECO][2])
        await hass.async_block_till_done()
        assert runtime.diagnostics()[ECO]["level"] == 2
        assert runtime.values == original
        reader.feed_eof()
        await hass.async_block_till_done()
        assert all(runtime.diagnostics()[key] is None for key in REPLIES)
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert runtime.diagnostics()["application_bytes_sent"] == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
