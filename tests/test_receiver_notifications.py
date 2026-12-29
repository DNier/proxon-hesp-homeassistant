"""HA display traffic must follow real samples without slowing down reception."""

from collections import Counter
from unittest.mock import Mock

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.binary_sensor import ProxonBinarySensor
from custom_components.proxon_hesp.const import DOMAIN, STALE_SECONDS
from custom_components.proxon_hesp.sensor import ProxonSensor
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, frame, reply
from tests.test_intensive_ventilation import OFF, ON

LEVEL_3 = frame("118000", 0xE1, b"\x03\0")
LEVEL_4 = frame("118000", 0xE1, b"\x04\0")


async def test_reports_only_direct_samples_and_keeps_each_receive(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    reports = Counter()

    def track(cls):
        write = cls.async_write_ha_state

        def counted(entity):
            reports[entity.entity_description.key] += 1
            write(entity)

        monkeypatch.setattr(cls, "async_write_ha_state", counted)

    track(ProxonSensor)
    track(ProxonBinarySensor)
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        feed,
    ):
        rt = session.runtime
        rt.capture.start()
        registry = er.async_get(hass)
        fan = registry.async_get_entity_id("sensor", DOMAIN, "panel_fan_level")
        boost = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )
        assert hass.states.is_state(fan, "3") and hass.states.is_state(boost, "off")
        reports.clear()
        # Both entities display the preset. The duration reply must not
        # refresh the underlying boost flag or report the room target.
        flag = rt.values["intensive_ventilation"]
        await feed(100.05, reply(0x195, 30))
        assert reports["bde_boost_timer"] == 1
        assert reports["intensive_ventilation"] == 1
        assert hass.states.get(boost).attributes["preset_readback_minutes"] == 30
        assert hass.states.is_state(boost, "off")
        assert rt.values["intensive_ventilation"] == flag
        assert reports["target_temperature"] == 0
        reports.clear()
        block = OFF
        await feed(100.1, block)
        await feed(100.2, block)
        # Identical samples are still reported, unrelated values are not.
        assert reports["intensive_ventilation"] == 2
        assert reports["fan_level"] == reports["target_temperature"] == 0
        assert reports["bde_boost_timer"] == 2
        merged = ON + LEVEL_4 + ON
        await feed(100.3, merged)
        assert reports["intensive_ventilation"] == 3 and reports["fan_level"] == 1
        assert hass.states.is_state(fan, "4") and hass.states.is_state(boost, "on")
        assert [x["hex"] for x in rt.capture.chunks] == [
            reply(0x195, 30).hex(),
            block.hex(),
            block.hex(),
            merged.hex(),
        ]
        # A stale value must disappear even before the next general sweep.
        reading, stamp = rt.values["fan_level"]
        rt.values["fan_level"] = reading, stamp - STALE_SECONDS
        await feed(100.4, block)
        assert hass.states.is_state(fan, "unavailable")
        assert hass.states.is_state(boost, "off")
        await feed(100.5, LEVEL_3)
        assert hass.states.is_state(fan, "3")
        await feed(100.6, None)
        assert hass.states.is_state(boost, "unavailable")
        assert hass.states.is_state(fan, "unavailable")
        assert rt.capture.reason == "disconnected"
        writer.write.assert_not_called()


async def test_related_and_raw_diagnostics_receive_their_own_sources(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    registry = er.async_get(hass)
    sensors = {
        key: registry.async_get_or_create(
            "binary_sensor", DOMAIN, f"panel_{key}", disabled_by=None
        ).entity_id
        for key in ("heat_cool_valve", "defrost_valve", "experimental_0208_bit_28")
    }
    async with replay(hass, monkeypatch, COMFORT) as (_, writer, feed):
        rpm = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_compressor_running"
        )
        assert hass.states.is_state(rpm, "off")
        await feed(100.1, frame("224000", 0x51C, bytes.fromhex("0000e144")))
        assert hass.states.is_state(rpm, "on")
        await feed(100.2, frame("224000", 0x6C, bytes.fromhex("25020000")))
        assert hass.states.is_state(sensors["heat_cool_valve"], "on")
        await feed(100.3, frame("224000", 0x6C, bytes.fromhex("e7000000")))
        assert hass.states.is_state(sensors["heat_cool_valve"], "unavailable")
        assert hass.states.is_state(sensors["defrost_valve"], "on")
        await feed(100.4, frame("224000", 0x208, bytes.fromhex("1a100090")))
        assert hass.states.is_state(sensors["experimental_0208_bit_28"], "on")
        writer.write.assert_not_called()


@pytest.mark.parametrize("diagnostic", [False, True])
async def test_entity_failure_does_not_stop_reception_or_sibling_notifications(
    hass, monkeypatch, tmp_path, caplog, diagnostic
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        rt = session.runtime
        subscribe = rt.listen_diagnostics if diagnostic else rt.listen
        broken = Mock(side_effect=RuntimeError("private-address"))
        healthy = Mock()
        remove = subscribe(broken)
        subscribe(healthy)
        rt.capture.start()
        for i in range(2):
            await feed(100.1 + i * 0.1, LEVEL_4)
            if diagnostic:
                rt._notify_diagnostics()
        assert broken.call_count >= 2 and healthy.call_count == broken.call_count
        assert caplog.text.count("Entity update failed (RuntimeError)") == 1
        assert "private-address" not in caplog.text
        assert len(rt.capture.chunks) == 2 and rt.get("fan_level").value == 4
        assert rt.connected and not rt.task.done()
        broken.side_effect = None
        await feed(100.3, LEVEL_3)
        if diagnostic:
            rt._notify_diagnostics()
        assert not rt._failed_listeners
        assert rt.get("fan_level").value == 3
        remove()
        writer.write.assert_not_called()
