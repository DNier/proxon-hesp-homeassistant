"""A registry rename must not let one source impersonate a second heater."""

import pytest
from homeassistant.helpers import entity_registry as er

from tests.test_rooms import ROOM, state, update_rooms
from tests.test_rooms import room_entry as room_entry

WATTS = {"unit_of_measurement": "W"}


async def test_duplicate_legacy_names_cannot_double_the_power(hass, room_entry):
    room = {**ROOM, "power_sensors": ["sensor.power", "sensor.power"]}
    await update_rooms(hass, room_entry, [room])
    hass.states.async_set("sensor.power", "6", WATTS)
    await hass.async_block_till_done()
    assert float(state(hass, "power").state) == 6
    assert state(hass, "heating").state == "off"


@pytest.mark.parametrize("reverse", [True, False])
async def test_two_meter_names_resolve_to_one_measurement(hass, room_entry, reverse):
    registry = er.async_get(hass)
    meter = registry.async_get_or_create("sensor", "test", "registered")
    names = [meter.entity_id, "sensor.second"]
    if reverse:
        names.reverse()
    room = {
        **ROOM,
        "power_sensors": names,
        "entity_refs": {meter.entity_id: meter.id},
    }
    await update_rooms(hass, room_entry, [room])
    hass.states.async_set(meter.entity_id, "6", WATTS)
    hass.states.async_set("sensor.second", "3", WATTS)
    await hass.async_block_till_done()
    assert float(state(hass, "power").state) == 9
    assert state(hass, "heating").state == "off"
    hass.states.async_remove("sensor.second")
    hass.states.async_remove(meter.entity_id)
    registry.async_update_entity(meter.entity_id, new_entity_id="sensor.second")
    hass.states.async_set("sensor.second", "6", WATTS)
    await hass.async_block_till_done()
    for reload_entry in (False, True):
        if reload_entry:
            assert await hass.config_entries.async_reload(room_entry.entry_id)
            await hass.async_block_till_done()
        assert state(hass, "power").state == "unknown"
        assert state(hass, "heating").state == "unknown"
        expected = ["sensor.second", None]
        assert state(hass, "power").attributes["sources"]["power_sensors"] == (
            expected[::-1] if reverse else expected
        )
    hass.states.async_set("sensor.second", "12", WATTS)
    await hass.async_block_till_done()
    assert state(hass, "power").state == "unknown"
    assert state(hass, "heating").state == "on"
    registry.async_update_entity("sensor.second", new_entity_id="sensor.third")
    hass.states.async_set("sensor.third", "7", WATTS)
    hass.states.async_set("sensor.second", "3", WATTS)
    await hass.async_block_till_done()
    assert float(state(hass, "power").state) == 10
    assert state(hass, "heating").state == "off"


async def test_renamed_sources_do_not_heat_another_room(hass, room_entry):
    registry = er.async_get(hass)
    switch = registry.async_get_or_create("switch", "test", "first")
    meter = registry.async_get_or_create("sensor", "test", "first")
    source = {
        **ROOM,
        "actuators": [switch.entity_id],
        "power_sensors": [meter.entity_id],
        "entity_refs": {item.entity_id: item.id for item in (switch, meter)},
    }
    second = {**ROOM, "id": "second", "name": "Second"}
    await update_rooms(hass, room_entry, [source, second])
    runtime = room_entry.runtime_data
    runtime.capture.start()
    for old, new in ((switch, "switch.heater"), (meter, "sensor.power")):
        registry.async_update_entity(old.entity_id, new_entity_id=new)
    hass.states.async_set("switch.heater", "on")
    hass.states.async_set("sensor.power", "80", WATTS)
    await hass.async_block_till_done()
    assert float(state(hass, "power").state) == 80
    assert state(hass, "actuator_on").state == "on"
    assert state(hass, "heating").state == "on"
    for key in ("power", "actuator_on", "heating"):
        assert state(hass, key, "second").state == "unknown"
    assert state(hass, "reachable", "second").state == "off"
    assert room_entry.runtime_data is runtime and runtime.capture.reason == "recording"
    # Move the registered pair away. A distinct measurement can now supply
    # the name-only room without reconfiguring either room.
    registry.async_update_entity("switch.heater", new_entity_id="switch.recovered")
    registry.async_update_entity("sensor.power", new_entity_id="sensor.recovered")
    hass.states.async_set("switch.recovered", "on")
    hass.states.async_set("sensor.recovered", "80", WATTS)
    hass.states.async_set("switch.heater", "off")
    hass.states.async_set("sensor.power", "2", WATTS)
    await hass.async_block_till_done()
    assert state(hass, "heating").state == "on"
    assert state(hass, "actuator_on", "second").state == "off"
    assert state(hass, "heating", "second").state == "off"
    assert float(state(hass, "power", "second").state) == 2
    assert room_entry.runtime_data is runtime and runtime.capture.reason == "recording"


async def test_shared_thermostat_stays_bound_through_a_disable(hass, room_entry):
    registry = er.async_get(hass)
    source = registry.async_get_or_create("climate", "test", "thermostat")
    first = {
        **ROOM,
        "thermostat": source.entity_id,
        "entity_refs": {source.entity_id: source.id},
    }
    second = {
        **first,
        "id": "second",
        "name": "Second",
        "actuators": ["switch.second"],
        "power_sensors": [],
    }
    await update_rooms(hass, room_entry, [first, second])
    for disabled in (None, er.RegistryEntryDisabler.USER, None):
        registry.async_update_entity(source.entity_id, disabled_by=disabled)
        await hass.async_block_till_done()
        for room in room_entry.subentries.values():
            assert room.data["entity_refs"] == {source.entity_id: source.id}
            live = state(hass, "heating", room.data["id"]).attributes["sources"]
            assert live["thermostat"] == (None if disabled else source.entity_id)


@pytest.mark.parametrize("registered", [True, False])
async def test_disabled_source_cannot_supply_a_cached_value(
    hass, room_entry, registered
):
    registry = er.async_get(hass)
    source = registry.async_get_or_create(
        "sensor", "test", "power", suggested_object_id="power"
    )
    assert source.entity_id == "sensor.power"
    if registered:
        await update_rooms(
            hass, room_entry, [{**ROOM, "entity_refs": {source.entity_id: source.id}}]
        )
    hass.states.async_set(source.entity_id, "50", WATTS)
    await hass.async_block_till_done()
    assert state(hass, "heating").state == "on"
    registry.async_update_entity(
        source.entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert state(hass, "power").state == "unknown"
    assert state(hass, "heating").state == "unknown"
    registry.async_update_entity(source.entity_id, disabled_by=None)
    hass.states.async_set(source.entity_id, "4", WATTS)
    await hass.async_block_till_done()
    assert float(state(hass, "power").state) == 4
    assert state(hass, "heating").state == "off"
