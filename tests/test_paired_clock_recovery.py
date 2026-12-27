"""Two real HA entries, with independent synthetic streams and permissions."""

import asyncio
from datetime import UTC, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300, t300_strict_port
from custom_components.proxon_hesp.hesp.calendar import calendar_frame
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_auto_clock_sync import turn
from tests.test_reconnect_clock import ZONE
from tests.test_reconnect_clock import (
    enable_reconnect_entity as enable_reconnect_entity,
)
from tests.test_reconnect_clock import gateway as gateway
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_pair import BASE, READ, words

MORNING = BASE - timedelta(seconds=305)


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
@pytest.mark.parametrize(
    ("gateway", "panel", "tank", "enabled", "unstable"),
    [
        (MORNING, 0, -3, True, False),
        (MORNING, -3, 0, True, False),
        (MORNING, -3, -3, False, False),
        (MORNING, 0, -3, True, True),
        (True, -60, 0, True, False),
        (True, 0, -60, True, False),
        (True, -60, -60, True, False),
    ],
    indirect=["gateway"],
)
async def test_independent_comparisons_in_one_ha_instance(
    hass, gateway, calendar_entry, monkeypatch, panel, tank, enabled, unstable
):
    """D06 remains observation-only, even when both P2 triggers are enabled."""
    entry, calls, _, clock, mode = calendar_entry
    runtime = entry.runtime_data
    p2 = gateway.entry.runtime_data
    assert entry.data["host"] != gateway.entry.data["host"]
    seasonal = gateway.entry.options[c.CONF_AUTO_CLOCK_SYNC]
    if enabled:
        await turn(hass, gateway.switch, "turn_on")
    sync = AsyncMock(wraps=p2.sync_clock)
    monkeypatch.setattr(p2, "sync_clock", sync)
    monkeypatch.setattr(t300, "_utcnow", lambda: gateway.now.astimezone(UTC))
    monkeypatch.setattr(t300, "_snapshot_time", lambda: gateway.seconds)
    monkeypatch.setattr(
        t300, "time", SimpleNamespace(monotonic_ns=lambda: gateway.seconds * 10**9)
    )
    monkeypatch.setattr(runtime._read_recovery, "_clock", lambda: gateway.seconds)

    # The HA fixture freezes loop time. Yield normally for each direct D06
    # read without waiting on its 100 ms transport timer under the frozen loop.
    async def spacing(delay):
        assert delay == 0.1
        await asyncio.sleep(0)

    monkeypatch.setattr(
        t300_strict_port,
        "asyncio",
        SimpleNamespace(**(vars(asyncio) | {"sleep": spacing})),
    )
    calls.clear()

    def gap():
        return runtime.read_diagnostics["reference"]["clock_after_read_gap"]

    async def d06(at):
        gateway.move(at)
        clock[:] = words(gateway.now, tank)
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )

    await gateway.receive(1, panel)
    await runtime.async_refresh()
    gateway.move(10)
    mode[0] = "partial"
    await runtime.async_refresh()
    assert not runtime.last_update_success
    mode[0] = None
    await gateway.reconnect()
    await gateway.receive(301, panel)
    # The simulated HA timer may already have completed the first poll.
    if gap() is None:
        await runtime.async_refresh()
    assert gap()["status"] == "awaiting_second_poll"
    gateway.assert_silent()
    if enabled:
        assert p2.clock.last_check["result"] == "waiting_for_calendar"
    await gateway.receive(305, panel, dst=seasonal)
    if seasonal:
        await p2.clock._idle.wait()

    gateway.move(332)
    if unstable:
        mode[0] = "partial"
    await runtime.async_refresh()
    assert len(calls) >= 4 * len(REFERENCE_RANGES)
    assert all(call in REFERENCE_RANGES for call in calls)
    if unstable:
        assert gap()["status"] == "poll_failed"
    else:
        assert gap()["status"] == "awaiting_clock_pair"
        calls.clear()
        assert (await d06(333))["comparison_pair"]["status"] == "first_observation"
        response = await d06(339)
        assert calls == [READ, READ]
        assert response["device_minus_ha_minutes"] == tank
        assert gap()["status"] == ("device_behind" if tank else "already_current")
        if seasonal:
            assert response["comparison_pair"]["time_change"]["status"] == (
                "matches_expected_shift" if tank else "already_current"
            )
        elif tank:
            assert response["device_time"] == "07:27"
            assert response["ha_local"][11:16] == "07:30"

    if panel and enabled:
        frame = calendar_frame(
            (gateway.start + timedelta(seconds=305)).astimezone(ZONE)
        )
        gateway.writers[-1].write.assert_called_once_with(frame)
        assert p2.clock_sync_status == "confirmed"
        assert p2.application_bytes_sent == len(frame)
        if seasonal:
            assert {call.kwargs["source"] for call in sync.await_args_list} == {
                "dst",
                "reconnect",
            }
    else:
        gateway.assert_silent()
    assert not any(call[0] == 6 for call in calls)
