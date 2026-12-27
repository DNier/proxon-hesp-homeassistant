"""HA with a synthetic serial peer, no gateway or device."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp import t300_strict_port as strict
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300 import WORDS


@pytest.mark.parametrize(
    ("f17", "delayed", "mismatch"),
    [(0, False, False), (1, False, False), (1, True, False), (1, False, True)],
)
async def test_menu_b_on_block_plan(
    hass, monkeypatch, tmp_path, f17, delayed, mismatch
):
    hass.config.config_dir = str(tmp_path)
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    words = {
        **WORDS,
        (3, 0): 500,
        (3, 3): 430,
        (3, 9): 10,
        (3, 10): 0,
        (3, 25): 0,
        (3, 39): f17,
        (4, 23): 2,
        (4, 59): 10,
        (4, 60): 1,
    }
    calls = []
    opened = []
    gateway_ready = not delayed

    async def connect(client):
        assert not opened
        if not gateway_ready:
            raise TimeoutError
        opened.append(client)

    async def disconnect(client):
        if client in opened:
            opened.remove(client)

    def read(fc):
        async def service(client, addr, count):
            assert opened == [client]
            calls.append((fc, addr, count))
            return [words[fc, i] for i in range(addr, addr + count)]

        return service

    async def write(client, addr, word):
        assert opened == [client] and f17 == 1
        assert addr == 0 and word == 501
        calls.append((6, addr, word))
        words[3, addr] = 499 if mismatch else word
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

    entry = MockConfigEntry(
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
            c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_TARGET,
            c.CONF_T300_LEGIONELLA_CONTROL: True,
            c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        },
    )
    entry.add_to_hass(hass)
    try:
        flow = hass.config_entries.options
        form = await flow.async_init(entry.entry_id)
        original = dict(entry.options)
        details = await flow.async_configure(form["flow_id"], {})
        assert details["step_id"] == "t300_read"
        result = await flow.async_configure(
            form["flow_id"], {c.CONF_T300_CONTROL_SETTINGS: ["target_temperature"]}
        )
        assert result["type"] == "create_entry" and not calls
        assert entry.options == original
        if delayed:
            assert not await hass.config_entries.async_setup(entry.entry_id)
            assert entry.state is ConfigEntryState.SETUP_RETRY
            assert not opened and not calls
            gateway_ready = True
            async_fire_time_changed(hass, datetime.now(UTC) + timedelta(seconds=30))
            await hass.async_block_till_done(wait_background_tasks=True)
            assert entry.state is ConfigEntryState.LOADED
        else:
            assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert calls == [(4, 81, 1), *REFERENCE_RANGES]
        unit = entry.runtime_data
        assert unit.acquisition.summary()["control_mode"] == "h0"
        assert (
            unit.acquisition.recorder.records_since(0)["read_strategy"]
            == c.T300_READ_ESPHOME_TARGET
        )
        assert "modbus_write_enabled" not in unit.data
        assert unit.control_capabilities == {"target_temperature"}
        assert unit.unit.config.reference_control == "target_temperature"

        def entity(domain, key):
            return er.async_get(hass).async_get_entity_id(
                domain, c.DOMAIN, f"{entry.unique_id}_{key}"
            )

        assert entity("switch", "legionella_config") is None
        sensor = entity("sensor", "target_temperature")
        number = entity("number", "target_temperature")
        assert sensor and number
        state = hass.states.get(number)
        assert [state.attributes[k] for k in ("min", "max", "step")] == [20, 55, 0.1]
        assert float(state.state) == float(hass.states.get(sensor).state) == 50
        calls.clear()

        async def change(value):
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": number, "value": value},
                blocking=True,
            )

        with pytest.raises(strict.StrictPortError, match="reference_menu_b_only"):
            await unit.unit.write_register_once(25, 1)
        with pytest.raises(strict.StrictPortError, match="reference_menu_b_only"):
            await unit.unit.write_register_once(0, 551, before_dispatch=lambda: None)
        assert not calls
        if mismatch:
            with pytest.raises(HomeAssistantError) as error:
                await change(50.1)
            assert error.value.translation_key == "t300_register_pending"
            assert calls == [(4, 81, 1), (3, 39, 1), (3, 0, 1), (6, 0, 501), (3, 0, 1)]
            assert hass.states.is_state(sensor, "unavailable")
            assert hass.states.is_state(number, "unavailable")
            diag = await async_get_config_entry_diagnostics(hass, entry)
            assert diag["values"]["target_temperature"] is None
            reference = diag["read_diagnostics"]["reference"]
            assert reference["last_complete_raw_words"]["3:0"] == 500
            assert hass.states.is_state(
                entity("binary_sensor", "legionella_configured"), "off"
            )
            pending = unit.commands.write_guard.pending
            assert pending is not None
            calls.clear()
            await unit.async_refresh()
            assert calls == list(REFERENCE_RANGES)
            assert float(hass.states.get(sensor).state) == 49.9
            assert hass.states.is_state(number, "unavailable")
            assert unit.commands.write_guard.pending == pending
            return
        if f17:
            words[3, 0] = 551
            with pytest.raises(ServiceValidationError):
                await change(50.1)
            assert calls == [(4, 81, 1), (3, 39, 1), (3, 0, 1)]
            assert unit.commands.write_guard.pending is None
            await unit.async_refresh()
            assert hass.states.is_state(number, "unavailable")
            assert float(hass.states.get(sensor).state) == 55.1
            words[3, 0] = 500
            await unit.async_refresh()
            calls.clear()
            await change(50.1)
            assert calls == [(4, 81, 1), (3, 39, 1), (3, 0, 1), (6, 0, 501), (3, 0, 1)]
            assert (
                float(hass.states.get(sensor).state)
                == float(hass.states.get(number).state)
                == 50.1
            )
            calls.clear()
            await change(50.1)
            assert calls == [(4, 81, 1), (3, 39, 1), (3, 0, 1)]
        else:
            with pytest.raises(ServiceValidationError) as error:
                await change(50.1)
            assert error.value.translation_key == "t300_write_permission_missing"
            assert calls == [(4, 81, 1), (3, 39, 1)]
            assert float(hass.states.get(number).state) == 50
        assert unit.commands.write_guard.pending is None
        calls.clear()
        await unit.async_refresh()
        assert calls == list(REFERENCE_RANGES)
        assert len(opened) == 1
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
    assert not opened
