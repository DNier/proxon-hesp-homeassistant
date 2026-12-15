"""One HA entry and a synthetic SDK client. No gateway or hardware access."""

from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp import t300_strict_port as strict
from custom_components.proxon_hesp.t300_commands import WritePolicy
from custom_components.proxon_hesp.t300_connection import MENU_B_0038
from custom_components.proxon_hesp.t300_control_setup import (
    ControlSetupError,
    async_prepare_control_owner,
)
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_t300 import WORDS
from tests.test_t300_read_recovery import Clock


@pytest.fixture
def entry(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    item = MockConfigEntry(
        domain=c.DOMAIN,
        title="Synthetic T300",
        unique_id="synthetic-t300",
        data={
            c.CONF_PROFILE: c.PROFILE_T300,
            "host": "synthetic.invalid",
            "port": 4196,
            "unit_id": 20,
        },
        options={
            c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_COMBINED,
            c.CONF_T300_LEGIONELLA_CONTROL: False,
            c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        },
    )
    item.add_to_hass(hass)
    return item


async def test_combined_requires_exact_policy_and_explicit_selection(hass, entry):
    capabilities = frozenset(SETTINGS)
    for allowed in (
        capabilities - {"operation_enabled"},
        capabilities | {"clock_minute_qualification"},
    ):
        with pytest.raises(ControlSetupError, match="invalid_t300_control_policy"):
            await async_prepare_control_owner(
                hass, entry, WritePolicy(True, allowed, MENU_B_0038)
            )
    for strategy in (c.T300_READ_STANDARD, c.T300_READ_ESPHOME_REFERENCE):
        hass.config_entries.async_update_entry(
            entry, options={c.CONF_T300_READ_STRATEGY: strategy}
        )
        with pytest.raises(ControlSetupError, match="opt_in_required"):
            await async_prepare_control_owner(
                hass, entry, WritePolicy(True, frozenset({"boost_configured"}))
            )
    assert c.CONF_T300_CONTROL_GUARD_CREATED not in entry.options


@pytest.fixture
async def peer(hass, entry, monkeypatch):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    state = SimpleNamespace(calls=[], silent=False, lose_echo=False)
    opened = []
    words = {
        **WORDS,
        (3, 3): 430,
        (3, 9): 10,
        (3, 10): 0,
        (3, 25): 0,
        (4, 23): 2,
        (4, 59): 100,
        (4, 60): 20,
    }

    async def connect(client):
        assert not opened
        opened.append(client)

    async def disconnect(client):
        opened.remove(client)

    def read(fc):
        async def service(client, addr, count):
            assert opened == [client]
            state.calls.append((fc, addr, count))
            if state.silent:
                raise TimeoutError
            return [words[fc, i] for i in range(addr, addr + count)]

        return service

    async def write(client, addr, word):
        assert opened == [client]
        state.calls.append((6, addr, word))
        words[3, addr] = word
        if state.lose_echo:
            raise TimeoutError
        return word

    for name, value in {
        "connect": connect,
        "disconnect": disconnect,
        "connected": property(lambda client: client in opened),
        "read_input_registers": read(4),
        "read_holding_registers": read(3),
        "write_single_register": write,
    }.items():
        monkeypatch.setattr(strict.AsyncModbusClient, name, value)

    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert state.calls == [(4, 81, 1), *REFERENCE_RANGES]
        state.calls.clear()
        yield state
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        assert not opened


async def test_combined_transport_rejects_unscoped_writes_and_single_reads(entry, peer):
    port = entry.runtime_data.unit
    assert port.runtime_proof["write_registers"] == [0, 1, 2, 3, 9, 10, 25]
    for addr, value in (
        (201, 15),
        (39, 1),
        (0, 551),
        (1, 2),
        (2, 2),
        (3, 199),
        (3, 701),
        (9, 0),
        (10, 2),
        (25, 2),
    ):
        with pytest.raises(strict.StrictPortError, match="reference_combined_only"):
            await port.write_register_once(addr, value, before_dispatch=lambda: None)
    with pytest.raises(strict.StrictPortError, match="reference_combined_only"):
        await port.write_register_once(25, 1)
    with pytest.raises(strict.StrictPortError, match="reference_read_not_allowed"):
        await port.read_holding_registers(0, 1)
    assert not peer.calls


async def _recover(runtime, peer, monkeypatch):
    owner = runtime.control_owner
    clock = Clock()
    monkeypatch.setattr(runtime._read_recovery, "_clock", clock)
    peer.calls.clear()
    peer.silent = True
    for expected in [30, 60, 120, 240, 300, 300]:
        await runtime.async_refresh()
        assert runtime.reference_retry_pending and not runtime.reference_stopped
        delay = runtime.last_exception.retry_after
        assert delay == expected
        clock.advance(delay)
    assert not any(fc == 6 for fc, *_ in peer.calls)
    peer.silent = False
    peer.calls.clear()
    await runtime.async_refresh()
    assert runtime.last_update_success and not runtime.reference_retry_pending
    assert runtime.control_owner is owner
    assert peer.calls == list(REFERENCE_RANGES)


async def test_seven_ha_controls_share_one_owner_after_timeout_recovery(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    assert runtime.control_capabilities == SETTINGS.keys()
    owner = runtime.control_owner
    assert owner.port is runtime.unit and owner.policy.temperature_range == MENU_B_0038
    await _recover(runtime, peer, monkeypatch)
    assert owner.port.generation == 7
    registry = er.async_get(hass)
    for key, raw in (
        ("target_temperature", 501),
        ("boost_configured", 1),
        ("operation_enabled", 0),
        ("heat_rod_target", 431),
        ("heat_rod_target", 430),
        ("display_standby", 12),
        ("pv_priority_configured", 1),
        ("legionella_config", 1),
    ):
        setting = SETTINGS[key]
        domain = "switch" if setting.kind == "flag" else "number"
        suffix = "" if setting.address in {0, 25} else "_control"
        entity_id = registry.async_get_entity_id(
            domain, c.DOMAIN, f"{entry.unique_id}_{key}{suffix}"
        )
        assert entity_id and hass.states.get(entity_id).state != "unavailable"
        data = {"entity_id": entity_id}
        if domain == "switch":
            service = "turn_on" if raw else "turn_off"
        else:
            service = "set_value"
            data["value"] = setting.decode(raw)
        peer.calls.clear()
        await hass.services.async_call(domain, service, data, blocking=True)
        block = (3, *setting.block)
        assert peer.calls == [
            (4, 81, 1),
            (3, 39, 1),
            block,
            (6, setting.address, raw),
            block,
        ]
        assert owner.guard.pending is None
        assert runtime.data[setting.data_key] == setting.decode(raw)


async def test_lost_echo_reconnects_read_only_without_resolving_or_replaying(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    entity_id = er.async_get(hass).async_get_entity_id(
        "switch", c.DOMAIN, f"{entry.unique_id}_pv_priority_configured_control"
    )
    peer.lose_echo = True
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entity_id}, blocking=True
        )
    assert error.value.translation_key == "t300_register_pending"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2), (6, 10, 1)]
    pending = runtime.control_owner.guard.pending
    assert pending is not None
    await _recover(runtime, peer, monkeypatch)
    assert runtime.data["pv_priority_configured"] is True
    assert runtime.control_owner.guard.pending == pending
    assert hass.states.is_state(entity_id, "unavailable")


async def test_combined_recording_resumes_without_allowing_a_command(
    entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    await runtime.acquisition.start(3600, [])
    try:
        await _recover(runtime, peer, monkeypatch)
        assert runtime.acquisition.recording
        peer.calls.clear()
        with pytest.raises(t300.CommandRejected):
            await runtime.async_set_setting("boost_configured", True)
        assert not peer.calls
    finally:
        await runtime.acquisition.stop()
