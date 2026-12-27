"""Receive-time evidence on the regular HA reader, without a gateway."""

import asyncio

import pytest

from custom_components.proxon_hesp.hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    BDE_TARGET_KEY,
)
from tests.test_bde_boost_response import rotation, speeds
from tests.test_bde_boost_transitions import check, flag
from tests.test_bde_ha_replay import replay
from tests.test_bde_receiver_latency import queued
from tests.test_bde_transaction import BOOST, COMFORT, frame, reply

DIRECT = {
    BDE_BOOST_KEY: reply(0x19A, False),
    BDE_DURATION_KEY: reply(0x195, 30),
    BDE_MODE_KEY: reply(0x191, 3),
    BDE_TARGET_KEY: reply(0x194, 21.0),
    BDE_FAN_POINTS[0x196]: reply(0x196, 3),
    BDE_FAN_POINTS[0x192]: frame("124000", 0x192, b"\x03\0"),
    BDE_FAN_POINTS[0x19D]: frame("124000", 0x19D, b"\x03\0"),
}


@pytest.mark.parametrize("cut", range(1, len(flag(True))))
async def test_partial_flag_cannot_bridge_missing_rotation(hass, monkeypatch, cut):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        rt._notify()
        check(hass, "on", "active_estimated", "30")
        await receive(105.4, flag(True)[:cut])
        await receive(111, flag(True)[cut:])
        check(hass, "on", "active_unknown", "unknown")
        await receive(116, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        await receive(121, flag(False))
        check(hass, "off", "off", "0")
        assert rt.diagnostics()["bde_boost_last_run"] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("delay", [15, 30, 31])
async def test_direct_age_includes_wait_for_ha(hass, monkeypatch, delay):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await queued(receive, monkeypatch, 101, b"".join(DIRECT.values()), delay)
        await receive(101 + delay, flag(False))
        status = rt.diagnostics()
        for key in DIRECT:
            if delay < 30:
                assert status[key]["age_seconds"] == delay
            else:
                assert status[key] is None
        if delay < 30:
            assert rt.bde_display.preset_expires_at == 131
            await receive(131, flag(False))
            assert all(rt.diagnostics()[key] is None for key in DIRECT)
        assert "preset_readback_minutes" not in rt.boost_status()
        writer.write.assert_not_called()


@pytest.mark.parametrize("key", DIRECT)
async def test_split_reply_invalidates_only_its_point(hass, monkeypatch, key):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        raw = DIRECT[key]
        await receive(101, raw)
        assert rt.diagnostics()[key]["age_seconds"] == 0
        await receive(102, raw[:-1])
        rest = b"".join(v for k, v in DIRECT.items() if k != key)
        await receive(107, raw[-1:] + rest)
        status = rt.diagnostics()
        assert status[key] is None
        assert all(status[k]["age_seconds"] == 0 for k in DIRECT if k != key)
        await receive(108, raw)
        assert rt.diagnostics()[key]["age_seconds"] == 0
        writer.write.assert_not_called()


async def test_backlog_keeps_valid_bytes_without_dating_them(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        raw = b"".join(DIRECT.values())
        await receive(101, raw)
        assert all(rt.diagnostics()[key] is not None for key in DIRECT)
        # Two complete callbacks consumed by one read. No unique delivery time.
        stats = rt.decoder.stats
        before = stats.bytes_received, stats.bde_duration_replies
        rt._reader.feed_data(raw)
        rt._reader.feed_data(flag(True))
        await asyncio.sleep(0)
        assert stats.bytes_received == before[0] + len(raw) + len(flag(True))
        assert stats.bde_duration_replies == before[1] + 1
        assert all(rt.diagnostics()[key] is None for key in DIRECT)
        check(hass, "on", "active_unknown", "unknown")
        await receive(106, raw + flag(False))
        check(hass, "off", "off", "0")
        assert all(rt.diagnostics()[key] is not None for key in DIRECT)
        writer.write.assert_not_called()


async def test_split_speed_report_cannot_time_response_or_stop_timer(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, rotation(COMFORT, 1600, 1700))
        await receive(106, rotation(BOOST, 1610, 1720))
        rt.confirm_boost_start(104, 106, 30)
        assert rt.diagnostics()["bde_boost_fan_response"]["on"]
        report = speeds(2200, 2300)
        await receive(106.2, report[:-1])
        await receive(107, report[-1:])
        assert rt.diagnostics()["bde_boost_fan_response"] is None
        assert rt.get("fan_supply_rpm").value == 2200
        assert rt.get("fan_extract_rpm").value == 2300
        await receive(111, flag(True))
        check(hass, "on", "active_estimated", "30")
        writer.write.assert_not_called()
