"""Synthetic P2 reports in wire order, independently of any mode transition."""

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import coordinator, sensor
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import REF, create_entry
from tests.test_bde_transaction import COMFORT, frame

UNKNOWN = frame("224000", 0x0208, bytes.fromhex("ffffffff"))
TWO = frame("224000", 0x0208, bytes.fromhex("12100080"))
THREE = frame("224000", 0x0208, bytes.fromhex("1a100080"))
CONTEXT = frame("224000", 0x0208, bytes.fromhex("1a120080"))
VALVES = frame("224000", 0x006C, bytes.fromhex("a7000000"))
REQUEST = frame("118000", 0x00E1, b"\x03\x00")


@pytest.fixture
async def panel(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True})
    registry = er.async_get(hass)
    ids = {
        key: registry.async_get_or_create(
            "binary_sensor" if key == "connection" else "sensor",
            DOMAIN,
            f"panel_{key}",
            config_entry=entry,
            disabled_by=None,
        ).entity_id
        for key in (
            "connection",
            "operating_mode",
            "fan_level",
            "raw_0208",
            "controller_fan_level",
            "fan_level_comparison",
        )
    }

    async def check(word, level):
        state = {key: hass.states.get(entity_id) for key, entity_id in ids.items()}
        assert state["connection"].state == "on"
        assert state["operating_mode"].state == "comfort"
        assert state["fan_level"].state == "3"
        assert state["raw_0208"].state == word
        reported = state["controller_fan_level"]
        comparison = state["fan_level_comparison"]
        if level is None:
            assert reported.state == comparison.state == "unavailable"
            assert "state_basis" not in reported.attributes
            assert "controller_level" not in comparison.attributes
        else:
            assert reported.state == str(level)
            assert reported.attributes["state_basis"] == "reported_status_word"
            assert comparison.state == ("matching" if level == 3 else "different")
            assert comparison.attributes["controller_level"] == level
        info = await async_get_config_entry_diagnostics(hass, entry)
        assert info["connected"] and info["reconnects"] == 0
        fresh = set(info["fresh_keys"])
        assert {"operating_mode", "fan_level", "raw_0208"} <= fresh
        assert ("controller_fan_level" in fresh) == (level is not None)
        assert info["application_bytes_sent"] == 0

    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, COMFORT) as (_, writer, receive):
        monkeypatch.setattr(sensor, "time", coordinator.time)
        await receive(100, THREE)
        await check("1a100080", 3)
        yield receive, check
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()


async def test_unmapped_word_withdraws_level_before_expiry(panel):
    receive, check = panel
    await receive(101, UNKNOWN)
    await check("ffffffff", None)
    await receive(102, REQUEST)
    await check("ffffffff", None)
    await receive(103, TWO)
    await check("12100080", 2)


async def test_last_status_in_one_receipt_decides_the_level(panel):
    receive, check = panel
    await receive(101, UNKNOWN + TWO)
    await check("12100080", 2)
    await receive(102, TWO + UNKNOWN)
    await check("ffffffff", None)
    await receive(103, UNKNOWN + THREE)
    await check("1a100080", 3)


async def test_context_can_qualify_only_the_latest_status(panel):
    receive, check = panel
    # This Comfort word needs the matching valve word and zero compressor RPM.
    await receive(101, CONTEXT)
    await check("1a120080", None)
    await receive(102, VALVES)
    await check("1a120080", 3)
    await receive(103, UNKNOWN + VALVES)
    await check("ffffffff", None)
    await receive(104, CONTEXT)
    await check("1a120080", 3)


async def test_context_level_is_fresh_without_any_generic_stage(panel, hass):
    receive, check = panel
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    rt = entry.runtime_data
    # Expire the original generic level, then recover with context alone.
    await receive(131, UNKNOWN)
    rt.timer.cancel()
    rt._expire()
    assert "controller_fan_level" not in rt.values
    await receive(
        132,
        frame("118000", 0x020A, b"\x03\0")
        + frame("224000", 0x051C, bytes(4))
        + frame("118000", 0x01F8, bytes(4))
        + REQUEST
        + VALVES
        + CONTEXT,
    )
    await check("1a120080", 3)
