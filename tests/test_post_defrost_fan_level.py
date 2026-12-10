"""Verify the bounded P2 fan-stage inference after defrost."""

import asyncio
import struct
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.const import (
    CONF_P2_REFERENCE_DISPLAY,
    DOMAIN,
    PROFILE,
)
from custom_components.proxon_hesp.coordinator import ProxonRuntime
from custom_components.proxon_hesp.hesp.checksum import checksum

CURVE = (25, 40, 52, 100)


def frame(dp, payload, header="224000"):
    body = (
        bytes.fromhex(header)
        + dp.to_bytes(2, "little")
        + b"\x00\x00"
        + bytes((2 * len(payload),))
        + payload
    )
    return body + checksum(body).to_bytes(2, "little")


def mode(value=3):
    return frame(0x020A, value.to_bytes(2, "little"), "118000")


def status(payload):
    return frame(0x0208, bytes.fromhex(payload))


def curves(supply=CURVE, extract=CURVE):
    return frame(0x00D2, struct.pack("<4f", *supply)) + frame(
        0x00D3, struct.pack("<4f", *extract)
    )


def controls(supply, extract):
    return frame(0x00D7, struct.pack("<2f", supply, extract))


def cache(runtime, data, at):
    with patch(
        "custom_components.proxon_hesp.coordinator.time.monotonic", return_value=at
    ):
        for reading in runtime.decoder.feed(data):
            runtime.values[reading.key] = reading, at


async def test_ha_recovery_stage_reports_provenance_without_sending_bytes(hass, frames):
    reader = asyncio.StreamReader()
    reader.feed_data(frames["0xe1"])

    @asynccontextmanager
    async def receiver(*args):
        yield reader

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="PROXON",
        unique_id="status-field",
        data={"host": "gateway.test", "port": 4196, "profile": PROFILE},
        options={CONF_P2_REFERENCE_DISPLAY: True},
    )
    entry.add_to_hass(hass)
    fan = er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        "status-field_controller_fan_level",
        config_entry=entry,
        disabled_by=None,
    )
    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        assert await hass.config_entries.async_setup(entry.entry_id)
        reader.feed_data(mode() + curves() + status("1a130080"))
        await hass.async_block_till_done()
        assert hass.states.get(fan.entity_id).state == "3"
        assert (
            hass.states.get(fan.entity_id).attributes["state_basis"]
            == "reported_status_word"
        )

        reader.feed_data(
            mode()
            + curves()
            + compressor()
            + valve(DEFROST_ON)
            + valve(DEFROST_OFF)
            + status(RECOVERY_STATUS)
            + controls(5200, 5200)
        )
        await hass.async_block_till_done()
        assert hass.states.get(fan.entity_id).state == "3"
        assert (
            hass.states.get(fan.entity_id).attributes["state_basis"]
            == "derived_status_word"
        )
        reader.feed_data(controls(float("nan"), 5200) + controls(5200, float("nan")))
        await hass.async_block_till_done()
        assert hass.states.get(fan.entity_id).state == "unavailable"

        reader.feed_data(controls(5200, 5200))
        await hass.async_block_till_done()
        assert hass.states.get(fan.entity_id).state == "3"

        reader.feed_data(curves(extract=(25, 40, float("nan"), 100)))
        await hass.async_block_till_done()
        assert hass.states.get(fan.entity_id).state == "unavailable"

        reader.feed_data(curves(extract=(25, 40, 52, 52)))
        await hass.async_block_till_done()
        assert hass.states.get(fan.entity_id).state == "unavailable"

        reader.feed_data(curves())
        await hass.async_block_till_done()
        assert hass.states.get(fan.entity_id).state == "3"

        strings = await async_get_translations(hass, "de", "entity", [DOMAIN])
        assert (
            strings[
                "component.proxon_hesp.entity.sensor.controller_fan_level"
                ".state_attributes.state_basis.state.derived_status_word"
            ]
            == "aus Statuswort"
        )
        assert entry.runtime_data.diagnostics()["application_bytes_sent"] == 0
        assert await hass.config_entries.async_unload(entry.entry_id)


def valve(payload):
    return frame(0x006C, bytes.fromhex(payload))


def compressor(rpm=4532):
    return frame(0x051C, struct.pack("<f", rpm))


def boost(active):
    return frame(0x01F8, (0x40 if active else 0).to_bytes(4, "little"), "118000")


RECOVERY_STATUS = "1a930090"
DEFROST_ON = "a7000000"
DEFROST_OFF = "27000000"
DERIVED_STAGE_3 = (3, "derived_status_word")
CONTINUITY_STAGE_3 = (3, "inferred_continuity")
DERIVED_STAGE_4 = (4, "derived_status_word")


def defrost_stage_3(rpm=4532):
    return (
        mode()
        + curves()
        + compressor(rpm)
        + valve(DEFROST_ON)
        + status(RECOVERY_STATUS)
        + controls(5200, 5200)
    )


async def test_comfort_recovery_keeps_live_stage_separate_from_pre_defrost(hass):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, mode() + curves() + compressor(), 10)

    recovery = valve(DEFROST_OFF) + status(RECOVERY_STATUS)
    cache(runtime, recovery + controls(2000, 6000), 11)
    assert runtime.controller_fan_level(11) == (None, None)
    cache(runtime, controls(5200, 5200), 12)
    assert runtime.controller_fan_level(12) == (None, None)  # No observed recovery.

    cache(runtime, valve(DEFROST_ON), 13)
    assert runtime.controller_fan_level(13) == (3, "reported_status_word")
    cache(runtime, recovery, 14)
    assert runtime.controller_fan_level(14) == (None, None)  # Pre-edge feedback.
    cache(runtime, controls(2000, 6000), 15)
    assert runtime.controller_fan_level(15) == (None, None)
    cache(runtime, controls(5200, 5200), 16)
    assert runtime.controller_fan_level(16) == DERIVED_STAGE_3

    cache(runtime, recovery + controls(5200, 5200) + compressor(), 17)
    assert runtime.controller_fan_level(17) == DERIVED_STAGE_3
    assert runtime.controller_fan_level(17.01) == (None, None)  # Mode is stale.
    with patch(
        "custom_components.proxon_hesp.coordinator.time.monotonic", return_value=17.01
    ):
        assert runtime.get("fan_supply_control").value == 5200
        assert runtime.get("compressor_rpm").value == 4532

    cache(runtime, mode(), 18)
    assert runtime.controller_fan_level(18) == DERIVED_STAGE_3
    cache(runtime, controls(5200, 6000), 19)
    assert runtime.controller_fan_level(19) == (None, None)
    cache(runtime, controls(5200, 5200) + compressor(0), 20)
    assert runtime.controller_fan_level(20) == (None, None)
    cache(runtime, compressor(), 21)
    assert runtime.controller_fan_level(21) == DERIVED_STAGE_3
    runtime.configure_p2_reference_display(False)
    assert runtime.controller_fan_level(21) == (None, None)


@pytest.mark.parametrize(
    "interrupt",
    (mode(1), valve("67000000"), valve(DEFROST_ON), b""),
    ids=("mode change", "other valve context", "defrost again", "stale valve"),
)
async def test_comfort_recovery_requires_contiguous_fresh_valve_context(
    hass, interrupt
):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, mode() + valve(DEFROST_ON) + curves(), 10)
    recovery = (
        valve(DEFROST_OFF)
        + status(RECOVERY_STATUS)
        + compressor()
        + controls(5200, 5200)
    )
    cache(runtime, recovery, 11)
    assert runtime.controller_fan_level(11) == DERIVED_STAGE_3
    if interrupt == valve(DEFROST_ON):
        cache(runtime, interrupt, 12)
        assert runtime.controller_fan_level(12) == (3, "reported_status_word")
        return
    cache(runtime, interrupt, 12)
    later = 13 if interrupt else 19
    cache(runtime, mode() + recovery, later)
    assert runtime.controller_fan_level(later) == (None, None)


async def test_comfort_recovery_ignores_valve_from_previous_operating_mode(hass):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, mode(1) + curves() + valve(DEFROST_ON), 10)
    cache(
        runtime,
        mode()
        + valve(DEFROST_OFF)
        + status(RECOVERY_STATUS)
        + controls(5200, 5200)
        + compressor(),
        11,
    )
    assert runtime.controller_fan_level(11) == (None, None)


async def test_comfort_recovery_expires_without_another_frame(hass):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, mode() + curves() + valve(DEFROST_ON), 10)
    cache(
        runtime,
        valve(DEFROST_OFF)
        + status(RECOVERY_STATUS)
        + controls(5200, 5200)
        + compressor(),
        11,
    )
    assert runtime.bde_display.post_defrost_fan_expires_at == 17
    runtime._next_general_expiry = 20
    notified = []
    runtime.listen(lambda: notified.append(True))
    with (
        patch(
            "custom_components.proxon_hesp.coordinator.time.monotonic",
            return_value=17.01,
        ),
        patch.object(runtime, "_schedule_expiry"),
    ):
        runtime._expire()
    assert notified == [True]
    assert runtime.controller_fan_level(17.01) == (None, None)
    assert runtime.bde_display.post_defrost_fan_expires_at is None


async def test_next_pre_defrost_phase_cannot_reuse_completed_recovery(hass):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, mode() + curves() + compressor() + valve(DEFROST_ON), 10)
    recovery = valve(DEFROST_OFF) + status(RECOVERY_STATUS) + controls(5200, 5200)
    cache(runtime, recovery, 11)
    assert runtime.controller_fan_level(11) == DERIVED_STAGE_3

    cache(runtime, valve(DEFROST_OFF) + status("1a930080") + controls(5200, 5200), 12)
    assert runtime.controller_fan_level(12) == (3, "reported_status_word")
    cache(runtime, valve(DEFROST_OFF) + status(RECOVERY_STATUS), 13)
    assert runtime.controller_fan_level(13) == (None, None)
    cache(runtime, controls(5200, 5200), 14)
    assert runtime.controller_fan_level(14) == (None, None)

    cache(runtime, valve(DEFROST_ON), 15)
    assert runtime.controller_fan_level(15) == (3, "reported_status_word")
    cache(runtime, recovery, 16)
    assert runtime.controller_fan_level(16) == DERIVED_STAGE_3


@pytest.mark.parametrize("controls_first", [False, True])
async def test_defrost_exit_continuity_waits_for_both_followup_frames(
    hass, controls_first
):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, boost(False) + defrost_stage_3(), 10)
    assert runtime.controller_fan_level(10) == (3, "reported_status_word")

    cache(runtime, valve(DEFROST_OFF), 10.2)
    assert runtime.controller_fan_level(10.2) == CONTINUITY_STAGE_3

    followup = (status(RECOVERY_STATUS), controls(5200, 5200))
    if controls_first:
        followup = followup[::-1]
    cache(runtime, followup[0], 10.4)
    assert runtime.controller_fan_level(10.4) == CONTINUITY_STAGE_3

    cache(runtime, followup[1], 10.6)
    assert runtime.controller_fan_level(10.6) == DERIVED_STAGE_3


@pytest.mark.parametrize(
    ("boost_frame", "rpm"),
    [(b"", 4532), (boost(True), 4532), (boost(False), 0)],
    ids=["boost missing", "boost active", "compressor stopped"],
)
async def test_defrost_exit_continuity_requires_boost_off_and_running_compressor(
    hass, boost_frame, rpm
):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, boost_frame + defrost_stage_3(rpm), 10)
    cache(runtime, valve(DEFROST_OFF), 10.2)

    assert runtime.controller_fan_level(10.2) == (None, None)


@pytest.mark.parametrize(
    "pair",
    [(5200, 6000), (0, 0), (float("nan"), 5200)],
    ids=["split", "stopped", "invalid"],
)
async def test_defrost_exit_continuity_cannot_survive_conflicting_control_frame(
    hass, pair
):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, boost(False) + defrost_stage_3(), 10)
    cache(runtime, valve(DEFROST_OFF), 10.2)
    assert runtime.controller_fan_level(10.2) == CONTINUITY_STAGE_3

    cache(runtime, controls(*pair), 10.4)
    assert runtime.controller_fan_level(10.4) == (None, None)

    cache(runtime, controls(5200, 5200), 10.5)
    assert runtime.controller_fan_level(10.5) == (None, None)
    cache(runtime, status(RECOVERY_STATUS), 10.6)
    assert runtime.controller_fan_level(10.6) == DERIVED_STAGE_3


async def test_defrost_exit_continuity_expires_and_cannot_survive_disconnect(hass):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(runtime, boost(False) + defrost_stage_3(), 10)
    cache(runtime, valve(DEFROST_OFF), 10.2)
    assert runtime.controller_fan_level(10.2) == CONTINUITY_STAGE_3

    runtime._next_general_expiry = 20
    notified = []
    runtime.listen(lambda: notified.append(True))
    with (
        patch(
            "custom_components.proxon_hesp.coordinator.time.monotonic",
            return_value=11.3,
        ),
        patch.object(runtime, "_schedule_expiry"),
    ):
        runtime._expire()
    assert notified == [True]
    assert runtime.controller_fan_level(11.3) == (None, None)

    cache(runtime, boost(False) + defrost_stage_3(), 12)
    cache(runtime, valve(DEFROST_OFF), 12.2)
    assert runtime.controller_fan_level(12.2) == CONTINUITY_STAGE_3
    runtime.connected = False
    assert runtime.controller_fan_level(12.3) == (None, None)
    runtime.bde_display.reset()
    runtime.values.clear()

    runtime.connected = True
    cache(
        runtime,
        boost(False)
        + mode()
        + curves()
        + compressor()
        + valve(DEFROST_OFF)
        + status(RECOVERY_STATUS)
        + controls(5200, 5200),
        13,
    )
    assert runtime.controller_fan_level(13) == (None, None)


@pytest.mark.parametrize(
    ("boost_frame", "word", "pair", "expected"),
    [
        (boost(True), "22930080", (10000, 10000), DERIVED_STAGE_4),
        (boost(False), "22930080", (10000, 10000), (None, None)),
        (b"", "22930080", (10000, 10000), (None, None)),
        (boost(True), "22930080", (10000, 5200), (None, None)),
        (boost(True), "22930080", (10000, float("nan")), (None, None)),
        (boost(True), "22930090", (10000, 10000), (None, None)),
    ],
    ids=["matching", "inactive", "missing", "split", "invalid", "unknown status"],
)
async def test_comfort_boost_derives_stage_4_from_matching_commands(
    hass, boost_frame, word, pair, expected
):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(
        runtime,
        boost_frame
        + mode()
        + curves()
        + compressor()
        + valve(DEFROST_OFF)
        + status(word)
        + controls(*pair),
        10,
    )
    assert runtime.controller_fan_level(10) == expected


@pytest.mark.parametrize(
    ("boost_frame", "expected"),
    [
        (boost(False), (3, "reported_status_word")),
        (boost(True), (None, None)),
        (b"", (None, None)),
    ],
    ids=["boost off", "boost on", "boost unknown"],
)
async def test_confirmed_comfort_defrost_stage_tolerates_eight_second_poll(
    hass, boost_frame, expected
):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(
        runtime,
        mode() + boost_frame + compressor() + valve(DEFROST_ON) + status("1a130090"),
        10,
    )

    assert runtime.controller_fan_level(16.9) == (3, "reported_status_word")
    assert runtime.controller_fan_level(17.5) == expected
    assert runtime.controller_fan_level(18.01) == (None, None)


@pytest.mark.parametrize(
    ("word", "rpm", "pair", "expected"),
    [
        ("1a110080", 0, (5200, 5200), DERIVED_STAGE_3),
        ("1a120080", 0, (5200, 5200), DERIVED_STAGE_3),
        ("1a120080", 0, (5200, 6000), (None, None)),
        ("1a120080", 4532, (5200, 5200), (None, None)),
    ],
    ids=["stop 11", "stop 12", "mixed commands", "compressor running"],
)
async def test_comfort_standstill_derives_stage_3_from_matching_commands(
    hass, word, rpm, pair, expected
):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=True)
    runtime.connected = True
    cache(
        runtime,
        mode()
        + boost(False)
        + curves()
        + compressor(rpm)
        + valve(DEFROST_OFF)
        + status(word)
        + controls(*pair),
        10,
    )
    assert runtime.controller_fan_level(10) == expected
