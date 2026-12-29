"""Two independent HA histories with rounded relative times and synthetic inputs.

The checkpoints model availability after manual mode changes. The selected
006C/0208 words illustrate possible contexts, not recorded causes of the gaps.
The subsequent Off transition has its own replay in test_p2_mode_return.py.
"""

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import binary_sensor, coordinator, sensor
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests import test_bde_ha_replay as replay
from tests import test_bde_led_observed_gaps as frames
from tests.test_bde_control_entities import REF, create_entry
from tests.test_bde_transaction import COMFORT, frame
from tests.test_p2_mode_options import OPTIONS
from tests.test_p2_mode_return import REQUEST_THREE, UNMAPPED_VALVES

MISSING = "unavailable"
VALVE_GAP = (MISSING, MISSING)
VALVES_OFF = ("off", "off")
LOW = ("00000000", "0000")
FIRST_HIGH = ("01000000", "0000")
BOTH_HIGH = ("01000000", "0100")


@pytest.fixture
async def phase(hass, monkeypatch, tmp_path):
    """Start a new passive receiver for each window and inspect published states."""
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True})
    registry = er.async_get(hass)
    sensors = (
        "operating_mode",
        "fan_level",
        "controller_fan_level",
        "raw_118000_03b6",
        "raw_118007_0191",
        "raw_118000_01f8",
    )
    binary_sensors = (
        "connection",
        "compressor_running",
        "bde_green_led",
        "heat_cool_valve",
        "defrost_valve",
    )
    entities = {}
    for domain, keys in (("sensor", sensors), ("binary_sensor", binary_sensors)):
        for key in keys:
            entities[key] = registry.async_get_or_create(
                domain, DOMAIN, f"panel_{key}", config_entry=entry, disabled_by=None
            ).entity_id

    def state(key):
        return hass.states.get(entities[key]).state

    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        monkeypatch.setattr(sensor, "time", coordinator.time)
        monkeypatch.setattr(binary_sensor, "time", coordinator.time)
        assert not session.permissions

        async def check(at, packet, mode, compressor, led, valves, words):
            # Each checkpoint refreshes the other regular reports as well.
            await receive(
                100 + at,
                packet
                + frame("118000", 0x01F8, bytes(4))
                + REQUEST_THREE
                + frame("118000", 0x03B6, bytes.fromhex(words[0]))
                + frame("118007", 0x0191, bytes.fromhex(words[1])),
            )
            assert state("connection") == "on"
            assert state("operating_mode") == mode
            assert state("fan_level") == state("controller_fan_level") == "3"
            assert state("compressor_running") == compressor
            assert state("bde_green_led") == led
            assert (state("heat_cool_valve"), state("defrost_valve")) == valves
            assert (state("raw_118000_03b6"), state("raw_118007_0191")) == words
            assert state("raw_118000_01f8") == "00000000"
            info = await async_get_config_entry_diagnostics(hass, entry)
            assert info["connected"] and info["reconnects"] == 0
            assert {"operating_mode", "raw_006c", "raw_0208"} <= set(info["fresh_keys"])
            assert info["bde_mode_readback"] is None
            assert info["bde_cooling"] is None
            assert info["bde_controls"]["panel_options"] == {
                "mode": mode,
                "choices": dict.fromkeys(OPTIONS[mode]),
            }
            assert info["application_bytes_sent"] == 0

        yield check
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()


async def test_two_winter_round_trips_keep_both_levels_and_compressor(phase):
    # This status confirms level 3 in both modes but the LED only in Comfort.
    comfort = frames.COMFORT + frames.RPM + frames.STATUS_1A130080
    winter = frames.MODE + frames.RPM + frames.STATUS_1A130080
    for start, back, recovery in ((1, 177, 20), (316, 526, 19)):
        for at, packet, mode, led, valves in (
            (start - 1, comfort + frames.VALVES, "comfort", "on", VALVES_OFF),
            (start, winter + UNMAPPED_VALVES, "eco_winter", MISSING, VALVE_GAP),
            (
                start + recovery,
                winter + frames.VALVES,
                "eco_winter",
                MISSING,
                VALVES_OFF,
            ),
            (back - 1, winter + frames.VALVES, "eco_winter", MISSING, VALVES_OFF),
            # After the mode change the new status restores only the LED.
            (back, frames.COMFORT, "comfort", MISSING, VALVES_OFF),
            (back + 0.2, UNMAPPED_VALVES, "comfort", MISSING, VALVE_GAP),
            (back + 0.3, frames.STATUS_1A130080, "comfort", "on", VALVE_GAP),
            (back + 20, comfort + frames.VALVES, "comfort", "on", VALVES_OFF),
        ):
            await phase(at, packet, mode, "on", led, valves, BOTH_HIGH)


async def test_summer_then_stove_keeps_bit_zero_separate_from_rotation(phase):
    idle = frames.COMFORT + frames.STOPPED + frames.STATUS_1A100080
    summer = frames.ECO_SUMMER + frames.STOPPED + frames.STATUS_1A100080
    for at, packet, mode, led, valves in (
        (0, idle + frames.VALVES_25, "comfort", "off", VALVES_OFF),
        (1, summer + frames.VALVES_65, "eco_summer", MISSING, VALVE_GAP),
        (16, summer + frames.VALVES_25, "eco_summer", MISSING, VALVES_OFF),
        (92, summer + frames.VALVES_25, "eco_summer", MISSING, VALVES_OFF),
        (93, frames.COMFORT + frames.VALVES_65, "comfort", MISSING, VALVE_GAP),
        (93.3, frames.STATUS_1A100080, "comfort", "off", VALVE_GAP),
        (108, idle + frames.VALVES_25, "comfort", "off", VALVES_OFF),
    ):
        await phase(at, packet, mode, "off", led, valves, LOW)

    # Only MV-Abtau is available initially. Both bit-0 edges precede rotation.
    start = 152
    stove = frames.STOVE + frames.STATUS_1A930080
    waiting = stove + frames.STOPPED
    for elapsed, packet, valves, words in (
        (0, waiting + frames.VALVES_E7, (MISSING, "on"), LOW),
        (1, b"", (MISSING, "on"), FIRST_HIGH),
        (4, b"", (MISSING, "on"), BOTH_HIGH),
        (15, waiting + frames.VALVES_A7, ("off", "on"), BOTH_HIGH),
        (92, waiting + frames.VALVES, VALVES_OFF, BOTH_HIGH),
        (137, waiting + frames.VALVES, VALVES_OFF, BOTH_HIGH),
    ):
        await phase(start + elapsed, packet, "stove", "off", MISSING, valves, words)
    # With the same words and valves the Stove LED needs positive RPM.
    back = start + 234
    for at, packet in (
        (start + 138, frames.RPM),
        (back - 1, stove + frames.RPM + frames.VALVES),
    ):
        await phase(at, packet, "stove", "on", "on", VALVES_OFF, BOTH_HIGH)

    stop = back + 550
    running = frames.COMFORT + frames.RPM + frames.VALVES + frames.STATUS_1A930080
    for at, packet, led, valves in (
        (back, frames.COMFORT, MISSING, VALVES_OFF),
        (back + 0.2, UNMAPPED_VALVES, MISSING, VALVE_GAP),
        (back + 0.3, frames.STATUS_1A130080, "on", VALVE_GAP),
        (back + 16, running, "on", VALVES_OFF),
        (stop - 1, running, "on", VALVES_OFF),
    ):
        await phase(at, packet, "comfort", "on", led, valves, BOTH_HIGH)
    # Both raw values outlast rotation, then clear independently in reverse order.
    await phase(stop, frames.STOPPED, "comfort", "off", MISSING, VALVES_OFF, BOTH_HIGH)
    for elapsed, packet, words in (
        (0.1, idle + frames.VALVES_25, BOTH_HIGH),
        (60, idle + frames.VALVES_25, BOTH_HIGH),
        (61, b"", FIRST_HIGH),
        (63, b"", LOW),
    ):
        await phase(stop + elapsed, packet, "comfort", "off", "off", VALVES_OFF, words)
