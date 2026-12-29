"""HA display sequence after manual Off → Comfort on a P2 with BDE Comfort.

Only the relative order and intervals come from HA history. The frames, refresh
cadence and reason for missing data are synthetic, not new decoder evidence.
"""

import struct

from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import binary_sensor, coordinator, sensor
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import REF, create_entry
from tests.test_bde_transaction import COMFORT, frame

OFF = frame("118000", 0x020A, b"\x00\x00")
COMFORT_MODE = frame("118000", 0x020A, b"\x03\x00")
REQUEST_ZERO = frame("118000", 0x00E1, b"\x00\x00")
REQUEST_THREE = frame("118000", 0x00E1, b"\x03\x00")
IDLE = frame("224000", 0x051C, bytes(4)) + frame("118000", 0x01F8, bytes(4))
VALVES_OFF = frame("224000", 0x006C, bytes.fromhex("25000000"))
UNMAPPED_VALVES = frame("224000", 0x006C, bytes(4))
STAGE_THREE = frame("224000", 0x0208, bytes.fromhex("1a100080"))


async def test_off_to_comfort_waits_for_each_independent_report(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True})
    registry = er.async_get(hass)
    entities = {}
    for domain, keys in (
        (
            "sensor",
            (
                "operating_mode",
                "fan_level",
                "controller_fan_level",
                "fan_level_comparison",
                "fan_supply_rpm",
                "fan_extract_rpm",
            ),
        ),
        (
            "binary_sensor",
            (
                "connection",
                "bde_green_led",
                "heat_cool_valve",
                "defrost_valve",
                "compressor_running",
                "intensive_ventilation",
            ),
        ),
    ):
        for key in keys:
            entities[key] = registry.async_get_or_create(
                domain, DOMAIN, f"panel_{key}", config_entry=entry, disabled_by=None
            ).entity_id

    def state(key):
        return hass.states.get(entities[key])

    def check(mode, requested, valves="unavailable", *, confirmed=False):
        assert state("connection").state == "on"
        assert state("compressor_running").state == "off"
        assert state("intensive_ventilation").state == "off"
        assert state("operating_mode").state == mode
        assert state("fan_level").state == requested
        assert state("heat_cool_valve").state == state("defrost_valve").state == valves
        level = state("controller_fan_level")
        comparison = state("fan_level_comparison")
        led = state("bde_green_led")
        if confirmed:
            assert level.state == "3"
            assert level.attributes["state_basis"] == "reported_status_word"
            assert comparison.state == "matching"
            assert led.state == "off"
            assert led.attributes["state_basis"] == "display_reference"
        else:
            assert level.state == comparison.state == led.state == "unavailable"
            assert "state_basis" not in level.attributes
            assert "controller_level" not in comparison.attributes

    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        # State attributes must use the same virtual clock as the coordinator.
        monkeypatch.setattr(sensor, "time", coordinator.time)
        monkeypatch.setattr(binary_sensor, "time", coordinator.time)
        assert not session.permissions
        await receive(100, COMFORT_MODE + VALVES_OFF + STAGE_THREE)
        check("comfort", "3", "off", confirmed=True)

        # Withhold 0208 and let the previous sample age out at Off +25.362 s.
        off = 100 + 4.638
        back = off + 54.167
        await receive(off, OFF)
        assert state("operating_mode").state == "off"
        assert state("bde_green_led").state == "unavailable"
        await receive(off + 0.234, UNMAPPED_VALVES)
        assert state("heat_cool_valve").state == "unavailable"
        assert state("defrost_valve").state == "unavailable"
        await receive(off + 0.505, REQUEST_ZERO)
        assert state("fan_level").state == "0"
        assert state("fan_level_comparison").state == "unavailable"
        for elapsed in (5, 10, 15, 20, 25.362, 30, 35, 40, 45, 50):
            await receive(off + elapsed, OFF + IDLE + REQUEST_ZERO + UNMAPPED_VALVES)
            if elapsed >= 25.362:
                check("off", "0")

        await receive(back, COMFORT_MODE)
        check("comfort", "0")
        await receive(back + 0.803, REQUEST_THREE)
        check("comfort", "3")
        resumed = COMFORT_MODE + IDLE + REQUEST_THREE
        for elapsed in (5, 10):
            await receive(back + elapsed, resumed)
            check("comfort", "3")

        # Group HA updates from one source (valves 1 ms apart, level/LED 6 ms).
        await receive(back + 14.930, resumed + VALVES_OFF)
        check("comfort", "3", "off")
        for elapsed in range(20, 59, 5):
            await receive(back + elapsed, resumed + VALVES_OFF)
            check("comfort", "3", "off")
        # Both fans already spin near 1,780 rpm before the level is confirmed.
        fans = frame("224000", 0x00C9, struct.pack("<ff", 1780, 1780))
        await receive(back + 59.522, resumed + VALVES_OFF + fans)
        assert float(state("fan_supply_rpm").state) > 1700
        assert float(state("fan_extract_rpm").state) > 1700
        check("comfort", "3", "off")
        info = await async_get_config_entry_diagnostics(hass, entry)
        assert info["connected"] and info["reconnects"] == 0
        assert {"operating_mode", "fan_level", "raw_006c"} <= set(info["fresh_keys"])
        assert "controller_fan_level" not in info["fresh_keys"]

        # Elapsed time alone is insufficient, even at the observed recovery.
        await receive(back + 64.020, IDLE)
        check("comfort", "3", "off")
        await receive(back + 64.020, STAGE_THREE)
        check("comfort", "3", "off", confirmed=True)
        info = await async_get_config_entry_diagnostics(hass, entry)
        assert "controller_fan_level" in info["fresh_keys"]
        assert info["bde_controller_fan_level_readback"] is None
        assert info["bde_requested_fan_level_readback"] is None
        assert info["application_bytes_sent"] == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
