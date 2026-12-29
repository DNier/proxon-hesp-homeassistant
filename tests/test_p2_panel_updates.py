"""Publish dependent panel states without reporting unrelated TCP traffic."""

from collections import Counter
from types import SimpleNamespace

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import binary_sensor, coordinator, sensor
from custom_components.proxon_hesp.const import DOMAIN, STALE_SECONDS
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import COMFORT, ECO3, FILLER, reply
from tests.test_clock_sync import OLD, response

CALENDAR = {"device_date", "device_datetime"}
PANEL = {
    "bde_operating_display",
    "bde_green_led",
    "bde_boost_timer",
    "bde_boost_remaining",
    "controller_fan_level",
    "bde_eco_selection",
    "fan_level_comparison",
}


@pytest.fixture
async def observed(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    registry = er.async_get(hass)
    ids = {
        key: registry.async_get_or_create(
            "binary_sensor" if key == "bde_green_led" else "sensor",
            DOMAIN,
            f"panel_{key}",
            disabled_by=None,
        ).entity_id
        for key in CALENDAR | PANEL
    }
    reports = Counter()

    def track(entity_type):
        write = entity_type.async_write_ha_state

        def counted(entity):
            if (key := entity.entity_description.key) in ids:
                reports[key] += 1
            write(entity)

        monkeypatch.setattr(entity_type, "async_write_ha_state", counted)

    track(sensor.ProxonSensor)
    track(binary_sensor.ProxonBdeGreenLed)
    clock = SimpleNamespace(monotonic=lambda: coordinator.time.monotonic())
    monkeypatch.setattr(sensor, "time", clock)
    monkeypatch.setattr(binary_sensor, "time", clock)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        reports.clear()
        yield session.runtime, receive, reports, lambda key: hass.states.get(ids[key])
        writer.write.assert_not_called()
        assert session.runtime.application_bytes_sent == 0


async def test_unrelated_reads_still_recorded_once_and_global_refresh(observed):
    rt, feed, reports, state = observed
    rt.capture.start()
    for i in range(10):
        await feed(101 + i * 0.05, FILLER)
    assert not reports
    assert [b["hex"] for b in rt.capture.chunks] == [FILLER.hex()] * 10
    rt._notify()
    assert reports == dict.fromkeys(CALENDAR | PANEL, 1)
    await feed(102, None)
    assert all(state(key).state == "unavailable" for key in CALENDAR | PANEL)


@pytest.mark.parametrize("bad", [bytes(4), bytes.fromhex("ffffffff")])
async def test_bad_calendar_with_and_without_periodic_readings(observed, bad):
    rt, feed, reports, state = observed
    invalid = response(bad)
    await feed(101, OLD)
    assert all(state(key).state != "unavailable" for key in CALENDAR)
    await feed(102, FILLER)
    assert reports == dict.fromkeys(CALENDAR, 1)
    await feed(103, invalid)
    assert all(state(key).state == "unavailable" for key in CALENDAR)
    assert reports == dict.fromkeys(CALENDAR, 2)
    await feed(104, invalid + OLD + FILLER)
    assert all(state(key).state != "unavailable" for key in CALENDAR)
    await feed(105, OLD + invalid + FILLER)
    assert all(state(key).state == "unavailable" for key in CALENDAR)
    assert reports == dict.fromkeys(CALENDAR, 4)
    await feed(106, OLD)
    await feed(106 + STALE_SECONDS, FILLER)
    assert all(state(key).state == "unavailable" for key in CALENDAR)


async def test_panel_replies_rejection_and_expiry_before_timer(observed):
    rt, feed, reports, state = observed
    await feed(101, b"".join(cycle(ECO3)))
    await feed(102, reply(0x196, 3))
    assert state("bde_eco_selection").state == "3"
    reports.clear()
    await feed(102.1, FILLER)
    assert not reports
    await feed(103, reply(0x196, 255) + FILLER)
    assert state("bde_eco_selection").state == "unknown"
    await feed(104, reply(0x196, 3))
    assert state("bde_eco_selection").state == "3"
    await feed(108, FILLER)
    assert state("bde_eco_selection").state == "unavailable"
    await feed(109, b"".join(cycle(COMFORT)) + reply(0x195, 30))
    assert state("bde_boost_timer").attributes["preset_readback_minutes"] == 30
    await feed(110, reply(0x195, 0))
    assert "preset_readback_minutes" not in state("bde_boost_timer").attributes
    assert not (CALENDAR & reports.keys())
