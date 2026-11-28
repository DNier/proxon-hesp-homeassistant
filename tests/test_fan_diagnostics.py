"""Recorded controller levels/control values; bounded, opt-in HA diagnostics."""

import asyncio
import struct
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.const import DOMAIN, PROFILE
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.checksum import checksum
from custom_components.proxon_hesp.hesp.decoder import Decoder

# 2026-10-20/21: identical captured wire frame; two independent BDE level-2
# references lie inside stable complete-word intervals. This CRC is recorded.
WINTER_LEVEL_TWO_FRAME = "2240000802000008121300820001"
# Recorded CRC; the display comparison is separately time-bound by validated
# Recorder receipts. The retained wire capture ends before the photo.
LEVEL_TWO_80001312_FRAME = "22400008020000081213008079a2"
# Minimal recorded frame; its complete word has an independently time-bound
# main-page comparison. No general bit-15 rule follows from this reference.
LEVEL_TWO_82009312_FRAME = "224000080200000812930082069f"

# Fixed recorded frames/checksums with display-validated controller levels.
LEVELS = [
    ("22400008020000081a100080b2dc", 3),
    ("22400008020000080a100080f28f", 1),
    ("2240000802000008221400803934", 4),
    ("2240000802000008221500806ff9", 4),
    ("22400008020000082211008084cd", 4),
    ("22400008020000081a130080d98b", 3),
    # 2026-10-09: fixed captured CRC, independently displayed controller level 3.
    ("22400008020000081a130082a028", 3),
    (WINTER_LEVEL_TWO_FRAME, 2),
    (LEVEL_TWO_80001312_FRAME, 2),
    (LEVEL_TWO_82009312_FRAME, 2),
    ("224000080200000822100080d200", 4),
    ("22400008020000081210008012f5", 2),
    ("22400008020000081a92008089d8", 3),
    ("22400008020000081a930080df15", 3),
]
# Minimal checksum-verified recorded transition words. Their fan-level meaning
# has no independent display confirmation; requested level is not a reference.
TRANSITION_WORDS = [
    "22400008020000081a1200808f46",
    "22400008020000081a110080e411",
    "22400008020000081a130090c492",
    "22400008020000081a110090f908",
]
CONTROLS = [
    ("224000d7000000100080a2450080a245a292", (5200.0, 5200.0)),
    ("224000d70000001000401c4500401c452299", (2500.0, 2500.0)),
    ("224000d70000001000401c4600401c465b23", (10000.0, 10000.0)),
    ("224000d70000001000007a4500007a459941", (4000.0, 4000.0)),
    ("224000d70000001000401c4600c0da450bbb", (10000.0, 7000.0)),
]
UNMATCHED_CONTROL_FRAME = "224000d7000000100000fa440080bb45dcd9"
CONTROL_KEYS = ("fan_supply_control", "fan_extract_control")
KEYS = ("controller_fan_level", *CONTROL_KEYS)
PERCENT_KEYS = tuple(f"{key}_percent" for key in CONTROL_KEYS)
ENTITY_KEYS = ("controller_fan_level", *PERCENT_KEYS)


# Display/Recorder reference: observed payload, not a captured wire checksum.
# Framing and CRC are synthesized only to replay the existing decoder path.
WINTER_RUNOUT_BODY = bytes.fromhex("22400008020000081a110082")


def checked(body):
    """Synthetic invalid data gets a valid CRC to exercise value validation."""
    return body + checksum(body).to_bytes(2, "little")


def curve(dp, values):
    return checked(
        b"\x22\x40\x00"
        + dp.to_bytes(2, "little")
        + b"\0\0\x20"
        + struct.pack("<4f", *values)
    )


CURVES = curve(0xD2, (25, 40, 52, 100)) + curve(0xD3, (25, 52, 70, 100))


@pytest.mark.parametrize("raw,expected", LEVELS + CONTROLS)
def test_recorded_diagnostics_at_every_stream_split(raw, expected):
    frame = bytes.fromhex(raw)
    expected_values = (
        dict(zip(CONTROL_KEYS, expected, strict=True))
        if isinstance(expected, tuple)
        else {"controller_fan_level": expected}
    )
    for split in range(len(frame) + 1):
        decoder = Decoder()
        readings = decoder.feed(frame[:split]) + decoder.feed(frame[split:])
        assert {
            r.key: r.value
            for r in readings
            if r.key not in ("experimental_status_0208", "raw_0208")
        } == expected_values


def test_display_observed_winter_payload_at_every_stream_split():
    frame = checked(WINTER_RUNOUT_BODY)
    for split in range(len(frame) + 1):
        decoder = Decoder()
        readings = decoder.feed(frame[:split]) + decoder.feed(frame[split:])
        assert {r.key: r.value for r in readings} == {
            "controller_fan_level": 3,
            "experimental_status_0208": "1a110082",
            "raw_0208": "1a110082",
        }
        assert decoder.stats.checksum_rejected == 0


@pytest.mark.parametrize(
    "raw",
    [
        LEVELS[0][0],
        CONTROLS[0][0],
        WINTER_LEVEL_TWO_FRAME,
        LEVEL_TWO_80001312_FRAME,
        LEVEL_TWO_82009312_FRAME,
    ],
)
def test_invalid_identity_and_crc_rejected_with_recovery(raw):
    frame = bytes.fromhex(raw)
    for index, value in ((0, 0x11), (1, 0x41), (2, 1), (3, 0x09), (5, 1), (7, 0)):
        body = bytearray(frame[:-2])
        body[index] = value
        assert Decoder().feed(checked(body)) == []
    for bit in range(len(frame) * 8):
        damaged = bytearray(frame)
        damaged[bit // 8] ^= 1 << (bit % 8)
        assert Decoder().feed(damaged + frame) == Decoder().feed(frame)


@pytest.mark.parametrize(
    "status",
    [
        0,
        0xFFFFFFFF,
        0x80001002,
        0x8000102A,
        0x80001032,
        0x8000103A,
        0x8000111A,
        0x80009212,
        0x80009322,
        0x8080121A,
        0x8000135A,
        0x80001112,
        0x80001212,
        0x90001312,
        0x9200131A,
        0x92001312,
        0x8200101A,
        0x8200121A,
        0x82001212,
        0x82009212,
        0x8200931A,
        0x82009322,
    ],
)
def test_unknown_status_is_not_a_guessed_level(status):
    header = bytes.fromhex(LEVELS[0][0])[:8]
    readings = Decoder().feed(checked(header + struct.pack("<I", status)))
    assert [r.key for r in readings] == ["experimental_status_0208", "raw_0208"]


@pytest.mark.parametrize("stopped", (False, True))
def test_additional_level_two_word_does_not_extend_bde_display(stopped):
    from custom_components.proxon_hesp.bde_display import BdeDisplay
    from tests.test_bde_display import MODE, RPM, STOPPED, VALVES

    display = BdeDisplay()
    decoder = Decoder(lambda source, readings: display.observe(source, readings, now))
    stream = MODE + bytes.fromhex(LEVEL_TWO_80001312_FRAME) + VALVES
    stream += STOPPED if stopped else RPM
    for now in (0, 5, 10, 15, 20):
        readings = decoder.feed(stream)
        assert [r.value for r in readings if r.key == "controller_fan_level"] == [2]
        assert display.value(now) is None


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -1.0, 10001.0])
@pytest.mark.parametrize("channel", [0, 1])
def test_invalid_control_does_not_hide_valid_sibling(invalid, channel):
    values = [5200.25, 5200.25]
    values[channel] = invalid
    header = bytes.fromhex(CONTROLS[0][0])[:8]
    readings = Decoder().feed(checked(header + struct.pack("<2f", *values)))
    assert {r.key: r.value for r in readings} == {CONTROL_KEYS[1 - channel]: 5200.25}


async def test_enabled_diagnostics_missing_expiry_recovery_disconnect(hass, frames):
    reader = asyncio.StreamReader()
    reader.feed_data(frames["0xe1"])

    @asynccontextmanager
    async def receiver(*args):
        yield reader

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="PROXON",
        unique_id="stable-unit",
        data={"host": "private.test", "port": 4196, "profile": PROFILE},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    ids = {
        key: registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"stable-unit_{key}",
            config_entry=entry,
            suggested_object_id=f"my_{key}",
            disabled_by=None,
        ).entity_id
        for key in ENTITY_KEYS
    }
    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for key, entity_id in ids.items():
            state = hass.states.get(entity_id)
            assert state.state == "unavailable"
            assert registry.async_get(entity_id).disabled_by is None
            assert state.attributes.get("unit_of_measurement") == (
                "%" if key in PERCENT_KEYS else None
            )
            assert "state_class" not in state.attributes
            assert "device_class" not in state.attributes

        valid = bytes.fromhex(LEVELS[3][0] + CONTROLS[-1][0])
        reader.feed_data(valid)
        await hass.async_block_till_done()
        assert hass.states.get(ids["controller_fan_level"]).state == "4"
        assert all(hass.states.get(ids[k]).state == "unavailable" for k in PERCENT_KEYS)
        reader.feed_data(CURVES)
        await hass.async_block_till_done()
        assert [float(hass.states.get(ids[k]).state) for k in ENTITY_KEYS] == [
            4,
            100,
            70,
        ]
        for raw, expected in [
            *LEVELS[-2:],
            (checked(WINTER_RUNOUT_BODY).hex(), 3),
            (WINTER_LEVEL_TWO_FRAME, 2),
            (LEVEL_TWO_80001312_FRAME, 2),
        ]:
            reader.feed_data(bytes.fromhex(raw))
            await hass.async_block_till_done()
            assert hass.states.get(ids["controller_fan_level"]).state == str(expected)
        runtime = entry.runtime_data
        # Repeated unsupported transition words must not keep an old level fresh.
        # Other validated channels continue to update on the same connection.
        reading, timestamp = runtime.values["controller_fan_level"]
        runtime.values["controller_fan_level"] = (reading, timestamp - 31)
        old_level = runtime.values["controller_fan_level"]
        for raw in TRANSITION_WORDS:
            reader.feed_data(bytes.fromhex(raw + CONTROLS[0][0]))
            await hass.async_block_till_done()
            assert runtime.values["controller_fan_level"] == old_level
            assert hass.states.get(ids["controller_fan_level"]).state == "unavailable"
            assert all(
                float(hass.states.get(ids[key]).state) == 52 for key in PERCENT_KEYS
            )
        reader.feed_data(bytes.fromhex(WINTER_LEVEL_TWO_FRAME))
        await hass.async_block_till_done()
        assert hass.states.get(ids["controller_fan_level"]).state == "2"
        invalid = checked(valid[:8] + b"\xff" * 4)
        invalid += checked(bytes.fromhex(CONTROLS[0][0])[:8] + b"\xff" * 8)
        previous = {key: runtime.values[key] for key in KEYS}
        reader.feed_data(invalid)
        await hass.async_block_till_done()
        assert {key: runtime.values[key] for key in KEYS} == previous
        for key in KEYS:
            reading, timestamp = runtime.values[key]
            runtime.values[key] = (reading, timestamp - 31)
        runtime._notify()
        assert all(hass.states.get(i).state == "unavailable" for i in ids.values())
        reader.feed_data(valid)
        await hass.async_block_till_done()
        assert [float(hass.states.get(ids[k]).state) for k in ENTITY_KEYS] == [
            4,
            100,
            70,
        ]
        # An extract curve expiring cannot hide the independent supply channel.
        for stage in range(1, 5):
            key = f"fan_extract_stage_{stage}"
            reading, timestamp = runtime.values[key]
            runtime.values[key] = (reading, timestamp - 31)
        runtime._notify()
        assert hass.states.get(ids[PERCENT_KEYS[0]]).state == "100.0"
        assert hass.states.get(ids[PERCENT_KEYS[1]]).state == "unavailable"
        channel = runtime.diagnostics()["fan_control"]["extract"]
        assert channel == {
            "raw_control": 7000.0,
            "configured_stages_percent": [None] * 4,
            "matched_percent": None,
            "status": "incomplete_curve",
        }
        reader.feed_data(CURVES)
        await hass.async_block_till_done()
        assert hass.states.get(ids[PERCENT_KEYS[1]]).state == "70.0"
        # Valid but uncorroborated values must not become a guessed percentage.
        header = bytes.fromhex(CONTROLS[0][0])[:8]
        reader.feed_data(checked(header + struct.pack("<2f", 6000, 0)))
        await hass.async_block_till_done()
        assert all(hass.states.get(ids[k]).state == "unavailable" for k in PERCENT_KEYS)
        reader.feed_data(curve(0xD3, (0, 52, 70, 100)))
        await hass.async_block_till_done()
        assert hass.states.get(ids[PERCENT_KEYS[0]]).state == "unavailable"
        assert hass.states.get(ids[PERCENT_KEYS[1]]).state == "0.0"

        # This archived frame was received with fresh complete curves for both fans.
        reader.feed_data(
            bytes.fromhex(UNMATCHED_CONTROL_FRAME) + curve(0xD3, (25, 40, 52, 100))
        )
        await hass.async_block_till_done()
        assert all(hass.states.get(ids[k]).state == "unavailable" for k in PERCENT_KEYS)
        diagnostic = await async_get_config_entry_diagnostics(hass, entry)
        assert diagnostic["fan_control"] == {
            direction: {
                "raw_control": raw,
                "configured_stages_percent": [25, 40, 52, 100],
                "matched_percent": None,
                "status": "no_matching_stage",
            }
            for direction, raw in (("supply", 2000.0), ("extract", 6000.0))
        }
        assert diagnostic["application_bytes_sent"] == 0
        assert not diagnostic["capture"]["chunks"]

        reading, timestamp = runtime.values[CONTROL_KEYS[0]]
        runtime.values[CONTROL_KEYS[0]] = (reading, timestamp - 31)
        export = runtime.diagnostics()["fan_control"]
        assert export["supply"]["raw_control"] is None
        assert export["supply"]["status"] == "control_not_fresh"
        assert export["extract"]["raw_control"] == 6000.0

        reader.feed_eof()
        await hass.async_block_till_done()
        assert all(hass.states.get(i).state == "unavailable" for i in ids.values())
        assert all(
            channel["status"] == "disconnected" and channel["raw_control"] is None
            for channel in runtime.diagnostics()["fan_control"].values()
        )
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not runtime.listeners


@pytest.mark.parametrize(
    "supply,extract,controls,expected",
    [
        ((25, 40, 52, 100), (25, 40, 52, 100), (5200, 5200), (52, 52)),
        ((31, 50, 70, 100), (25, 50, 70, 100), (3100, 2500), (31, 25)),
        ((25, 50, 70, 100), (25, 47, 67, 100), (7000, 6700), (70, 67)),
        ((25, 40, 52, 100), (25, 40, 52, 100), (10000, 7000), (100, None)),
        ((25, 40, 52, 100), (25, 40, 52, 100), (5200.005, 5200.25), (52, None)),
        ((float("nan"), 40, 52, 100), (25, 40, 52, 100), (2500, 2500), (None, 25)),
    ],
)
async def test_percent_matches_independent_received_curves(
    hass, supply, extract, controls, expected
):
    import time

    from custom_components.proxon_hesp.coordinator import ProxonRuntime
    from custom_components.proxon_hesp.sensor import DESCRIPTIONS, ProxonSensor

    entry = MockConfigEntry(domain=DOMAIN, unique_id="percent-unit")
    runtime = entry.runtime_data = ProxonRuntime(hass, "gateway.test", 4196)
    runtime.connected = True
    stream = curve(0xD2, supply) + curve(0xD3, extract)
    stream += checked(bytes.fromhex(CONTROLS[0][0])[:8] + struct.pack("<2f", *controls))
    for reading in Decoder().feed(stream):
        runtime.values[reading.key] = (reading, time.monotonic())
    sensors = [
        ProxonSensor(entry, next(d for d in DESCRIPTIONS if d.key == key))
        for key in PERCENT_KEYS
    ]
    assert [sensor.native_value for sensor in sensors] == list(expected)
    assert [sensor.available for sensor in sensors] == [e is not None for e in expected]


@pytest.mark.parametrize("raw", TRANSITION_WORDS)
def test_recorded_transition_preserves_independent_readings_at_every_split(raw):
    from tests.test_operating_telemetry import HEATING, STOPPED

    # Status and RPM have different transition times. Neither the status nor
    # valid fan controls may suppress or substitute a fresh RPM observation.
    stream = bytes.fromhex(LEVELS[0][0] + raw + CONTROLS[0][0]) + HEATING + STOPPED
    for split in range(len(stream) + 1):
        decoder = Decoder()
        readings = decoder.feed(stream[:split]) + decoder.feed(stream[split:])
        assert [r.value for r in readings if r.key == "controller_fan_level"] == [3]
        assert [r.value for r in readings if r.key == "compressor_rpm"] == [
            4847.17626953125,
            0.0,
        ]
        assert {r.key: r.value for r in readings if r.key in CONTROL_KEYS} == {
            "fan_supply_control": 5200.0,
            "fan_extract_control": 5200.0,
        }
        assert decoder.stats.checksum_rejected == 0
        assert decoder.stats.value_rejected == 0
