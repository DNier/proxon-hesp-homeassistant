"""Completed flag sequences are evidence of reception only, never authorization."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.boost_timing import BoostTiming
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp import transport
from custom_components.proxon_hesp.hesp.decoder import BDE_DURATION_KEY
from tests.test_bde_boost_timing import observe
from tests.test_bde_boost_transitions import check, demand, flag
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, reply


async def test_live_preset_expires_independently_of_running_countdown(
    hass, monkeypatch
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        timer = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_boost_timer"
        )

        def attrs():
            return hass.states.get(timer).attributes

        assert "preset_readback_minutes" not in attrs()
        await receive(101, reply(0x195, 30))
        assert attrs()["preset_readback_minutes"] == 30
        assert "duration_at_start_minutes" not in attrs()
        check(hass, "off", "off", "0")
        # A rejected direct reply immediately clears the previous observation.
        await receive(102, reply(0x195, 31))
        assert "preset_readback_minutes" not in attrs()
        await receive(103, reply(0x195, 30))
        await receive(105, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        assert attrs()["preset_readback_minutes"] == 30
        assert "duration_at_start_minutes" not in attrs()
        rt.confirm_boost_start(104, 105, 30)
        rt._notify()
        for at in range(110, 136, 5):
            await receive(at, flag(True))
        check(hass, "on", "active_estimated", "30")
        assert "preset_readback_minutes" not in attrs()
        assert attrs()["duration_at_start_minutes"] == 30
        await receive(135.5, reply(0x195, 30))
        assert attrs()["preset_readback_minutes"] == 30
        await receive(140, flag(False))
        for at in range(145, 166, 5):
            await receive(at, flag(False))
        assert "duration_at_start_minutes" not in attrs()
        assert attrs()["preset_readback_minutes"] == 30
        # Timer expiry with no further 0195 or 01F8.
        with monkeypatch.context() as patch:
            patch.setattr(
                coordinator, "time", SimpleNamespace(monotonic=lambda: 165.501)
            )
            rt.timer.cancel()
            rt._expire()
        assert rt.bde_display.preset_expires_at is None
        assert "preset_readback_minutes" not in attrs()
        check(hass, "off", "off", "0")
        writer.write.assert_not_called()


def test_long_run_is_constant_space_and_not_a_countdown():
    timer = BoostTiming()
    observe(timer, 1, False)
    observe(timer, 2, 30, BDE_DURATION_KEY)
    # Synthetic long manual operation. No HA start, no assumed automatic end.
    for i in range(1440):
        now = 6 + 5 * i
        observe(timer, now)
        assert timer.last_run(now) is None
        assert timer.remaining(now) is None
    observe(timer, 7206, False)
    report = timer.last_run(7206)
    assert report == {
        "on_reports": 1440,
        "longest_flag_interval_s": 5,
        "first_on_to_first_off_s": 7200,
        "first_on_to_last_on_s": 7195,
        "preceding_off_to_first_off_s": 7205,
        "preset_before_start_minutes": 30,
        "confirmed_start_minutes": None,
        "preset_replies_during_run": 0,
        "unmapped_presets_during_run": 0,
    }
    report["on_reports"] = -1
    observe(timer, 7211, False)
    assert timer.last_run(7211)["on_reports"] == 1440
    observe(timer, 7216)
    assert timer.last_run(7216) is None
    observe(timer, 7221, False)
    second = timer.last_run(7221)
    assert second["on_reports"] == 1
    assert second["first_on_to_last_on_s"] == 0
    assert second["preset_before_start_minutes"] is None
    timer.reset()
    assert timer.last_run(7221) is None


@pytest.mark.parametrize(
    ("last", "next_flag"),
    [(1, 0), (1, 1), (1, 7.500001), (1, float("nan")), (1, float("inf"))],
)
@pytest.mark.parametrize("final", [False, True])
def test_never_complete_across_missing_duplicate_or_reordered_flags(
    last, next_flag, final
):
    timer = BoostTiming()
    observe(timer, 0, False)
    observe(timer, last)
    observe(timer, next_flag, final)
    observe(timer, 10, False)
    assert timer.last_run(10) is None


@pytest.mark.parametrize(
    ("age", "expected"), [(30.001, None), (30, None), (29.999, 30), (0, None)]
)
def test_age_of_observed_preset_does_not_confirm_a_start(age, expected):
    timer = BoostTiming()
    observe(timer, 0, False)
    for t in range(5, 36, 5):
        if t - 5 < 35 - age <= t:
            observe(timer, 35 - age, 30, BDE_DURATION_KEY)
        observe(timer, t, t == 35)
    assert timer.remaining(35) is None
    observe(timer, 41.5, False)
    report = timer.last_run(41.5)
    assert report["longest_flag_interval_s"] == 6.5
    assert report["preset_before_start_minutes"] == expected
    assert report["confirmed_start_minutes"] is None


async def test_other_traffic_cannot_keep_a_stale_run_report_alive(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(105, flag(True))
        await receive(110, flag(False))
        await receive(116.5, demand(3))
        assert rt.diagnostics()["bde_boost_last_run"]["on_reports"] == 1
        await receive(116.501, demand(3))
        assert rt.connected and rt.diagnostics()["bde_boost_last_run"] is None
        check(hass, "off", "off", "0")
        await receive(117, flag(False))
        assert rt.diagnostics()["bde_boost_last_run"] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("break_at", ["during", "before", "after"])
async def test_invalid_preset_or_changed_request_never_creates_confirmation(
    hass, monkeypatch, break_at
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        await receive(101, reply(0x195, 30))
        if break_at == "before":
            await receive(102, reply(0x195, 31))
        await receive(105, flag(True))
        if break_at == "during":
            await receive(106, reply(0x195, 31) + reply(0x195, 30))
        await receive(110, flag(True))
        await receive(114, demand(3))
        check(hass, "on", "active_unknown", "unknown")
        await receive(115, flag(False))
        if break_at == "after":
            await receive(116, reply(0x195, 31))
        report = await async_get_config_entry_diagnostics(hass, session.entry)
        summary = report["bde_boost_last_run"]
        assert summary["preset_before_start_minutes"] == (
            None if break_at == "before" else 30
        )
        assert summary["confirmed_start_minutes"] is None
        assert summary["first_on_to_first_off_s"] == 10
        assert summary["unmapped_presets_during_run"] == int(break_at == "during")
        assert summary["preset_replies_during_run"] == (
            2 if break_at == "during" else 0
        )
        check(hass, "off", "off", "0")
        rt = session.runtime
        rt.configure_p2_reference_display(False)
        assert rt.diagnostics()["bde_boost_last_run"] is None
        rt.configure_p2_reference_display(True)
        assert rt.diagnostics()["bde_boost_last_run"] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("receipt", (110, None), ids=("queue-delay", "ambiguous"))
async def test_processing_cannot_hide_a_receipt_gap(hass, monkeypatch, receipt):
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
        with monkeypatch.context() as patch:
            patch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: receipt))
            await receive(110.5, flag(True))
        if receipt is None:
            check(hass, "on", "active_unknown", "unknown")
        else:
            check(hass, "on", "active_estimated", "30")
            assert rt.boost_timing.expires_at == 116.5
        # The processing gap is 6.4 s, the delivery gap is 6.9 s.
        await receive(116.9, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        assert "duration_at_start_minutes" not in rt.boost_status()
        await receive(121.9, flag(False))
        assert rt.diagnostics()["bde_boost_last_run"] is None
        writer.write.assert_not_called()


async def test_unknown_preset_republishes_duration_until_flag_deadline(
    hass, monkeypatch
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        timer = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_boost_timer"
        )
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        rt._notify()
        # No cached 0195. Losing the estimate need not move any deadline.
        await receive(106, reply(0x195, 60))
        check(hass, "on", "active_unknown", "unknown")
        attrs = hass.states.get(timer).attributes
        assert attrs["duration_at_start_minutes"] == 30
        assert "preset_readback_minutes" not in attrs
        await receive(110, flag(True))
        assert rt.boost_timing.expires_at == 116.5
        with monkeypatch.context() as patch:
            patch.setattr(
                coordinator, "time", SimpleNamespace(monotonic=lambda: 116.501)
            )
            rt.timer.cancel()
            rt._expire()
        assert "duration_at_start_minutes" not in hass.states.get(timer).attributes
        check(hass, "on", "active_unknown", "unknown")
        writer.write.assert_not_called()


async def test_flag_receipt_time_is_independent_of_decoder_speed(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        # A pair of buffered edges must not appear milliseconds apart just
        # because processing consecutive frames takes measurable time.
        with monkeypatch.context() as patch:
            clock = Mock(side_effect=(105 + i / 1000 for i in range(1000)))
            patch.setattr(coordinator, "time", SimpleNamespace(monotonic=clock))
            await receive(105, flag(True) + flag(False))
            assert clock.call_count > 2
        check(hass, "off", "off", "0")
        assert rt.diagnostics()["bde_boost_last_run"] is None
        await receive(110, flag(True))
        await receive(115, flag(False))
        assert rt.diagnostics()["bde_boost_last_run"]["on_reports"] == 1
        await receive(116, None)
        assert rt.diagnostics()["bde_boost_last_run"] is None
        writer.write.assert_not_called()
