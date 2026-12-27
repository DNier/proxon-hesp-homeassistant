"""Synthetic HA replays of the transition order in six earlier BDE captures."""

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, frame


def flag(enabled):
    return frame("118000", 0x1F8, (0x40 if enabled else 0).to_bytes(4, "little"))


def demand(level):
    return frame("118000", 0xE1, level.to_bytes(2, "little"))


def check(hass, active, status, remaining):
    registry = er.async_get(hass)
    for domain, key, expected in (
        ("binary_sensor", "intensive_ventilation", active),
        ("sensor", "bde_boost_timer", status),
        ("sensor", "bde_boost_remaining", remaining),
    ):
        entity = registry.async_get_entity_id(domain, DOMAIN, f"panel_{key}")
        assert hass.states.get(entity).state == expected


async def test_two_requests_for_four_with_inactive_flag(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (_, writer, receive):
        for index, level in enumerate((3, 4, 3, 2, 1, 4, 1)):
            at = 105 + index * 5
            await receive(at, demand(level))
            check(hass, "off", "off", "0")
            await receive(at + 0.1, flag(False))
            check(hass, "off", "off", "0")
        writer.write.assert_not_called()


@pytest.mark.parametrize("demand_minus_off_ms", (-896, -1317, 109))
async def test_end_follows_flag_in_both_arrival_orders(
    hass, monkeypatch, demand_minus_off_ms
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        await receive(104.8, demand(4))
        await receive(105, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        # Simulate a confirmed HA start to stress the estimate as well.
        # The historical runs themselves contained no direct duration reply.
        rt = session.runtime
        rt.confirm_boost_start(103, 105, 30)
        rt._notify()
        check(hass, "on", "active_estimated", "30")
        at = 110 + demand_minus_off_ms / 1000
        if at < 110:
            await receive(at, demand(3))
            check(hass, "on", "active_unknown", "unknown")
        await receive(110, flag(False))
        check(hass, "off", "off", "0")
        if at > 110:
            await receive(at, demand(3))
            check(hass, "off", "off", "0")
        writer.write.assert_not_called()


async def test_separate_recordings_cannot_substantiate_a_countdown(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        await receive(104.8, demand(4))
        await receive(105, flag(True))
        session.runtime.confirm_boost_start(103, 105, 30)
        session.runtime._notify()
        check(hass, "on", "active_estimated", "30")
        # Unobserved middle, then a short final window. No invented remainder.
        await receive(1900, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        await receive(1905.970, flag(False))
        check(hass, "off", "off", "0")
        writer.write.assert_not_called()
