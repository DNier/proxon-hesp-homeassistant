"""Replay interrupted and confirmed BDE transitions on the offline HA receiver."""

import pytest

from tests.test_bde_boost_transitions import check, flag
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, reply


@pytest.mark.parametrize(
    ("direct", "next_flag"),
    [
        (reply(0x19A, False), True),
        (reply(0x19A, False) + reply(0x19A, True), False),
        (reply(0x19A, 2), True),
    ],
    ids=("cyclic-reversal", "direct-reversal", "unknown"),
)
async def test_hidden_stop_cannot_join_two_runs(hass, monkeypatch, direct, next_flag):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, reply(0x195, 30))
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        await receive(110, flag(True))
        check(hass, "on", "active_estimated", "30")
        await receive(111, direct)
        check(hass, "on", "active_unknown", "unknown")
        await receive(115, flag(next_flag))
        await receive(120, flag(False))
        check(hass, "off", "off", "0")
        assert rt.diagnostics()["bde_boost_last_run"] is None
        writer.write.assert_not_called()


async def test_hidden_start_invalidates_previous_report_and_preset(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(105, flag(True))
        await receive(110, flag(False))
        assert rt.diagnostics()["bde_boost_last_run"]["on_reports"] == 1
        await receive(111, reply(0x195, 30))
        await receive(112, reply(0x19A, True))
        assert rt.diagnostics()["bde_boost_last_run"] is None
        await receive(113, reply(0x19A, False))
        await receive(115, flag(False))
        check(hass, "off", "off", "0")
        assert rt.diagnostics()["bde_boost_last_run"] is None
        await receive(120, flag(True))
        await receive(125, flag(False))
        report = rt.diagnostics()["bde_boost_last_run"]
        assert report["on_reports"] == 1
        assert report["preset_before_start_minutes"] is None
        writer.write.assert_not_called()


async def test_direct_replies_can_lead_a_regular_start_and_stop(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, reply(0x195, 30))
        await receive(104, reply(0x19A, True))
        check(hass, "off", "off", "0")
        await receive(105, flag(True))
        rt.confirm_boost_start(103, 105, 30)
        await receive(110, flag(True))
        check(hass, "on", "active_estimated", "30")
        await receive(111, reply(0x19A, False))
        await receive(112, reply(0x19A, False))
        check(hass, "on", "active_unknown", "unknown")
        await receive(115, flag(False))
        report = rt.diagnostics()["bde_boost_last_run"]
        assert report["on_reports"] == 2
        assert report["confirmed_start_minutes"] == 30
        assert report["preset_before_start_minutes"] == 30
        writer.write.assert_not_called()
