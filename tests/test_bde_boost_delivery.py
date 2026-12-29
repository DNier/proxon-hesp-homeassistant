"""Receive-time evidence on the regular HA reader, without a gateway."""

import asyncio

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.const import DOMAIN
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


@pytest.mark.parametrize(
    ("first", "backdated"),
    [
        (reply(0x195, 30), flag(True)),
        (reply(0x19A, True), flag(True)),
        (reply(0x191, 3), flag(True)),
        (flag(True), reply(0x195, 30)),
    ],
    ids=("preset", "direct-on", "comfort", "late-preset"),
)
async def test_backdated_receipt_between_timer_inputs_breaks_estimate(
    hass, monkeypatch, first, backdated
):
    """The queue can hide a clock reversal inside two apparently fresh flags."""
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        rt._notify()
        await receive(109.1, first)
        check(hass, "on", "active_estimated", "30")
        # A newer dispatch time cannot fix the older receipt.
        await queued(receive, monkeypatch, 109, backdated, 0.2)
        check(hass, "on", "active_unknown", "unknown")
        await receive(114, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        await receive(119, flag(False))
        assert rt.diagnostics()["bde_boost_last_run"] is None
        check(hass, "off", "off", "0")
        writer.write.assert_not_called()


async def test_delayed_preset_cannot_restore_an_invalidated_readback(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        timer = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_boost_timer"
        )

        def preset():
            return hass.states.get(timer).attributes.get("preset_readback_minutes")

        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        await receive(106, DIRECT[BDE_DURATION_KEY])
        assert preset() == 30
        await receive(109.1, reply(0x195, 120))
        assert preset() is None
        # A newer dispatch time cannot rehabilitate an older delivery, even
        # when the last valid value has already been removed.
        for at in (109, 109.05):
            await queued(receive, monkeypatch, at, DIRECT[BDE_DURATION_KEY], 0.2)
            assert preset() is None
            assert rt.diagnostics()[BDE_DURATION_KEY] is None
            assert rt.bde_display.preset_expires_at is None
            check(hass, "on", "active_unknown", "unknown")
        await receive(110, DIRECT[BDE_DURATION_KEY])
        assert preset() == 30
        check(hass, "on", "active_unknown", "unknown")
        writer.write.assert_not_called()


@pytest.mark.parametrize("delay", [0, 0.1])
async def test_queued_replies_predating_reference_selection_are_excluded(
    hass, monkeypatch, delay
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        rt.configure_p2_reference_display(False)

        # Select the reference after feed_data but before HA consumes the
        # bytes, even if both events have the same monotonic timestamp.
        def reselect():
            with monkeypatch.context() as patch:
                patch.setattr(coordinator.time, "monotonic", lambda: 101 + delay)
                rt.configure_p2_reference_display(True)

        asyncio.get_running_loop().call_soon(reselect)
        replies = b"".join(DIRECT.values())
        before = rt.decoder.stats.bde_duration_replies
        await receive(101, replies + flag(False))
        assert rt.decoder.stats.bde_duration_replies == before + 1
        assert all(rt.diagnostics()[key] is None for key in DIRECT)
        assert "preset_readback_minutes" not in rt.boost_status()
        check(hass, "off", "off", "0")
        await receive(102, replies)
        assert all(rt.diagnostics()[key]["age_seconds"] == 0 for key in DIRECT)
        assert rt.boost_status()["preset_readback_minutes"] == 30
        writer.write.assert_not_called()


async def test_simultaneous_preset_and_flag_can_preserve_a_confirmed_run(
    hass, monkeypatch
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        rt._notify()
        await queued(receive, monkeypatch, 110, reply(0x195, 30) + flag(True), 0.2)
        check(hass, "on", "active_estimated", "30")
        await receive(115, flag(False))
        assert rt.diagnostics()["bde_boost_last_run"]["confirmed_start_minutes"] == 30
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
        with monkeypatch.context() as patch:
            patch.setattr(coordinator.time, "monotonic", lambda: 101.2)
            rt._reader.feed_data(flag(True))
            await asyncio.sleep(0)
        assert stats.bytes_received == before[0] + len(raw) + len(flag(True))
        assert stats.bde_duration_replies == before[1] + 1
        assert all(rt.diagnostics()[key] is None for key in DIRECT)
        check(hass, "on", "active_unknown", "unknown")
        # The last of the two callbacks rules out these earlier replies.
        await queued(receive, monkeypatch, 101.1, raw, 0.2)
        assert all(rt.diagnostics()[key] is None for key in DIRECT)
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
