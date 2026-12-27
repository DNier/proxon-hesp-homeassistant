"""Exercise the P2 temperature estimate through checksum-validated passive RX."""

import asyncio
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.const import (
    CONF_P2_REFERENCE_DISPLAY,
    DOMAIN,
    PROFILE,
)
from custom_components.proxon_hesp.coordinator import ProxonRuntime
from custom_components.proxon_hesp.hesp.checksum import checksum


def frame(dp, payload, header="224000"):
    body = (
        bytes.fromhex(header)
        + dp.to_bytes(2, "little")
        + b"\x00\x00"
        + bytes((2 * len(payload),))
        + payload
    )
    return body + checksum(body).to_bytes(2, "little")


def temperatures(t7=204, t5=120, t8=100, *, header="224000"):
    # T3=FFFF and T12=19.9 °C intentionally differ from the actual inputs.
    values = (235, t7, 85, -1, t5, 85, t8, 199, 205, 250, 0)
    return frame(0x03B7, struct.pack("<11h", *values), header)


def fan_rpm(supply=700, extract=1000):
    return frame(0x00C9, struct.pack("<2f", supply, extract))


def valves(payload="27000000"):
    return frame(0x006C, bytes.fromhex(payload))


def status(payload="1a130080"):
    return frame(0x0208, bytes.fromhex(payload))


CYCLE = (
    fan_rpm(),
    frame(0x0160, b"\x00"),
    valves(),
    status(),
    temperatures(),
)
ESTIMATE = 81


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    clock.monotonic = lambda: clock.now
    # Replace the coordinator's module binding without changing the HA loop clock.
    monkeypatch.setattr(coordinator, "time", clock)
    return clock


def feed(runtime, clock, at, frames=CYCLE):
    clock.now = at
    runtime.decoder.feed(b"".join(frames))


def qualify(runtime, clock, start=0):
    for at in range(start, start + 61, 5):
        feed(runtime, clock, at)


def p2_runtime(hass, enabled=True):
    runtime = ProxonRuntime(hass, "gateway.test", 4196, p2_reference_display=enabled)
    runtime.connected = True
    return runtime


async def test_window_starts_after_all_guards_and_accepts_split_rx(hass, clock):
    runtime = p2_runtime(hass)
    partial = tuple(frame for index, frame in enumerate(CYCLE) if index != 1)
    for at in range(0, 61, 5):
        feed(runtime, clock, at, partial)
    assert runtime.get_heat_recovery_estimate() is None

    for at in range(65, 125, 5):
        feed(runtime, clock, at)
        assert runtime.get_heat_recovery_estimate() is None

    wire = b"".join(CYCLE)
    feed(runtime, clock, 124.999, (wire[:-1],))
    assert runtime.get_heat_recovery_estimate() is None
    feed(runtime, clock, 125, (wire[-1:],))
    assert runtime.get_heat_recovery_estimate() == ESTIMATE


async def test_qualified_sources_do_not_enable_generic_profile(hass, clock):
    runtime = p2_runtime(hass, enabled=False)
    qualify(runtime, clock)
    assert runtime.get_heat_recovery_estimate() is None


@pytest.mark.parametrize(
    "invalid",
    [
        pytest.param(fan_rpm(0, 1000), id="one-fan-stopped"),
        pytest.param(fan_rpm(699, 1000), id="imbalanced-speed"),
        pytest.param(fan_rpm(float("nan"), 1000), id="invalid-rpm"),
        pytest.param(frame(0x0160, b"\x01"), id="bypass"),
        pytest.param(frame(0x0160, b"\x02"), id="unknown-bypass"),
        pytest.param(valves("a7000000"), id="defrost-valve"),
        pytest.param(valves("27010000"), id="preheat-bit"),
        pytest.param(valves("67000000"), id="unqualified-valve-word"),
        pytest.param(status("1a130090"), id="defrost-status"),
        pytest.param(status("1a930080"), id="otherwise-valid-status-change"),
        pytest.param(valves("27020000"), id="otherwise-valid-valve-change"),
    ],
)
async def test_guard_interrupts_and_requires_another_full_minute(hass, clock, invalid):
    runtime = p2_runtime(hass)
    qualify(runtime, clock)
    assert runtime.get_heat_recovery_estimate() == ESTIMATE

    feed(runtime, clock, 61, (invalid,))
    assert runtime.get_heat_recovery_estimate() is None
    for at in range(65, 125, 5):
        feed(runtime, clock, at)
        assert runtime.get_heat_recovery_estimate() is None
    feed(runtime, clock, 125)
    assert runtime.get_heat_recovery_estimate() == ESTIMATE


@pytest.mark.parametrize(
    ("point", "limit"),
    [
        pytest.param(0, 30, id="fan"),
        pytest.param(1, 30, id="bypass"),
        pytest.param(2, 15, id="valves"),
        pytest.param(3, 15, id="status"),
    ],
)
async def test_stale_guard_needs_a_full_new_window(hass, clock, point, limit):
    runtime = p2_runtime(hass)
    qualify(runtime, clock)
    incomplete = tuple(packet for index, packet in enumerate(CYCLE) if index != point)
    for at in range(65, 60 + limit, 5):
        feed(runtime, clock, at, incomplete)
        assert runtime.get_heat_recovery_estimate() == ESTIMATE

    clock.now = 60 + limit + 0.001
    assert runtime.get_heat_recovery_estimate() is None
    start = 65 + limit
    feed(runtime, clock, start)
    assert runtime.get_heat_recovery_estimate() is None
    for at in range(start + 5, start + 60, 5):
        feed(runtime, clock, at)
        assert runtime.get_heat_recovery_estimate() is None
    feed(runtime, clock, start + 60)
    assert runtime.get_heat_recovery_estimate() == ESTIMATE


async def test_temperatures_are_atomic_and_do_not_restart_valid_guards(hass, clock):
    runtime = p2_runtime(hass)
    qualify(runtime, clock)
    assert runtime.get_heat_recovery_estimate() == ESTIMATE

    # These three checksum-valid packets collectively contain each input, but
    # none has three valid temperatures at once.
    for at, packet in enumerate(
        (temperatures(t7=-1), temperatures(t5=-1), temperatures(t8=-1)), 61
    ):
        feed(runtime, clock, at, (packet,))
        assert runtime.get_heat_recovery_estimate() is None

    malformed = temperatures(t7=210)
    malformed = malformed[:-1] + bytes((malformed[-1] ^ 1,))
    feed(
        runtime,
        clock,
        64,
        (malformed, temperatures(header="224001"), frame(0x03B7, b"\x00" * 20)),
    )
    assert runtime.get_heat_recovery_estimate() is None
    feed(runtime, clock, 65, (temperatures(),))
    assert runtime.get_heat_recovery_estimate() == ESTIMATE

    for at in range(70, 96, 5):
        feed(runtime, clock, at, CYCLE[:-1])
    clock.now = 95.001
    assert runtime.get_heat_recovery_estimate() is None
    feed(runtime, clock, 96, (temperatures(),))
    assert runtime.get_heat_recovery_estimate() == ESTIMATE


@pytest.mark.parametrize(
    ("t7", "t5", "t8", "expected"),
    [
        (130, 110, 100, 67),
        (129, 110, 100, None),
        (90, 95, 100, None),
        (204, 205, 100, None),
        (204, 99, 100, None),
        (204, 120, -501, None),
        (204, 204, 100, 0),
        (204, 100, 100, 100),
    ],
)
async def test_valid_temperature_range_and_no_clamping(
    hass, clock, t7, t5, t8, expected
):
    runtime = p2_runtime(hass)
    qualify(runtime, clock)
    feed(runtime, clock, 61, (temperatures(t7, t5, t8),))
    assert runtime.get_heat_recovery_estimate() == expected


async def test_native_sensor_opt_in_keeps_registry_id_and_sends_nothing(
    hass, frames, clock
):
    streams = []

    async def connect(*args):
        reader = asyncio.StreamReader()
        reader.feed_data(frames["0xe1"])
        writer = MagicMock(wait_closed=AsyncMock())
        streams.append((reader, writer))
        return reader, writer

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="PROXON",
        unique_id="heat-unit",
        data={"host": "gateway.test", "port": 4196, "profile": PROFILE},
        options={CONF_P2_REFERENCE_DISPLAY: True},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    unique_id = "heat-unit_heat_recovery_estimate"
    with patch(
        "custom_components.proxon_hesp.hesp.transport.open_stream", side_effect=connect
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        registered = registry.async_get(entity_id)
        assert registered.disabled_by == er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entity_id) is None

        registry.async_update_entity(entity_id, disabled_by=None)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) == entity_id
        assert registry.async_get(entity_id).id == registered.id
        assert hass.states.get(entity_id).state == "unavailable"

        reader, _ = streams[-1]
        for at in range(0, 61, 5):
            clock.now = at
            reader.feed_data(b"".join(CYCLE))
            await hass.async_block_till_done()

        result = hass.states.get(entity_id)
        assert result.state == str(ESTIMATE)
        assert result.attributes["unit_of_measurement"] == "%"
        assert entry.runtime_data.diagnostics()["application_bytes_sent"] == 0

        reader.feed_eof()
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == "unavailable"
        assert await hass.config_entries.async_unload(entry.entry_id)
        for _, writer in streams:
            writer.write.assert_not_called()
