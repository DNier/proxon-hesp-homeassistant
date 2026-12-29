"""Qualification of an optional estimate, using synthetic monotonic time only."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from math import nextafter
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.boost_timing import MAX_FLAG_INTERVAL, BoostTiming
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    Reading,
)
from tests.test_bde_control_entities import GRANTS, REF, edit, ids
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import BOOST, COMFORT, frame, reply


def observe(timer, now, value=True, key="intensive_ventilation"):
    timer.observe(key, [] if value is None else [Reading(key, value)], now)


def started(minutes=30):
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    observe(timer, 105)
    timer.confirm(98, 105, minutes, 105)
    return timer


def test_rounding_against_early_display_interval_after_preset_change():
    # Arithmetic only. No 120-minute direct reply or SET is assumed on P2.
    # The earlier display observation falls 27.714–44.814 s after activation.
    timer = started(120)
    observe(timer, 106, 30, BDE_DURATION_KEY)
    for at in (110, 115, 120, 125):
        observe(timer, at)
    assert timer.remaining(127.714) == 120
    for at in (130, 135, 140):
        observe(timer, at)
    assert timer.remaining(144.814) == 120
    assert timer.snapshot(True, 144.814)["duration_at_start_minutes"] == 120


def test_last_minute_with_simulated_continuity_crosses_estimated_end():
    # Use the measured offsets relative to the first ON, but supply synthetic
    # intervening reports. The actual two captures cannot qualify a timer.
    timer = started(30)
    for elapsed in range(10, 1791, 5):
        observe(timer, 100 + elapsed)
    assert timer.remaining(1890.907) == 1
    observe(timer, 1895.648)
    assert timer.remaining(1899.999) == 1
    assert timer.remaining(1900) is None
    assert timer.snapshot(True, 1900.969)["status"] == "active_unknown"
    observe(timer, 1900.970, False)
    assert timer.snapshot(False, 1900.970)["remaining_minutes"] == 0
    run = timer.last_run(1900.970)
    assert run["first_on_to_last_on_s"] == 1795.648
    assert run["first_on_to_first_off_s"] == 1800.970


@pytest.mark.parametrize("minutes", (1, 30, 31, 120))
def test_arithmetic_only_start_preset_is_immutable(minutes):
    # Synthetic durations test the arithmetic, not the device's accepted range.
    timer = started(minutes)
    observe(timer, 106, 15, BDE_DURATION_KEY)
    timer.confirm(99, 105, 15, 106)
    for elapsed in range(10, minutes * 60, 5):
        observe(timer, 100 + elapsed)
        assert timer.remaining(100 + elapsed) == minutes - elapsed // 60
    end = 100 + minutes * 60
    assert timer.remaining(end - 0.001) == 1
    assert timer.expires_at == end
    assert timer.expire(end)
    assert timer.remaining(end) is None
    observe(timer, end + 0.1)
    assert timer.snapshot(True, end + 0.1) == {
        "status": "active_unknown",
        "remaining_minutes": None,
        "duration_at_start_minutes": minutes,
    }
    observe(timer, end + 5, False)
    assert timer.snapshot(False, end + 5)["remaining_minutes"] == 0
    observe(timer, end + 10)
    assert timer.remaining(end + 10) is None
    timer.confirm(end + 6, end + 10, 15, end + 10)
    assert timer.remaining(end + 10) == 15


@pytest.mark.parametrize(
    ("sent", "confirmed", "minutes", "now"),
    [
        (100, 105, 30, 105),
        (99, 99.99, 30, 105),
        (99, 106, 30, 105),
        (99, 105, 30, 112),
        (99, 105, 0, 105),
        (99, 105, -1, 105),
        (99, 105, True, 105),
        (99, 105, 30.0, 105),
        (float("-inf"), 105, 30, 105),
        (99, 105, 30, float("nan")),
    ],
)
def test_requires_fresh_edge_inside_confirmed_transaction(
    sent, confirmed, minutes, now
):
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    observe(timer, 105)
    timer.confirm(sent, confirmed, minutes, now)
    assert timer.remaining(105) is None
    assert timer.expires_at is None


@pytest.mark.parametrize("off", (None, 90, 100, 103, float("nan")))
def test_no_edge_on_initial_on_or_bad_spacing(off):
    timer = BoostTiming()
    if off is not None:
        observe(timer, off, False)
    observe(timer, 100)
    observe(timer, 105)
    timer.confirm(99, 105, 30, 105)
    assert timer.remaining(105) is None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("intensive_ventilation", None),
        ("intensive_ventilation", 1),
        ("fan_level", 3),
        ("operating_mode", "eco_winter"),
        (BDE_BOOST_KEY, False),
        (BDE_BOOST_KEY, None),
        (BDE_MODE_KEY, None),
        (BDE_FAN_POINTS[0x019D], None),
    ],
)
def test_contradiction_discards_estimate_even_if_on_reappears(key, value):
    timer = started()
    observe(timer, 106, value, key)
    assert timer.expires_at is None
    observe(timer, 110)
    timer.confirm(98, 105, 30, 110)
    assert timer.snapshot(True, 110) == {
        "status": "active_unknown",
        "remaining_minutes": None,
    }


def test_unknown_preset_cannot_change_or_rearm_the_confirmed_start():
    timer = started()
    observe(timer, 106, None, BDE_DURATION_KEY)
    observe(timer, 107, 15, BDE_DURATION_KEY)
    timer.confirm(98, 105, 15, 107)
    observe(timer, 110)
    assert timer.snapshot(True, 110) == {
        "status": "active_unknown",
        "remaining_minutes": None,
        "duration_at_start_minutes": 30,
    }
    assert timer.expires_at == 110 + MAX_FLAG_INTERVAL
    observe(timer, 115, False)
    assert timer.last_run(115)["confirmed_start_minutes"] == 30
    assert timer.snapshot(False, 115) == {"status": "off", "remaining_minutes": 0}
    observe(timer, 120)
    assert "duration_at_start_minutes" not in timer.snapshot(True, 120)


@pytest.mark.parametrize(
    ("received", "processed"),
    [(None, 110), (104, 110), (111, 110), (110, 116.501), (110, float("nan"))],
)
def test_ambiguous_stale_or_reordered_flags_invalidate_the_run(received, processed):
    timer = started()
    key = "intensive_ventilation"
    timer.observe(key, [Reading(key, True)], received, processed_at=processed)
    assert timer.expires_at is None
    observe(timer, 115)
    assert timer.snapshot(True, 115) == {
        "status": "active_unknown",
        "remaining_minutes": None,
    }
    observe(timer, 120, False)
    assert timer.last_run(120) is None


def test_gap_and_minute_deadlines_are_independent():
    timer = started()
    assert timer.expires_at == 105 + MAX_FLAG_INTERVAL
    for at in range(110, 160, 5):
        observe(timer, at)
    assert timer.expires_at == 160
    assert timer.expire(160.001)
    assert timer.remaining(160.001) == 29
    assert timer.expires_at == 155 + MAX_FLAG_INTERVAL
    assert timer.expire(155 + MAX_FLAG_INTERVAL + 0.01)
    assert timer.expires_at is None
    observe(timer, 162)
    assert timer.remaining(162) is None


def test_late_confirmation_preserves_first_on_when_the_run_is_continuous():
    timer = BoostTiming()
    observe(timer, 95, False)
    for now in range(100, 166, 5):
        observe(timer, now)
    assert timer.remaining(166) is None
    timer.confirm(98, 105, 30, 166)
    assert timer.remaining(166) == 29
    observe(timer, 170, False)
    assert timer.last_run(170)["confirmed_start_minutes"] == 30


def test_late_confirmation_cannot_bind_across_manual_stop_and_restart():
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    observe(timer, 105, False)
    observe(timer, 110)
    # A time interval containing two starts cannot identify the current one.
    timer.confirm(98, 111, 30, 112)
    assert timer.snapshot(True, 112) == {
        "status": "active_unknown",
        "remaining_minutes": None,
    }
    observe(timer, 115, False)
    assert timer.last_run(115)["confirmed_start_minutes"] is None


@pytest.mark.parametrize("clock", (104.999, float("nan"), float("inf")))
def test_broken_clock_drops_the_run_and_notifies_even_before_deadline(clock):
    timer = started()
    assert timer.expire(clock)
    assert timer.expires_at is None
    observe(timer, 110)
    assert timer.remaining(110) is None
    observe(timer, 115, False)
    assert timer.last_run(115) is None
    observe(timer, 120)
    timer.confirm(119, 120, 30, 120)
    assert timer.remaining(120) == 30


def test_expired_edge_cannot_be_revived_by_late_confirmation_and_queued_flag():
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    # No estimate yet. A timer callback sees the flag expire before the next
    # queued observation and before completion of the original HA operation.
    timer.expire(106.501)
    key = "intensive_ventilation"
    timer.observe(key, [Reading(key, True)], 105, processed_at=107)
    timer.confirm(98, 105, 30, 107)
    assert timer.remaining(107) is None
    assert timer.expires_at is None


@pytest.mark.parametrize("start", (6692.123456, 8387108.123456))
def test_fractional_clock_exact_boundaries_through_long_run(start):
    # A real monotonic timestamp has a fractional part. Crossing a power of
    # two can round the final deadline differently from an earlier boundary.
    timer = BoostTiming()
    observe(timer, start - 5, False)
    observe(timer, start)
    timer.confirm(start - 2, start, 120, start)
    for minute in range(1, 121):
        boundary = start + minute * 60
        for offset in range(55, 0, -5):
            observe(timer, boundary - offset)
        assert timer.remaining(nextafter(boundary, 0.0)) == 121 - minute
        assert timer.expires_at == boundary
        assert timer.expire(boundary)
        assert timer.remaining(boundary) == (120 - minute or None)
        assert timer.expires_at > boundary
        observe(timer, boundary)
    assert timer.snapshot(True, boundary)["status"] == "active_unknown"
    observe(timer, boundary + 5, False)
    assert timer.last_run(boundary + 5)["confirmed_start_minutes"] == 120


@pytest.mark.parametrize(
    "reason",
    (
        "gap",
        "direct_off",
        "unknown_preset",
        "mode_change",
        "request_change",
        "profile",
        "disconnect",
        "reload",
        "stale",
    ),
)
async def test_loss_of_evidence_in_ha(hass, monkeypatch, tmp_path, reason):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        registry = er.async_get(hass)
        status = registry.async_get_entity_id("sensor", DOMAIN, "panel_bde_boost_timer")
        minutes = registry.async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_boost_remaining"
        )
        active = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )

        def check(state, left):
            assert hass.states.is_state(status, state)
            assert hass.states.is_state(minutes, left)

        check("off", "0")
        await receive(101, reply(0x195, 30))
        await receive(102, reply(0x19A, 1))
        check("off", "0")
        await receive(104.9, b"".join(cycle(BOOST)))
        check("active_unknown", "unknown")
        # Full service and journal path covered separately by test_boost_service_replay.
        rt.confirm_boost_start(103, 104.9, 30)
        rt._notify()
        check("active_estimated", "30")
        last_regular = rt.last_valid_received
        if reason == "gap":
            with monkeypatch.context() as patch:
                patch.setattr(
                    coordinator, "time", SimpleNamespace(monotonic=lambda: 111.5)
                )
                rt.timer.cancel()
                rt._expire()
        elif reason == "profile":
            rt.configure_p2_reference_display(False)
            check("unavailable", "unavailable")
            rt.configure_p2_reference_display(True)
        elif reason == "reload":

            @asynccontextmanager
            async def resumed(host, port, writer_callback):
                writer_callback(writer)
                reader = asyncio.StreamReader()
                reader.feed_data(reply(0x195, 30) + b"".join(cycle(BOOST)))
                yield reader

            monkeypatch.setattr(coordinator, "open_receiver", resumed)
            entry = session.entry
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
            assert entry.runtime_data is not rt
            assert rt.boost_timing.expires_at is None
            assert hass.states.is_state(active, "on")
            check("active_unknown", "unknown")
            writer.write.assert_not_called()
            return
        elif reason == "stale":
            monkeypatch.setattr(
                coordinator, "time", SimpleNamespace(monotonic=lambda: 136)
            )
            rt.timer.cancel()
            rt._expire()
            check("unavailable", "unavailable")
            assert rt.boost_timing.expires_at is None
            writer.write.assert_not_called()
            return
        elif reason == "disconnect":
            await receive(105.4, None)
            check("unavailable", "unavailable")
            assert rt.boost_timing.expires_at is None
            writer.write.assert_not_called()
            return
        else:
            # A second reply in the same receive must not mask a contradiction.
            await receive(
                105.4,
                {
                    "direct_off": reply(0x19A, 0),
                    "unknown_preset": reply(0x195, 31) + reply(0x195, 30),
                    "mode_change": reply(0x191, 2) + reply(0x191, 3),
                    "request_change": frame("124000", 0x19D, b"\x03\0")
                    + frame("124000", 0x19D, b"\x04\0"),
                }[reason],
            )
        assert rt.last_valid_received == last_regular
        check("active_unknown", "unknown")
        attributes = hass.states.get(status).attributes
        if reason == "unknown_preset":
            assert attributes["duration_at_start_minutes"] == 30
        else:
            assert "duration_at_start_minutes" not in attributes
        assert hass.states.is_state(active, "on")
        await receive(112 if reason == "gap" else 109.9, cycle(BOOST)[67])
        check("active_unknown", "unknown")
        await receive(114, cycle(COMFORT)[67])
        check("off", "0")
        await receive(115, None)
        check("unavailable", "unavailable")
        writer.write.assert_not_called()


async def test_boost_switch_shows_time_without_optional_sensors(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        registry = er.async_get(hass)
        switch = registry.async_get_entity_id(
            "switch", DOMAIN, "panel_bde_control_boost"
        )
        for key in ("bde_boost_timer", "bde_boost_remaining"):
            assert (
                hass.states.get(
                    registry.async_get_entity_id("sensor", DOMAIN, f"panel_{key}")
                )
                is None
            )
        await receive(101, reply(0x195, 30))
        await receive(104.9, b"".join(cycle(BOOST)))
        session.runtime.confirm_boost_start(103, 104.9, 30)
        session.runtime._notify()
        assert hass.states.get(switch).attributes["remaining_minutes"] == 30
        for i in range(1, 14):
            await receive(104.9 + i * 4.9, b"".join(cycle(BOOST)))
        attrs = hass.states.get(switch).attributes
        assert attrs["remaining_minutes"] == 29
        assert attrs["duration_at_start_minutes"] == 30
        assert "preset_readback_minutes" not in attrs
        active = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )
        # A compressor start removes the switch, not the current run.
        await receive(173.5, b"".join(cycle(replace(BOOST, rpm=2650.0))))
        assert hass.states.is_state(switch, "unavailable")
        observed = hass.states.get(active).attributes
        assert observed["operating_limit"] == "compressor"
        assert observed["remaining_minutes"] == 29
        assert observed["duration_at_start_minutes"] == 30
        # Stopping and restarting locally cannot transfer the HA estimate.
        await receive(178.4, b"".join(cycle(replace(COMFORT, rpm=2650.0))))
        assert hass.states.is_state(active, "off")
        assert hass.states.get(active).attributes["remaining_minutes"] == 0
        await receive(183.3, b"".join(cycle(replace(BOOST, rpm=2650.0))))
        observed = hass.states.get(active).attributes
        assert observed["time_status"] == "active_unknown"
        assert "remaining_minutes" not in observed
        assert "duration_at_start_minutes" not in observed
        with pytest.raises(HomeAssistantError):
            await session.runtime.async_bde_control("boost", False)
        assert not session.reservations_started
        writer.write.assert_not_called()


async def test_passive_boost_reports_operating_limits_and_late_stage(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        switch = ids(hass)["boost"]
        active = er.async_get(hass).async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )

        def attrs():
            return hass.states.get(active).attributes

        await receive(101, reply(0x195, 30))
        assert attrs()["preset_readback_minutes"] == 30
        await receive(102, cycle(replace(COMFORT, target=20.5))[53])
        assert hass.states.is_state(switch, "unavailable")
        assert attrs()["operating_limit"] == "target"
        await receive(103, cycle(COMFORT)[53] + cycle(BOOST)[67])
        assert attrs()["operating_limit"] == "level"
        await receive(104, cycle(BOOST)[69])
        assert attrs()["requested_level"] == 4 and attrs()["controller_level"] == 3
        assert "operating_limit" not in attrs()
        await receive(104.5, cycle(BOOST)[66])
        for entity in (active, switch):
            assert hass.states.get(entity).attributes["controller_level"] == 4
        await receive(105, frame("224000", 0x208, bytes.fromhex("ffffffff")))
        for entity in (active, switch):
            assert "controller_level" not in hass.states.get(entity).attributes
        await receive(105.5, cycle(BOOST)[66])
        assert attrs()["controller_level"] == 4
        # A fresh controller cannot keep the six-second mode report alive.
        await receive(106, cycle(BOOST)[66])
        assert "controller_level" not in attrs()
        await receive(107, frame("224000", 0x6C, bytes.fromhex("27000000")))
        assert attrs()["operating_limit"] == "valves"
        await receive(108, frame("224000", 0x51C, bytes.fromhex("ffffffff")))
        assert attrs()["operating_limit"] == "missing"
        assert "controller_level" not in attrs()
        await receive(109, None)
        assert hass.states.is_state(active, "unavailable")
        assert "remaining_minutes" not in attrs()
        assert not session.reservations_started
        writer.write.assert_not_called()


async def test_time_and_levels_remain_visible_without_control_grant(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        await edit(hass, session.entry, {GRANTS["boost"]: False})
        assert session.entry.options[REF] is True and not session.permissions
        assert hass.states.is_state(ids(hass)["boost"], "unavailable")
        active = er.async_get(hass).async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )
        await receive(101, reply(0x195, 30))
        await receive(102, b"".join(cycle(replace(COMFORT, rpm=2650.0))))
        attrs = hass.states.get(active).attributes
        assert attrs["requested_level"] == attrs["controller_level"] == 3
        assert attrs["operating_limit"] == "compressor"
        assert attrs["preset_readback_minutes"] == 30
        assert attrs["remaining_minutes"] == 0
        await receive(131, b"".join(cycle(BOOST)))
        attrs = hass.states.get(active).attributes
        assert attrs["time_status"] == "active_unknown"
        assert "preset_readback_minutes" not in attrs
        assert "remaining_minutes" not in attrs
        writer.write.assert_not_called()


async def test_manual_stop_and_restart_do_not_reuse_confirmed_start(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        registry = er.async_get(hass)
        switch = registry.async_get_entity_id(
            "switch", DOMAIN, "panel_bde_control_boost"
        )
        status = registry.async_get_entity_id("sensor", DOMAIN, "panel_bde_boost_timer")
        minutes = registry.async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_boost_remaining"
        )
        await receive(101, reply(0x195, 30))
        await receive(104.9, b"".join(cycle(BOOST)))
        rt.confirm_boost_start(103, 104.9, 30)
        rt._notify()
        # A delayed controller level and a stored Eco preset do not
        # contradict the current request. A second 0195 is not a new start.
        await receive(
            105.4,
            frame("124000", 0x192, b"\x03\0")
            + reply(0x196, 3)
            + reply(0x191, 3)
            + frame("118007", 0x191, b"\x02\0")
            + frame("124000", 0x19D, b"\x04\0")
            + reply(0x195, 30),
        )
        assert hass.states.is_state(status, "active_estimated")
        assert hass.states.is_state(minutes, "30")
        attrs = hass.states.get(switch).attributes
        assert attrs["time_status"] == "active_estimated"
        assert attrs["remaining_minutes"] == attrs["duration_at_start_minutes"] == 30
        assert attrs["preset_readback_minutes"] == 30
        await receive(109.8, b"".join(cycle(COMFORT)))
        assert hass.states.get(switch).attributes["remaining_minutes"] == 0
        assert "duration_at_start_minutes" not in hass.states.get(switch).attributes
        assert hass.states.is_state(status, "off")
        assert hass.states.is_state(minutes, "0")
        assert rt.boost_timing.expires_at is None
        await receive(110.2, reply(0x195, 30) + reply(0x19A, 1))
        assert hass.states.is_state(status, "off")
        await receive(114.7, b"".join(cycle(BOOST)))
        attrs = hass.states.get(switch).attributes
        assert attrs["time_status"] == "active_unknown"
        assert "remaining_minutes" not in attrs
        assert "duration_at_start_minutes" not in attrs
        assert hass.states.is_state(status, "active_unknown")
        assert hass.states.is_state(minutes, "unknown")
        # Even a late journal completion for the previous run cannot bind here.
        rt.confirm_boost_start(103, 104.9, 30)
        await receive(119.6, b"".join(cycle(BOOST)))
        assert hass.states.is_state(status, "active_unknown")
        assert hass.states.is_state(minutes, "unknown")
        assert "duration_at_start_minutes" not in hass.states.get(status).attributes
        writer.write.assert_not_called()
