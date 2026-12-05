"""T300 field decoding, bounded read plan and coordinator availability offline."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed
from modbus_connection import ModbusError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300

# Synthetic values chosen for tests; not a device recording.
WORDS = {
    (4, 81): 38,
    (4, 13): 1440,
    (4, 14): 1460,
    (3, 0): 495,
    (4, 11): 1110,
    (4, 12): 1080,
    (4, 15): 1520,
    (4, 16): 1260,
    (4, 38): 37,
    (4, 24): 1,
    (4, 25): 0,
    (4, 26): 0,
    (4, 27): 1,
    (4, 28): 0,
    (3, 2): 1,
    (3, 1): 0,
    (3, 39): 1,
}


class FakeUnit:
    """Only expose reads, and make any accidental write an explicit failure."""

    def __init__(self):
        self.words = {identity: [word] for identity, word in WORDS.items()}
        self.calls = []
        self.active = self.max_active = 0

    def __getattr__(self, name):
        if name.startswith("write"):
            raise AssertionError("a T300 write method was requested")
        raise AttributeError(name)

    async def _read(self, function, address, count):
        assert count == 1
        self.calls.append((function, address, count))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0)
            reply = self.words[function, address]
            if isinstance(reply, BaseException):
                raise reply
            return reply
        finally:
            self.active -= 1

    async def read_input_registers(self, address, count):
        return await self._read(4, address, count)

    async def read_holding_registers(self, address, count):
        return await self._read(3, address, count)


@pytest.fixture
def coordinator(hass, monkeypatch):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    entry = MockConfigEntry(domain="proxon_hesp", data={"profile": "t300_v38_modbus"})
    entry.add_to_hass(hass)
    return t300.T300Coordinator(hass, entry, FakeUnit())


async def test_known_values_and_single_sequential_read_per_address(coordinator):
    data = await coordinator._async_update_data()
    assert data == {
        "software": "0038",
        "tank_bottom": 44.0,
        "tank_middle": 46.0,
        "target_temperature": 49.5,
        "temp_before_evaporator": 11.0,
        "temp_evaporator": 8.0,
        "temp_compressor": 52.0,
        "temp_suction": 26.0,
        "fan_percent": 37,
        "compressor_relay": True,
        "auxiliary_pump_relay": False,
        "heat_rod_relay": False,
        "fan_relay": True,
        "defrost_relay": False,
        "operation_enabled": True,
        "boost_configured": False,
        "modbus_write_enabled": True,
    }
    assert coordinator.unit.calls == [
        (4, 81, 1),
        (4, 13, 1),
        (4, 14, 1),
        (3, 0, 1),
        (4, 11, 1),
        (4, 12, 1),
        (4, 15, 1),
        (4, 16, 1),
        (4, 38, 1),
        (4, 24, 1),
        (4, 25, 1),
        (4, 26, 1),
        (4, 27, 1),
        (4, 28, 1),
        (3, 2, 1),
        (3, 1, 1),
        (3, 39, 1),
    ]
    assert len(set(coordinator.unit.calls)) == 17
    assert coordinator.unit.max_active == 1
    assert coordinator.update_interval.total_seconds() == 30
    for key in (
        "compressor_relay",
        "auxiliary_pump_relay",
        "heat_rod_relay",
        "fan_relay",
        "defrost_relay",
        "operation_enabled",
        "boost_configured",
        "modbus_write_enabled",
    ):
        assert type(data[key]) is bool


async def test_each_next_read_waits_one_tenth_second(coordinator, monkeypatch):
    gaps = []

    async def pause(seconds):
        gaps.append((len(coordinator.unit.calls), seconds))
        await asyncio.sleep(0)

    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0.1)
    monkeypatch.setattr(t300, "asyncio", SimpleNamespace(sleep=pause))
    await coordinator._async_update_data()
    assert gaps == [(count, 0.1) for count in range(1, 17)]


@pytest.mark.parametrize(
    "word,expected",
    [
        (500, -50.0),
        (1000, 0),
        (2600, 160.0),
        (499, None),
        (2601, None),
        (65534, None),
        (65535, None),
    ],
)
async def test_temperature_bounds_and_sentinels(coordinator, word, expected):
    coordinator.unit.words[4, 13] = [word]
    assert (await coordinator._async_update_data())["tank_bottom"] == expected


@pytest.mark.parametrize(
    "word,expected", [(50, 5.0), (800, 80.0), (49, None), (801, None), (65535, None)]
)
async def test_target_bounds(coordinator, word, expected):
    coordinator.unit.words[3, 0] = [word]
    assert (await coordinator._async_update_data())["target_temperature"] == expected


@pytest.mark.parametrize(
    "word,expected", [(0, 0), (100, 100), (101, None), (65535, None)]
)
async def test_fan_percent_bounds(coordinator, word, expected):
    coordinator.unit.words[4, 38] = [word]
    assert (await coordinator._async_update_data())["fan_percent"] == expected


@pytest.mark.parametrize(
    "word,expected", [(0, False), (1, True), (2, None), (65534, None), (65535, None)]
)
async def test_unknown_flag_is_not_coerced_to_true(coordinator, word, expected):
    coordinator.unit.words[3, 39] = [word]
    data = await coordinator._async_update_data()
    assert data["modbus_write_enabled"] is expected
    assert len(coordinator.unit.calls) == 17


@pytest.mark.parametrize(
    "response",
    [None, [], [38, 0], (38,), [True], [False], ["38"], [38.0], [-1], [65536]],
)
async def test_malformed_register_reply_fails_whole_poll(coordinator, response):
    coordinator.unit.words[4, 13] = response
    with pytest.raises(UpdateFailed, match="invalid_single_register_response"):
        await coordinator._async_update_data()
    assert coordinator.unit.calls == [(4, 81, 1), (4, 13, 1)]


@pytest.mark.parametrize("software", [0, 37, 39, 65534, 65535])
async def test_unsupported_software_stops_before_other_registers(coordinator, software):
    coordinator.unit.words[4, 81] = [software]
    with pytest.raises(UpdateFailed, match="unsupported_firmware"):
        await coordinator._async_update_data()
    assert coordinator.unit.calls == [(4, 81, 1)]


@pytest.mark.parametrize(
    "error", [OSError("transport"), TimeoutError(), ModbusError("native Modbus error")]
)
async def test_communication_failure_is_unavailable_without_partial_commit(
    coordinator, error
):
    await coordinator.async_refresh()
    original = coordinator.data.copy()
    assert coordinator.last_update_success
    coordinator.unit.calls.clear()
    coordinator.unit.words[4, 13] = [1500]
    coordinator.unit.words[4, 12] = error
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.data == original
    assert coordinator.unit.calls[-1] == (4, 12, 1)
    assert len(coordinator.unit.calls) == 6
    coordinator.unit.words[4, 12] = [1080]
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data["tank_bottom"] == 50.0


async def test_invalid_candidate_does_not_invalidate_other_fresh_values(coordinator):
    coordinator.unit.words[4, 38] = [102]
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data["fan_percent"] is None
    assert coordinator.data["tank_middle"] == 46.0


async def test_cancellation_is_propagated_without_more_reads(coordinator):
    coordinator.unit.words[4, 13] = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await coordinator._async_update_data()
    assert coordinator.unit.calls == [(4, 81, 1), (4, 13, 1)]
