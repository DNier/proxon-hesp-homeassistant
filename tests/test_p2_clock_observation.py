"""Distinguish a live P2 difference, the last observation and the last usable one."""

import asyncio
from datetime import datetime

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp.checksum import checksum
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway


@pytest.fixture
async def display(hass, gateway, request):
    """Enable both optional sensors as on an existing installation."""
    entry = gateway.entry
    registry = er.async_get(hass)
    sensors = []
    for key in ("device_clock_difference", "device_clock_check_status"):
        sensor = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.unique_id}_{key}"
        )
        assert (
            sensor
            and registry.async_get(sensor).disabled_by
            == er.RegistryEntryDisabler.INTEGRATION
        )
        registry.async_update_entity(sensor, disabled_by=None)
        sensors.append(sensor)
    if getattr(request, "param", False):
        button = registry.async_get_entity_id(
            "button", DOMAIN, f"{entry.unique_id}_clock_sync"
        )
        registry.async_update_entity(button, disabled_by=None)
    gateway.start = datetime.fromisoformat("2026-12-29T13:30:00Z")
    gateway.move(0)
    gateway.bootstrap = True
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return tuple(sensors)


@pytest.mark.parametrize(
    "gateway", [datetime.fromisoformat("2026-12-29T13:30:00Z")], indirect=True
)
@pytest.mark.parametrize(
    ("valid", "bad", "cause"),
    [
        ([(25, -3), (45, -3)], (60, -4), "stalled_calendar"),
        ([(1, -2)], (2, -1), "inconsistent_samples"),
        ([], (2, 4), "inconsistent_samples"),
    ],
)
async def test_bad_progress_cannot_replace_the_last_comparison(
    gateway, valid, bad, cause
):
    for when, offset in valid:
        await gateway.receive(when, offset)
    clock = gateway.entry.runtime_data.clock
    comparison = clock.last_comparison.copy()
    await gateway.receive(*bad)
    assert clock.last_comparison == comparison
    assert clock.diagnostics()["last_observation"]["status"] == cause
    gateway.assert_silent()


async def test_stalled_calendar_preserves_history_through_disconnect(
    hass, gateway, display
):
    difference, status = display
    assert hass.states.is_state(status, "device_behind")
    assert hass.states.is_state(difference, "-3")
    for when in (25, 45, 59):
        await gateway.receive(when)
    before = hass.states.get(status).attributes
    assert before["last_device_local"] == "2026-12-29T14:27"
    assert before["assumed_timezone"] == "Europe/Berlin"
    assert before["last_device_minus_ha_minutes"] == -3
    assert before["last_comparison_utc"] == "2026-12-29T13:30:59+00:00"
    await gateway.receive(60, -4)
    for when in (60, 65):
        if when == 65:
            await gateway.receive(when, -4)
        assert hass.states.is_state(difference, "unavailable")
        state = hass.states.get(status)
        assert state.state == "stalled_calendar"
        assert state.attributes["last_attempt_utc"] == gateway.now.isoformat()
        for key in (
            "last_device_local",
            "last_device_minus_ha_minutes",
            "last_comparison_utc",
        ):
            assert state.attributes[key] == before[key]
    await gateway.reconnect(70)
    assert hass.states.is_state(difference, "unavailable")
    assert hass.states.is_state(status, "stalled_calendar")
    await gateway.receive(71, 0)
    assert hass.states.is_state(status, "same_minute")
    assert hass.states.is_state(difference, "0")
    assert (
        hass.states.get(status).attributes["last_comparison_utc"]
        == gateway.now.isoformat()
    )
    gateway.assert_silent()


async def test_status_tracks_rejected_and_fresh_receipts_separately(
    hass, gateway, display
):
    difference, status = display
    await gateway.receive(1, -2)
    before = hass.states.get(status).attributes
    await gateway.receive(2, -1)
    assert hass.states.is_state(difference, "unavailable")
    assert hass.states.is_state(status, "inconsistent_samples")
    await gateway.receive(4, wrong_day=True)
    state = hass.states.get(status)
    assert state.state == "invalid_calendar"
    assert state.attributes["last_comparison_utc"] == before["last_comparison_utc"]
    assert state.attributes["last_attempt_utc"] == gateway.now.isoformat()
    await gateway.receive(5, 3)
    assert hass.states.is_state(status, "device_ahead")
    assert hass.states.is_state(difference, "3")
    await gateway.receive(6, -3)
    assert hass.states.is_state(difference, "unavailable")
    assert hass.states.is_state(status, "inconsistent_samples")
    await gateway.receive(12, -3)
    assert hass.states.is_state(difference, "-3")
    assert hass.states.is_state(status, "device_behind")
    gateway.assert_silent()


@pytest.mark.parametrize("display", [True], indirect=True)
@pytest.mark.parametrize(
    ("bad", "cause", "recovered"),
    [
        ([(2, 4)], "inconsistent_samples", (8, 4)),
        ([(25, -3), (45, -3), (60, -4)], "stalled_calendar", (68, -3)),
    ],
)
async def test_manual_clock_action_waits_for_plausible_progress(
    hass, gateway, display, bad, cause, recovered
):
    entry = gateway.entry
    registry = er.async_get(hass)
    button = registry.async_get_entity_id(
        "button", DOMAIN, f"{entry.unique_id}_clock_sync"
    )
    assert hass.states.get(button).state != "unavailable"
    for when, offset in bad:
        await gateway.receive(when, offset)
    with pytest.raises(HomeAssistantError, match=cause):
        await entry.runtime_data.sync_clock()
    gateway.assert_silent()
    assert hass.states.is_state(button, "unavailable")
    when, offset = recovered
    await gateway.receive(when, offset)
    if cause == "stalled_calendar":
        # The first advancing minute after a stall starts a new baseline.
        await gateway.receive(when + 5, offset)
    assert hass.states.is_state(display[0], str(offset))
    assert hass.states.get(button).state != "unavailable"
    gateway.assert_silent()


async def test_reply_waits_for_confirmation_before_it_replaces_history(
    hass, gateway, display
):
    difference, status = display
    before = hass.states.get(status).attributes
    runtime = gateway.entry.runtime_data
    writer = gateway.writers[-1]

    async def hold_reply():
        await asyncio.sleep(0)
        assert runtime._clock_pending.result() is True
        assert hass.states.is_state(difference, "unavailable")
        observed = hass.states.get(status)
        assert observed.state == "pending_confirmation"
        assert observed.attributes["last_device_local"] == before["last_device_local"]

    writer.drain.side_effect = hold_reply
    gateway.move(2)
    await runtime.sync_clock()
    assert runtime.clock_sync_status == "confirmed"
    assert hass.states.is_state(difference, "0")
    confirmed = hass.states.get(status)
    assert confirmed.state == "same_minute"
    assert confirmed.attributes["last_comparison_utc"] == gateway.now.isoformat()
    assert confirmed.attributes["last_device_local"] == "2026-12-29T14:30"
    writer.write.assert_called_once()


async def test_calendar_received_before_dispatch_is_not_an_echo(
    hass, gateway, display, monkeypatch
):
    difference, status = display
    runtime = gateway.entry.runtime_data
    reserve = runtime.clock.journal.reserve
    before = runtime.clock.last_comparison.copy()

    async def interrupt(*args):
        await reserve(*args)
        gateway.move(2)
        gateway.reader.feed_data(gateway.calendar(0))
        await asyncio.sleep(0)

    monkeypatch.setattr(runtime.clock.journal, "reserve", interrupt)
    with pytest.raises(HomeAssistantError):
        await runtime.sync_clock()
    gateway.assert_silent()
    assert runtime.clock_sync_status == "aborted"
    assert runtime.clock.last_comparison == before
    assert hass.states.is_state(status, "changed_before_send")
    assert hass.states.is_state(difference, "unavailable")
    await gateway.receive(7, 0)
    assert hass.states.is_state(difference, "0")
    assert hass.states.is_state(status, "same_minute")
    gateway.assert_silent()


def seconds_frame(hour, minute, second):
    value = hour | (minute << 5) | (second << 11)
    body = bytes.fromhex("2240003003000008") + value.to_bytes(4, "little")
    return body + checksum(body).to_bytes(2, "little")


@pytest.mark.parametrize("order", ["before", "after", "batch", "invalid"])
async def test_separate_seconds_veto_a_contradictory_calendar(
    hass, gateway, display, order
):
    difference, status = display
    rt = gateway.entry.runtime_data
    before = rt.clock.last_comparison.copy()
    gateway.move(2)
    wrong = (
        seconds_frame(14, 27, 62) if order == "invalid" else seconds_frame(15, 27, 2)
    )
    frames = wrong
    if order == "batch":
        frames += gateway.calendar() + seconds_frame(14, 27, 2)
    gateway.reader.feed_data(frames)
    await hass.async_block_till_done()
    if order == "before":
        await gateway.receive(4)
    assert hass.states.is_state(status, "clock_conflict")
    assert hass.states.is_state(difference, "unavailable")
    assert rt.clock.last_comparison == before
    with pytest.raises(HomeAssistantError, match="clock_conflict"):
        await rt.sync_clock()
    gateway.assert_silent()
    gateway.move(7)
    gateway.reader.feed_data(seconds_frame(14, 27, 7))
    await hass.async_block_till_done()
    await gateway.receive(9)
    assert hass.states.is_state(difference, "-3")
    await rt.sync_clock()
    assert rt.clock_sync_status == "confirmed"


async def test_seconds_can_cross_a_minute_between_receipts(hass, gateway, display):
    await gateway.receive(25)
    await gateway.receive(48)
    await gateway.receive(59)
    gateway.move(61)
    gateway.reader.feed_data(seconds_frame(14, 28, 1))
    await hass.async_block_till_done()
    assert hass.states.is_state(display[0], "-3")
    gateway.assert_silent()


async def test_seconds_contradict_confirmation_during_drain(hass, gateway, display):
    rt = gateway.entry.runtime_data

    async def conflict():
        await asyncio.sleep(0)
        assert rt._clock_pending.result()
        gateway.move(1)
        gateway.reader.feed_data(seconds_frame(14, 27, 1))
        await asyncio.sleep(0)

    rt.writer.drain.side_effect = conflict
    with pytest.raises(HomeAssistantError, match="unconfirmed"):
        await rt.sync_clock()
    assert rt.clock.journal.blocked
    assert rt.clock_bytes_confirmed == 0
    rt.writer.write.assert_called_once()


@pytest.mark.parametrize("display", [True], indirect=True)
async def test_boundary_and_partial_seconds_never_authorize_manual_correction(
    hass, gateway, display
):
    gateway.move(2)
    gateway.reader.feed_data(seconds_frame(14, 27, 2)[:10])
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="pending_input"):
        await gateway.entry.runtime_data.sync_clock()
    gateway.reader.feed_data(seconds_frame(14, 27, 2)[10:])
    await hass.async_block_till_done()
    await gateway.receive(28)
    await gateway.receive(53)
    await gateway.receive(60, -2)
    await gateway.receive(65, -1)
    await gateway.receive(70, -1)
    assert hass.states.is_state(display[1], "minute_boundary")
    assert hass.states.is_state(display[0], "-1")
    button = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{gateway.entry.unique_id}_clock_sync"
    )
    assert hass.states.is_state(button, "unavailable")
    gateway.assert_silent()
