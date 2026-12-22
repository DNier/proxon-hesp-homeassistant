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
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300 import WORDS


@pytest.mark.parametrize(
    ("f17", "delayed", "failure"),
    [
        (0, False, None),
        (1, False, None),
        (1, True, None),
        (1, False, (6, 25, 1)),
        (1, False, (4, 81, 1)),
        (1, False, (3, 0, 4)),
    ],
)
async def test_d04_on_block_plan(hass, monkeypatch, tmp_path, f17, delayed, failure):
    hass.config.config_dir = str(tmp_path)
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    words = {
        **WORDS,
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
            if calls[-1] == failure:
                raise TimeoutError
            return [words[fc, i] for i in range(addr, addr + count)]

        return service

    async def write(client, addr, word):
        assert opened == [client] and f17 == 1
        assert addr == 25 and word == 1
        calls.append((6, addr, word))
        words[3, addr] = word
        if calls[-1] == failure:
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
            c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
            c.CONF_T300_LEGIONELLA_CONTROL: False,
            c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        },
    )
    entry.add_to_hass(hass)
    try:
        flow = hass.config_entries.options
        form = await flow.async_init(entry.entry_id)
        selection = {c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_D04}
        await flow.async_configure(
            form["flow_id"], {c.CONF_T300_READ_STRATEGY: "individual"}
        )
        permission = await flow.async_configure(form["flow_id"], selection)
        assert permission["step_id"] == "t300_d04"
        refused = await flow.async_configure(form["flow_id"], {})
        assert refused["errors"] == {"base": "t300_d04_permission_required"}
        assert not calls and not opened
        result = await flow.async_configure(
            form["flow_id"], {c.CONF_T300_LEGIONELLA_CONTROL: True}
        )
        assert result["type"] == "create_entry" and not calls
        if failure and failure[0] != 6:
            assert not await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            assert entry.state is ConfigEntryState.SETUP_ERROR
            assert entry.options[c.CONF_T300_REFERENCE_STOPPED] is True
            assert not opened
            assert calls == [(4, 81, 1)] + ([] if failure[0] == 4 else [failure])
            return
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
        assert unit.acquisition.summary()["control_mode"] == "d04"
        assert unit.acquisition.summary()["read_strategy"] == c.T300_READ_ESPHOME_D04
        assert (
            unit.acquisition.recorder.records_since(0)["read_strategy"]
            == c.T300_READ_ESPHOME_D04
        )
        assert "modbus_write_enabled" not in unit.data
        assert unit.control_capabilities == {"legionella_config"}
        assert unit.unit.config.reference_control == "legionella_config"
        with pytest.raises(strict.StrictPortError, match="reference_d04_only"):
            await unit.unit.write_register_once(201, 30)
        with pytest.raises(strict.StrictPortError, match="reference_d04_only"):
            await unit.unit.write_register_once(25, 2)
        assert calls == [(4, 81, 1), *REFERENCE_RANGES]

        def entity(domain, key):
            return er.async_get(hass).async_get_entity_id(
                domain, c.DOMAIN, f"{entry.unique_id}_{key}"
            )

        sensor = entity("binary_sensor", "legionella_configured")
        switch = entity("switch", "legionella_config")

        def states():
            return [hass.states.get(key).state for key in (sensor, switch)]

        assert states() == ["off", "off"]
        calls.clear()

        async def turn_on():
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": switch}, blocking=True
            )

        if failure:
            # The peer applies D04, then the reply is lost. No usable readback.
            with pytest.raises(HomeAssistantError) as error:
                await turn_on()
            assert error.value.translation_key == "t300_register_pending"
            assert calls == [(4, 81, 1), (3, 39, 1), (3, 25, 1), (6, 25, 1)]
            assert words[3, 25] == 1
            assert states() == ["unavailable", "unavailable"]
            assert (
                float(hass.states.get(entity("sensor", "target_temperature")).state)
                == 49.5
            )
            assert unit.commands.write_guard.pending is not None
            return
        if f17:
            await turn_on()
            assert calls == [(4, 81, 1), (3, 39, 1), (3, 25, 1), (6, 25, 1), (3, 25, 1)]
            assert states() == ["on", "on"]
        else:
            with pytest.raises(ServiceValidationError) as error:
                await turn_on()
            assert error.value.translation_key == "t300_write_permission_missing"
            assert calls == [(4, 81, 1), (3, 39, 1)]
            assert states() == ["off", "off"]
        assert unit.commands.write_guard.pending is None
        calls.clear()
        await unit.async_refresh()
        assert calls == list(REFERENCE_RANGES)
        assert len(opened) == 1
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
    assert not opened
