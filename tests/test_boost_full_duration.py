"""Preset ordering and a complete simulated P2 countdown with non-aligned flags."""

from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.boost_timing import BoostTiming
from custom_components.proxon_hesp.hesp.decoder import BDE_BOOST_KEY, BDE_DURATION_KEY
from tests.test_bde_boost_timing import observe
from tests.test_bde_boost_transitions import check, demand, flag
from tests.test_bde_damaged_feedback import damaged
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, reply


@pytest.mark.parametrize(
    ("before", "between", "expected"),
    [(None, 30, None), (30, 60, 30), (30, 30, 30), (30, None, 30)],
    ids=(
        "only-after-direct-on",
        "unknown-after-direct-on",
        "same-after-direct-on",
        "damaged-after-direct-on",
    ),
)
async def test_direct_on_closes_the_pre_start_preset_window(
    hass, monkeypatch, before, between, expected
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        if before is not None:
            await receive(101, reply(0x195, before))
        await receive(102, reply(0x19A, True))
        await receive(
            103, damaged(reply(0x195, 30)) if between is None else reply(0x195, between)
        )
        # The direct reply does not turn the regular HA sensor on.
        check(hass, "off", "off", "0")
        await receive(105, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        await receive(110, flag(False))
        summary = session.runtime.diagnostics()["bde_boost_last_run"]
        assert summary["preset_before_start_minutes"] == expected
        assert summary["confirmed_start_minutes"] is None
        assert summary["preset_replies_during_run"] == 0
        # A fresh reply in the following OFF phase belongs to the new run.
        await receive(111, reply(0x195, 30))
        await receive(115, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        await receive(120, flag(False))
        summary = session.runtime.diagnostics()["bde_boost_last_run"]
        assert summary["preset_before_start_minutes"] == 30
        assert summary["confirmed_start_minutes"] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("during", "between", "bundled"),
    [(31, 30, False), (30, 31, True)],
)
async def test_direct_off_closes_the_active_preset_window(
    hass, monkeypatch, during, between, bundled
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, reply(0x195, 30))
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        await receive(106, reply(0x195, during))
        stop, preset = reply(0x19A, False), reply(0x195, between)
        if bundled:
            await receive(107, stop + preset)
        else:
            await receive(107, stop)
            await receive(108, preset)
        check(hass, "on", "active_unknown", "unknown")
        await receive(110, flag(False))
        check(hass, "off", "off", "0")
        summary = rt.diagnostics()["bde_boost_last_run"]
        assert summary["confirmed_start_minutes"] == 30
        assert summary["preset_replies_during_run"] == 1
        assert summary["unmapped_presets_during_run"] == int(during != 30)
        # A reply between the two stop signals cannot seed a manual restart.
        await receive(115, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        await receive(120, flag(False))
        summary = rt.diagnostics()["bde_boost_last_run"]
        assert summary["preset_before_start_minutes"] is None
        assert summary["confirmed_start_minutes"] is None
        writer.write.assert_not_called()


def test_start_preset_cannot_be_replaced_between_direct_and_cyclic_on():
    # Arithmetic and event order only. This does not enable a 120-minute code.
    timer = BoostTiming()
    observe(timer, 0, False)
    observe(timer, 1, 120, BDE_DURATION_KEY)
    observe(timer, 2, True, BDE_BOOST_KEY)
    observe(timer, 3, 30, BDE_DURATION_KEY)
    observe(timer, 5)
    observe(timer, 10, False)
    assert timer.last_run(10)["preset_before_start_minutes"] == 120
    observe(timer, 15)
    observe(timer, 20, False)
    assert timer.last_run(20)["preset_before_start_minutes"] is None


def test_new_duration_after_direct_on_does_not_refresh_an_old_preset():
    timer = BoostTiming()
    observe(timer, 0, False)
    observe(timer, 1, 30, BDE_DURATION_KEY)
    for at in range(5, 31, 5):
        observe(timer, at, False)
    observe(timer, 30.5, True, BDE_BOOST_KEY)
    # This reply shares a receive block with the leading direct ON.
    observe(timer, 30.5, 30, BDE_DURATION_KEY)
    observe(timer, 35)
    observe(timer, 40, False)
    assert timer.last_run(40)["preset_before_start_minutes"] is None


async def test_estimate_at_every_minute_without_a_coincident_flag(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, reply(0x195, 30))
        start = 104.9
        await receive(start, flag(True))
        rt.confirm_boost_start(104, start, 30)
        rt._notify()
        check(hass, "on", "active_estimated", "30")
        # A regular rotation is about 4.9 s. No regular flag coincides with
        # any full minute here. The HA timer must publish all 30 changes.
        period = 1795.648 / 366
        index = 1
        for minute in range(1, 31):
            edge = start + minute * 60
            while index <= 366 and index * period < minute * 60:
                await receive(start + index * period, flag(True))
                if index == 87:
                    await receive(start + index * period + 1, reply(0x195, 30))
                index += 1
            check(hass, "on", "active_estimated", str(31 - minute))
            assert rt.boost_timing.expires_at == edge
            with monkeypatch.context() as patch:
                patch.setattr(
                    coordinator,
                    "time",
                    SimpleNamespace(monotonic=lambda at=edge: at + 0.001),
                )
                rt.timer.cancel()
                rt._expire()
            if minute < 30:
                check(hass, "on", "active_estimated", str(30 - minute))
            else:
                check(hass, "on", "active_unknown", "unknown")
        # Offsets match the observed end only. The intervening flags are
        # synthetic and neither the estimate nor the fan request ends a run.
        await receive(start + 1800.970, flag(False))
        await receive(start + 1801.079, demand(3))
        check(hass, "off", "off", "0")
        assert rt.diagnostics()["bde_boost_duration_comparison"] == {
            "basis": "confirmed_start",
            "minutes": 30,
            "result": "compatible",
            "during": "matching",
        }
        summary = rt.diagnostics()["bde_boost_last_run"]
        assert summary["confirmed_start_minutes"] == 30
        assert summary["on_reports"] == 367
        assert summary["first_on_to_last_on_s"] == 1795.648
        assert summary["preset_replies_during_run"] == 1
        assert summary["first_on_to_first_off_s"] == 1800.970
        await receive(start + 1805, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        assert rt.diagnostics()["bde_boost_last_run"] is None
        writer.write.assert_not_called()
