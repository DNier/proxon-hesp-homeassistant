"""Exercise upgrades on a disposable native HA registry and Recorder database.

Uses only the checked-out sources, an immutable local baseline and simulated
loopback peers. No existing HA configuration or device address is accepted.
"""

import argparse
import asyncio
import hashlib
import io
import json
import shutil
import sqlite3
import struct
import subprocess
import sys
import tarfile
import tempfile
from contextlib import AsyncExitStack, closing
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
DOMAIN = "proxon_hesp"
LOCAL = "127.0.0.1"
BASE = "1a8d7fb6f5aa0524f7d87c9b63bfebcbc2d3ab59"  # v0.18.1
EARLIER = "959952d4a1ca54e92f5b0e629086468aea4db2dc"  # v0.17.6
POLL = [
    (3, 0, 4),
    (3, 9, 2),
    (3, 25, 1),
    (4, 11, 6),
    (4, 23, 6),
    (4, 38, 1),
    (4, 59, 2),
]
START = [(4, 81, 1), *POLL]
# Exercise each little-endian bit separately before sending a combined word.
BIT_ID = "binary_sensor.panel_observation"
RAW_STATUS = {
    "before": ("1a110080", {"bit_8": "on", "bit_9": "off", "bit_28": "off"}),
    "upgrade": ("1a100090", {"bit_8": "off", "bit_9": "off", "bit_28": "on"}),
    "rollback": ("1a120080", {"bit_8": "off", "bit_9": "on", "bit_28": "off"}),
    "return": ("1a130090", {"bit_8": "on", "bit_9": "on", "bit_28": "on"}),
    "restart": ("1a100080", {"bit_8": "off", "bit_9": "off", "bit_28": "off"}),
}
ROOM = {
    "id": "zone-one",
    "name": "Heating room",
    "actuators": ["switch.heater"],
    "power_sensors": ["sensor.power"],
    "threshold": 10.0,
    "max_age": 300,
}


def _entry(ce, name, data, options):
    return ce.ConfigEntry(
        data=data,
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        minor_version=1,
        options=options,
        source="user",
        subentries_data=(),
        title=name,
        unique_id=name,
        version=1,
    )


async def _limit_permissions(entries, tank, c, *, revoke=False):
    """Use HA's real options flow. A narrower opt-in must survive the round trip."""
    form = await entries.options.async_init(tank.entry_id)
    flow = form["flow_id"]
    menu = await entries.options.async_configure(
        flow, {c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE}
    )
    assert menu["step_id"] == "t300_read"
    confirm = await entries.options.async_configure(
        flow,
        {
            c.CONF_T300_CONTROL_SETTINGS: [] if revoke else ["boost_configured"],
            c.CONF_T300_REFERENCE_RECOVERY: True,
        },
    )
    assert confirm["step_id"] == "t300_controls"
    result = await entries.options.async_configure(flow, {"confirm": True})
    assert result["type"] == "create_entry"


async def _record(hass, panel, tank, basic):
    """Retain a manual marker, an interrupted event and a closed T300 poll."""
    from custom_components.proxon_hesp.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    rt = panel.runtime_data
    stream = rt.event_capture
    data = b"".join(row[1] for row in stream.ring)
    assert data
    rt.capture.start()
    rt._capture_data(data)
    rt.capture.mark_observation("Panel", "Comfort")
    rt.capture.stop()
    # Keep an interruption visible, including after the retained event is exported.
    stream.trigger_diagnostic("Simulated interruption")
    stream.disconnect()
    rt._capture_data(data)
    diag = await async_get_config_entry_diagnostics(hass, panel)
    await hass.async_add_executor_job(
        Path(hass.config.path("panel.json")).write_text, json.dumps({"data": diag})
    )
    runtime = tank.runtime_data
    await runtime.acquisition.start(60, [])
    await runtime.async_refresh()
    await runtime.acquisition.stop()
    if basic:
        return
    # Simulate the durable intent before any device write. No command is issued.
    await runtime.reference_guard.arm(
        {
            "capability": "legionella_config",
            "address": 25,
            "before_raw": 0,
            "requested_raw": 1,
            "source_id": "synthetic-test-source",
        }
    )


def _snapshot(panel, tank, registry, devices):
    """Track stable HA identities, assignments and user choices across processes."""

    def entity(key):
        value = registry.async_get_entity_id("sensor", DOMAIN, key)
        assert value, key
        return value

    (room,) = panel.subentries.values()
    assert len(devices.devices) == 3
    assert any(item.area_id for item in devices.devices)
    assert any(
        item.config_subentry_id == room.subentry_id
        for item in registry.entities.values()
    )
    return {
        "config": [
            (
                e.entry_id,
                e.unique_id,
                e.version,
                e.minor_version,
                dict(e.data),
                e.disabled_by,
            )
            for e in (panel, tank)
        ],
        "room": [room.subentry_id, room.unique_id, room.title, dict(room.data)],
        "panel_options": dict(panel.options),
        "pending": getattr(tank.runtime_data.reference_guard, "pending", None),
        "history": {
            "p2": entity("panel_counter_02d4"),
            "fan": entity("panel_fan_level"),
            "t300": entity("tank_tank_middle"),
            "bottom": entity("tank_tank_bottom"),
        },
        **_registry_snapshot(registry, devices),
    }


def _registry_snapshot(registry, devices):
    return {
        "entities": {
            e.entity_id: [
                e.id,
                e.unique_id,
                e.config_entry_id,
                e.config_subentry_id,
                e.device_id,
                e.area_id,
                e.disabled_by,
                e.name,
            ]
            for e in registry.entities.values()
            if e.platform == DOMAIN
        },
        "devices": {
            d.id: [sorted(d.identifiers), d.area_id, d.name_by_user, d.disabled_by]
            for d in devices.devices
        },
    }


def _check_pending(runtime):
    guard = runtime.reference_guard
    assert guard.ready and guard.pending is not None
    if runtime.control_capabilities:
        assert runtime.commands.write_guard is guard
        assert runtime.commands.inhibited
    else:
        assert runtime.control_owner is None and runtime.unit.reference_read_only


async def _check_panel_journals(panel, stage, basic):
    """Only take resolved P2 journals through a version without interlocks."""
    rt = panel.runtime_data
    bde = rt._bde_session.journal
    clock = rt.clock.journal
    assert not bde.error and not clock.error
    target = datetime(2026, 1, 1, 12, 30, tzinfo=UTC)
    if stage == "upgrade":
        assert bde.record is None and clock.record is None
        # Model attempts cancelled before transmission, without any service calls.
        await clock.reserve(panel, target, "manual")
        await clock.finish("aborted")
        if not basic:
            await bde.reserve(panel, "eco_level", 2, 3)
            await bde.finish("aborted", None)
        assert not bde.blocked and not clock.blocked
        return
    if stage == "return":
        # Verify the original records were loaded before simulating a crash.
        assert not bde.blocked and not clock.blocked
        assert clock.record.status == "aborted"
        if basic:
            await clock.reserve(panel, target, "manual")
        else:
            assert bde.record.status == "aborted" and bde.record.key == "eco_level"
            await bde.reserve(panel, "eco_level", 2, 3)
    if basic:
        assert bde.record is None and clock.blocked
    else:
        assert rt._bde_session.blocked and bde.record.key == "eco_level"
        assert not clock.blocked and clock.record.status == "aborted"


async def _check_permissions(hass, panel, tank, stage, c, basic):
    from custom_components.proxon_hesp.t300_settings import SETTINGS

    runtime = tank.runtime_data
    assert not runtime.acquisition.recording
    assert runtime.data["software"] == "0038"
    rt = panel.runtime_data
    assert rt.clock_bytes_attempted == rt.application_bytes_sent == 0
    assert not panel.options.get("bde_control_mode")
    assert not panel.options.get("auto_clock_sync")
    assert not panel.options.get("reconnect_clock_sync")
    if stage == "before":
        await _record(hass, panel, tank, basic)
    elif stage != "rollback":
        await _check_panel_journals(panel, stage, basic)
    if basic:
        assert not runtime.control_capabilities and runtime.control_owner is None
        assert tank.options == {c.CONF_T300_READ_STRATEGY: c.T300_READ_STANDARD}
        assert not getattr(rt, "bde_permissions", ())
        return
    _check_pending(runtime)
    assert runtime.reference_recovery_enabled
    assert len(SETTINGS) == 7
    if stage in ("before", "upgrade"):
        assert runtime.control_capabilities == set(SETTINGS)
    if stage == "upgrade":
        await _limit_permissions(hass.config_entries, tank, c)
        await hass.async_block_till_done()
        assert tank.runtime_data is not runtime
        runtime = tank.runtime_data
        _check_pending(runtime)
        assert runtime.reference_recovery_enabled
    if stage != "before":
        assert tank.options["t300_control_settings"] == ["boost_configured"]
        assert tank.options[c.CONF_T300_READ_STRATEGY] == c.T300_READ_ESPHOME_REFERENCE
        assert tank.options[c.CONF_T300_CLOCK_MINUTE_QUALIFICATION] is False
        assert tank.options[c.CONF_T300_REFERENCE_RECOVERY] is True
        assert runtime.control_capabilities == (
            set() if stage == "rollback" else {"boost_configured"}
        )
    assert tank.options["unrelated_option"] == "retained"
    assert not runtime.acquisition.recording
    assert rt.bde_permissions == {"eco_level", "boost"}


async def _single_panel(hass, panel, stage, ports, c, state):
    """Grant only BOOST, then move to a second simulated gateway."""
    entries = hass.config_entries
    if stage in ("before", "fresh"):
        assert not panel.runtime_data.bde_permissions
        form = await entries.options.async_init(panel.entry_id)
        flow = form["flow_id"]
        permissions = await entries.options.async_configure(
            flow,
            {
                c.CONF_CAPTURE_DURATION: 600,
                c.CONF_P2_REFERENCE_DISPLAY: True,
                "configure_bde_controls": True,
            },
        )
        assert permissions["step_id"] == "bde_controls"
        result = await entries.options.async_configure(
            flow, {c.BDE_CONTROL_OPTIONS["boost"]: True}
        )
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
    runtime = panel.runtime_data
    assert runtime.application_bytes_sent == runtime.clock_bytes_attempted == 0
    if stage != "restart":
        assert runtime.bde_permissions == {"boost"}
        assert runtime.port == ports[0]
        assert float(state("temperature_supply")) == 21
        assert float(state("temperature_fresh")) == 0
        assert state(c.BDE_CONTROL_OPTIONS["boost"], "switch") == "off"
        if stage == "before":
            return
        runtime.capture.start()
        runtime.capture.mark_observation("Panel", "Before move")
        move = {**panel.data, "port": ports[1], "name": panel.title}
        changed = await entries.flow.async_init(
            DOMAIN,
            context={"source": "reconfigure", "entry_id": panel.entry_id},
            data=move,
        )
        assert changed["errors"] == {"base": "p2_capture_active"}
        runtime.capture.stop()
        fid = changed["flow_id"]
        review = await entries.flow.async_configure(fid, move)
        assert review["step_id"] == "p2_capture_backup"
        assert panel.runtime_data is runtime and runtime.capture.observations
        changed = await entries.flow.async_configure(fid, {"saved": True})
        assert (
            changed["type"] == "abort" and changed["reason"] == "reconfigure_successful"
        )
        await hass.async_block_till_done()
        assert runtime is not panel.runtime_data and not runtime.bde_permissions
        assert not panel.runtime_data.capture.observations
    assert not panel.options.get(c.CONF_P2_REFERENCE_DISPLAY)
    assert not any(key in panel.options for key in c.BDE_CONTROL_OPTIONS.values())
    assert not panel.runtime_data.bde_permissions
    assert panel.runtime_data.port == ports[1]
    assert float(state("temperature_supply")) == 22
    assert state("temperature_fresh") == "unavailable"
    assert state(c.BDE_CONTROL_OPTIONS["boost"], "switch") in (None, "unavailable")


async def _single_tank(hass, tank, stage, c, state):
    """Basic reads on installation, explicit grant and revocation on this version."""
    assert not tank.runtime_data.control_capabilities
    assert tank.runtime_data.control_owner is None
    if stage == "restart":
        assert state("tank_bottom") == "unavailable"
    else:
        assert float(state("tank_bottom")) == 44
    if stage == "before":
        return
    if stage != "restart":
        for revoke in (False, True):
            old = tank.runtime_data
            await _limit_permissions(hass.config_entries, tank, c, revoke=revoke)
            await hass.async_block_till_done()
            assert tank.runtime_data is not old
            expected = set() if revoke else {"boost_configured"}
            assert tank.runtime_data.control_capabilities == expected
            if not revoke:
                assert state("boost_configured_control", "switch") == "off"
    assert tank.options[c.CONF_T300_CONTROL_SETTINGS] == []
    assert tank.runtime_data.control_owner is None
    assert tank.runtime_data.unit.reference_read_only
    assert state("boost_configured_control", "switch") in (None, "unavailable")
    assert state("boost_configured", "binary_sensor") == "off"


async def _install_device(entries, profile, port, name):
    form = await entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await entries.flow.async_configure(
        form["flow_id"],
        {"host": LOCAL, "port": port, "name": name, "profile": profile, "unit_id": 20},
    )
    assert result["type"] == "create_entry", result.get("errors")


async def _fresh_pair(hass, stage, ports, ce, c, registry, devices):
    """Two fresh entries with the same title but independent data and rights."""
    entries = hass.config_entries
    if stage == "fresh":
        assert not entries.async_entries(DOMAIN)
        await _install_device(entries, c.PROFILE, ports[0], "PROXON")
        await _install_device(entries, c.PROFILE_T300, ports[1], "PROXON")
    saved = entries.async_entries(DOMAIN)
    assert len(saved) == 2
    by_profile = {e.data["profile"]: e for e in saved}
    panel, tank = by_profile[c.PROFILE], by_profile[c.PROFILE_T300]
    for entry in saved:
        if entry.state is ce.ConfigEntryState.NOT_LOADED:
            assert await entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if stage == "fresh":
        assert not panel.runtime_data.bde_permissions
        assert not tank.runtime_data.control_capabilities
        await _limit_permissions(entries, tank, c)
        await hass.async_block_till_done()
    assert all(e.state is ce.ConfigEntryState.LOADED for e in saved)
    assert tank.runtime_data.control_capabilities == {"boost_configured"}
    assert not panel.runtime_data.bde_permissions and not panel.options
    assert panel.unique_id != tank.unique_id
    assert len(devices.devices) == 2
    owners = {item.id: item.config_entry_id for item in devices.devices}
    assert set(owners.values()) == {panel.entry_id, tank.entry_id}
    for row in registry.entities.values():
        if row.platform == DOMAIN:
            assert owners[row.device_id] == row.config_entry_id

    def sensor(entry, key):
        identifier = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.unique_id}_{key}"
        )
        assert (
            identifier
            and registry.async_get(identifier).config_entry_id == entry.entry_id
        )
        return identifier

    # Both profiles use this internal key. A name match must not mix them.
    assert float(hass.states.get(sensor(panel, "target_temperature")).state) == 21
    assert float(hass.states.get(sensor(tank, "target_temperature")).state) == 49.5
    return {
        "config": [[e.entry_id, e.unique_id, e.data["port"]] for e in (panel, tank)],
        "history": {
            "p2": sensor(panel, "counter_02d4"),
            "t300": sensor(tank, "tank_middle"),
        },
        **_registry_snapshot(registry, devices),
    }


async def _single_device(hass, stage, device, ports, ce, c, registry, devices):
    """Use the real HA flow in an empty installation, never a second entry."""
    entries = hass.config_entries
    panel = device == "p2"
    if stage in ("before", "fresh"):
        assert not entries.async_entries(DOMAIN)
        await _install_device(
            entries, c.PROFILE if panel else c.PROFILE_T300, ports[0], device
        )
    (entry,) = entries.async_entries(DOMAIN)
    if entry.state is ce.ConfigEntryState.NOT_LOADED:
        assert await entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ce.ConfigEntryState.LOADED

    def state(key, domain="sensor"):
        entity = registry.async_get_entity_id(
            domain, DOMAIN, f"{entry.unique_id}_{key}"
        )
        current = hass.states.get(entity) if entity else None
        return current.state if current else None

    if panel:
        await _single_panel(hass, entry, stage, ports, c, state)
    else:
        await _single_tank(hass, entry, stage, c, state)
    assert entry.state is ce.ConfigEntryState.LOADED
    (only,) = devices.devices
    assert only.config_entry_id == entry.entry_id
    for row in registry.entities.values():
        if row.platform == DOMAIN:
            assert row.device_id == only.id and row.config_entry_id == entry.entry_id
    key = "counter_02d4" if panel else "tank_middle"
    sensor = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.unique_id}_{key}")
    assert sensor and hass.states.get(sensor).state not in ("unknown", "unavailable")
    return {
        "config": [entry.entry_id, entry.unique_id, entry.data["profile"]],
        "history": {device: sensor},
        **_registry_snapshot(registry, devices),
    }


async def _observe_status(hass):
    """Run the same local-only HA automation using the user's original ID."""
    from homeassistant import setup
    from homeassistant.core import callback

    events = []

    @callback
    def observe(event):
        events.append(event.data["reading"])

    hass.bus.async_listen("observed_panel_bit", observe)
    rule = {
        "id": "panel_observation",
        "alias": "Observe panel status",
        "triggers": [{"trigger": "state", "entity_id": BIT_ID, "to": ["on", "off"]}],
        "actions": [
            {
                "event": "observed_panel_bit",
                "event_data": {"reading": "{{ trigger.to_state.state }}"},
            }
        ],
    }
    assert await setup.async_setup_component(hass, "automation", {"automation": [rule]})
    await hass.async_block_till_done()
    return events


def _check_raw_status(hass, registry, stage, events):
    raw, states = RAW_STATUS[stage]
    ids = {}
    for bit in (8, 9, 28):
        entity = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"panel_experimental_0208_bit_{bit}"
        )
        current = hass.states.get(entity)
        assert current.state == states[f"bit_{bit}"], (entity, current)
        assert current.attributes["bit"] == bit
        assert current.attributes["payload_hex"] == raw
        assert current.attributes["interpretation"] == "unconfirmed"
        assert "device_class" not in current.attributes
        ids[f"bit_{bit}"] = entity
    assert ids["bit_28"] == BIT_ID and registry.async_get(BIT_ID).name == "Panel bit"
    assert events == [states["bit_28"]], events
    return ids


async def _room_installation(hass, stage, ports, ce, c, registry, devices):
    """Keep distinct room bindings with no panel grants and full tank controls."""
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.service import async_get_all_descriptions

    from custom_components.proxon_hesp.t300_settings import SETTINGS

    entries = hass.config_entries
    events = await _observe_status(hass)
    for number in range(4):
        hass.states.async_set(f"switch.heater_{number}", "on")
        hass.states.async_set(
            f"sensor.power_{number}", str(number + 9), {"unit_of_measurement": "W"}
        )
    if stage == "before":
        rooms = [
            dict(
                ROOM,
                id=f"zone-{i}",
                name=f"Zone {i}",
                area=ar.async_get(hass).async_create(f"Zone {i}").id,
                actuators=[f"switch.heater_{i}"],
                power_sensors=[f"sensor.power_{i}"],
            )
            for i in range(4)
        ]
        panel = _entry(
            ce,
            "panel",
            {"host": LOCAL, "port": ports[0], "profile": c.PROFILE},
            {
                "rooms": rooms,
                c.CONF_EVENT_CAPTURE: True,
                c.CONF_P2_REFERENCE_DISPLAY: True,
                c.CONF_CAPTURE_DURATION: 600,
            },
        )
        tank = _entry(
            ce,
            "tank",
            {"host": LOCAL, "port": ports[1], "profile": c.PROFILE_T300, "unit_id": 20},
            {c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_COMBINED},
        )
        for entry in (panel, tank):
            await entries.async_add(entry)
        await hass.async_block_till_done()
        # Explicit user choices on the original release, never on a new sensor.
        disabled = {
            "device_datetime",
            "raw_051e",
            "raw_00ee",
            "raw_0168",
            "raw_01f5",
            "raw_0105",
            "raw_0206",
            "raw_0519",
            "raw_0123",
            "raw_020f",
            "raw_051d",
        }
        for row in list(registry.entities.values()):
            if row.platform != DOMAIN:
                continue
            owner = (
                er.RegistryEntryDisabler.USER
                if row.translation_key in disabled
                else None
            )
            if owner != row.disabled_by:
                registry.async_update_entity(row.entity_id, disabled_by=owner)
            if row.translation_key == "experimental_0208_bit_28":
                registry.async_update_entity(
                    row.entity_id, new_entity_id=BIT_ID, name="Panel bit"
                )
        for entry in (panel, tank):
            assert await entries.async_reload(entry.entry_id)
    else:
        saved = {e.unique_id: e for e in entries.async_entries(DOMAIN)}
        panel, tank = saved["panel"], saved["tank"]
        for entry in (panel, tank):
            if entry.state is ce.ConfigEntryState.NOT_LOADED:
                assert await entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert all(e.state == ce.ConfigEntryState.LOADED for e in (panel, tank))
    rt = panel.runtime_data
    assert not rt.bde_permissions
    assert rt.clock_bytes_attempted == rt.application_bytes_sent == 0
    assert tank.runtime_data.control_capabilities == set(SETTINGS)
    assert len(SETTINGS) == 7 and len(panel.subentries) == 4
    if stage not in ("before", "rollback"):
        from custom_components.proxon_hesp.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        export = await async_get_config_entry_diagnostics(hass, tank)
        key = "counter_59_60_seconds"
        assert key not in export["values"]
        assert export["read_diagnostics"]["reference"][key] == 144100
    assert len(devices.devices) == 6
    active = []
    for row in registry.entities.values():
        if row.platform != DOMAIN or row.disabled:
            continue
        state = hass.states.get(row.entity_id)
        assert state is not None and not state.attributes.get("restored"), row.entity_id
        active.append(row.entity_id)
    # All previously enabled controls must still be provided. Any additions
    # (including automatic clock correction) must stay disabled by default.
    assert len(active) == 118
    actions = (await async_get_all_descriptions(hass))[DOMAIN]
    assert actions.keys() == hass.services.async_services()[DOMAIN].keys()
    assert all(action["fields"] for action in actions.values())
    assert not any(
        row.domain == "datetime" and row.platform == DOMAIN
        for row in registry.entities.values()
    )
    for room in panel.subentries.values():
        rows = [
            e
            for e in registry.entities.values()
            if e.config_subentry_id == room.subentry_id
        ]
        assert len(rows) == 4 and len({e.device_id for e in rows}) == 1
        assert devices.async_get(rows[0].device_id).area_id == room.data["area"]
        power = next(e for e in rows if e.translation_key == "room_power")
        assert float(hass.states.get(power.entity_id).state) == 9 + int(
            room.unique_id[-1]
        )
    return {
        "config": [
            [
                e.entry_id,
                e.unique_id,
                e.version,
                e.minor_version,
                dict(e.data),
                e.disabled_by,
            ]
            for e in (panel, tank)
        ],
        "panel_options": dict(panel.options),
        "tank_options": dict(tank.options),
        "actions": actions,
        "rooms": {
            s.subentry_id: [s.unique_id, s.title, dict(s.data)]
            for s in panel.subentries.values()
        },
        "history": _check_raw_status(hass, registry, stage, events)
        | {
            key: registry.async_get_entity_id("sensor", DOMAIN, unique)
            for key, unique in (
                ("p2", "panel_counter_02d4"),
                ("t300", "tank_tank_middle"),
                ("fan", "panel_fan_level"),
            )
        },
        **_registry_snapshot(registry, devices),
    }


async def exercise(root, stage, ports, basic, device=None, *, scenario=None):
    """Run in a fresh interpreter, with no loaded integration from another step."""

    def guard(event, args):
        if event == "socket.connect" and args[1] not in [(LOCAL, p) for p in ports]:
            raise AssertionError("Blocked a non-simulator endpoint")
        if event == "socket.bind" or event == "socket.getaddrinfo" and args[0] != LOCAL:
            raise AssertionError("Unexpected bind or name resolution")

    sys.addaudithook(guard)
    from homeassistant import bootstrap, loader, setup
    from homeassistant import config_entries as ce
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.recorder import async_initialize_recorder, get_instance

    sys.path.insert(0, str(root))
    hass = HomeAssistant(str(root))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = ce.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    assert await bootstrap.async_load_base_functionality(hass)
    from custom_components.proxon_hesp import const as c

    assert Path(c.__file__).is_relative_to(root)
    assert hasattr(c, "CONF_T300_CONTROL_SETTINGS") == (
        stage not in ("before", "rollback")
    )

    entries = hass.config_entries
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    areas = ar.async_get(hass)
    try:
        async_initialize_recorder(hass)
        assert await setup.async_setup_component(
            hass, "recorder", {"recorder": {"auto_purge": False, "commit_interval": 0}}
        )
        await hass.async_start()
        if scenario is not None:
            await scenario(hass, registry, ce, c)
            await get_instance(hass).async_block_till_done()
            return
        if device:
            if device == "rooms":
                result = await _room_installation(
                    hass, stage, ports, ce, c, registry, devices
                )
            elif device == "paired":
                result = await _fresh_pair(hass, stage, ports, ce, c, registry, devices)
            else:
                result = await _single_device(
                    hass, stage, device, ports, ce, c, registry, devices
                )
            _check_states(hass, registry)
            await hass.async_add_executor_job(
                (root / "status.json").write_text, json.dumps(result)
            )
            await get_instance(hass).async_block_till_done()
            return
        hass.states.async_set("switch.heater", "on")
        hass.states.async_set("sensor.power", "12", {"unit_of_measurement": "W"})
        if stage == "before":
            area = areas.async_create("Heating area")
            thermostat = registry.async_get_or_create(
                "climate",
                "mock",
                "zone-thermostat",
                suggested_object_id="reference_zone",
            )
            room = dict(
                ROOM,
                area=area.id,
                thermostat=thermostat.entity_id,
                entity_refs={thermostat.entity_id: thermostat.id},
            )
            panel = _entry(
                ce,
                "panel",
                {"host": LOCAL, "port": ports[0], "profile": c.PROFILE},
                {
                    "rooms": [room],
                    c.CONF_EVENT_CAPTURE: True,
                    c.CONF_P2_REFERENCE_DISPLAY: True,
                    c.CONF_CAPTURE_DURATION: 600,
                    **(
                        {}
                        if basic
                        else {
                            c.BDE_CONTROL_OPTIONS["eco_level"]: True,
                            c.BDE_CONTROL_OPTIONS["boost"]: True,
                        }
                    ),
                },
            )
            tank = _entry(
                ce,
                "tank",
                {
                    "host": LOCAL,
                    "port": ports[1],
                    "profile": c.PROFILE_T300,
                    "unit_id": 20,
                },
                {c.CONF_T300_READ_STRATEGY: c.T300_READ_STANDARD}
                if basic
                else {
                    c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_COMBINED,
                    c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
                    "unrelated_option": "retained",
                },
            )
            for entry in (panel, tank):
                await entries.async_add(entry)
        else:
            saved = {e.unique_id: e for e in entries.async_entries(DOMAIN)}
            panel, tank = saved["panel"], saved["tank"]
            for entry in (panel, tank):
                if entry.state is ce.ConfigEntryState.NOT_LOADED:
                    await entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for entry in (panel, tank):
            assert entry.state is ce.ConfigEntryState.LOADED, entry.state
        assert panel.runtime_data.capture.reason == "idle"
        if stage == "before":
            registry.async_update_entity(
                registry.async_get_entity_id(
                    "sensor", DOMAIN, "panel_temperature_supply"
                ),
                disabled_by=er.RegistryEntryDisabler.USER,
            )
            registry.async_update_entity(
                registry.async_get_entity_id("sensor", DOMAIN, "panel_fan_level"),
                name="Ventilation",
            )
        if stage == "upgrade":
            registry.async_update_entity(
                "climate.reference_zone", new_entity_id="climate.renamed"
            )
        await _check_permissions(hass, panel, tank, stage, c, basic)
        await hass.async_block_till_done()
        status_id = registry.async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_command_status"
        )
        if basic or stage == "before":
            assert status_id is None
        else:
            assert status_id is not None
            status = hass.states.get(status_id)
            if stage == "rollback":
                # Only this new sensor has no provider in 0.18.1. Never
                # accept a stale result as a live command acknowledgement.
                assert status is None or (
                    status.state == "unavailable" and status.attributes.get("restored")
                )
            elif stage == "restart":
                assert status.state == "unconfirmed"
                assert status.attributes["setting"] == "eco_level"
            elif stage == "return":
                # The HA entity reflects the loaded journal. Our simulated crash
                # writes only to storage and does not request a status update.
                assert status.state == "aborted"
                assert status.attributes["setting"] == "eco_level"
            else:
                assert status.state == "idle"
        bottom_id = registry.async_get_entity_id("sensor", DOMAIN, "tank_tank_bottom")
        bottom = hass.states.get(bottom_id)
        if stage == "upgrade":
            assert bottom.state == "unavailable"
        else:
            assert float(bottom.state) == 44
        _check_states(
            hass, registry, legacy_absent=status_id if stage == "rollback" else None
        )
        if basic and stage == "before":
            # Make the old configuration with a disabled room while it is unloaded.
            assert await entries.async_unload(panel.entry_id)
            room_device = next(d for d in devices.devices if d.area_id)
            devices.async_update_device(
                room_device.id, disabled_by=dr.DeviceEntryDisabler.USER
            )
        await hass.async_block_till_done()
        result = _snapshot(panel, tank, registry, devices)
        room_sensor = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_room_zone-one_heating"
        )
        state = hass.states.get(room_sensor)
        if basic:
            assert (
                registry.async_get(room_sensor).disabled_by
                == er.RegistryEntryDisabler.DEVICE
            )
            assert state is None
        else:
            assert state.attributes["sources"]["thermostat"] == (
                "climate.reference_zone" if stage == "before" else "climate.renamed"
            )
        await hass.async_add_executor_job(
            (root / "status.json").write_text, json.dumps(result)
        )
        await get_instance(hass).async_block_till_done()
    finally:
        for entry in entries.async_entries(DOMAIN):
            if entry.state is ce.ConfigEntryState.LOADED:
                await entries.async_unload(entry.entry_id)
        await hass.async_stop(force=True)


def _check_states(hass, registry, *, legacy_absent=None):
    # Registry rows can survive orphaned after a unique-ID change. Require
    # actual HA sensor instances under the original IDs even after rollback.
    for row in registry.entities.values():
        if (
            row.platform != DOMAIN
            or row.entity_id == legacy_absent
            or row.disabled
            or row.domain not in ("sensor", "binary_sensor")
        ):
            continue
        current = hass.states.get(row.entity_id)
        assert current is not None and not current.attributes.get("restored"), (
            row.entity_id
        )


def phase():
    asyncio.run(
        exercise(
            Path.cwd(),
            sys.argv[1],
            list(map(int, sys.argv[3:])),
            sys.argv[2] == "basic",
            sys.argv[2] if sys.argv[2] in ("p2", "t300", "paired", "rooms") else None,
        )
    )


def _copy_sources(folder, tag):
    target = folder / "custom_components" / DOMAIN
    if tag:
        data = subprocess.check_output(
            ["git", "archive", tag, "custom_components/" + DOMAIN], cwd=ROOT
        )
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(folder, filter="data")
    else:
        shutil.copytree(
            ROOT / "custom_components" / DOMAIN,
            target,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    return target


def _history(root, ids, index, history, stage):
    """Check that Recorder streams grow without rewriting old states."""
    uri = (root / "home-assistant_v2.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        readings = {"p2": 100 + index, "t300": 46 + index / 10, "fan": 3, "bottom": 44}
        assert ids and len(set(ids.values())) == len(ids)
        for key, entity in ids.items():
            rows = db.execute(
                """
                SELECT state_id, state, metadata_id, last_updated_ts
                FROM states JOIN states_meta USING(metadata_id)
                WHERE states_meta.entity_id=?
                ORDER BY state_id
            """,
                (entity,),
            ).fetchall()
            old = history.get(entity, [])
            assert rows[: len(old)] == old and len(rows) > len(old), (entity, rows)
            assert len({row[2] for row in rows}) == 1
            # Keep *all* old rows, including gaps and entity removals. Check
            # new measurements separately from shutdown and startup events.
            states = [row[1] for row in rows[len(old) :]]
            valid = [s for s in states if s not in (None, "unknown", "unavailable")]
            if key.startswith("bit_"):
                expected = RAW_STATUS[stage][1][key]
                assert valid and set(valid) == {expected}, (entity, states)
            elif key == "bottom" and stage == "upgrade":
                assert "unavailable" in states and not valid, (entity, states)
            else:
                assert valid and float(valid[-1]) == readings[key], (entity, states)
            history[entity] = rows


def _archives(root, basic):
    """Check copies after the HA process has closed every file."""
    from tools.verify_hesp_archive import verify as verify_hesp
    from tools.verify_t300_archive import verify as verify_tank

    panel = root / "panel.json"
    hesp = verify_hesp(panel)
    assert hesp["readable"] and hesp["reasons"] == ["event_disconnected"], hesp
    assert hesp["manual"]["markers"] == 1 and hesp["event"]["windows"] == 1
    assert hesp["passive"]["frames"] > 0
    files = list((root / DOMAIN).glob("t300-*"))
    (tank,) = (
        p
        for p in files
        if p.suffix == ".jsonl" and not p.name.startswith("t300-writes-")
    )
    report = verify_tank(tank)
    assert report["ready"], report
    assert len(files) == (1 if basic else 3), [p.name for p in files]
    return _hashes([panel, *files])


def _hashes(files):
    return {path: hashlib.sha256(path.read_bytes()).digest() for path in files}


def _check_tank_history(root, stage):
    """Verify the same unresolved 0.18.1 intent in independent snapshots."""
    from tools.verify_t300_continuity import verify

    reference = root / "trusted-history"
    if stage == "before":
        reference.mkdir()
        for pattern in ("t300-write-guard-created-*.json", "t300-writes-*.jsonl"):
            (original,) = (root / DOMAIN).glob(pattern)
            shutil.copy2(original, reference)
        return
    result = verify(reference, root / DOMAIN)
    assert result["status"] == "review" and result["reasons"] == ["pending"], result
    assert result["entries"] == result["pending_before"] == result["pending_after"] == 1
    assert result["added_events"] == result["resolved"] == 0


def _check_panel_history(root, stage, basic):
    """Compare closed rollback data and the later crash against separate copies."""
    from tools.verify_p2_continuity import verify

    current = root / DOMAIN
    closed = root / "closed-panel"
    pending = stage in ("return", "restart")
    reference = root / "pending-panel" if pending else closed
    if stage in ("upgrade", "return"):
        reference.mkdir()
        for path in current.glob("*/latest.json"):
            directory = reference / path.parent.name
            directory.mkdir()
            shutil.copy2(path, directory)
        for marker in current.glob("p2-*.operation"):
            shutil.copy2(marker, reference)

    result = verify(reference, current)
    assert result["status"] == ("review" if pending else "identical"), result
    assert result["reasons"] == (["pending"] if pending else []), result
    assert result["entries"] == 1 and result["resolved"] == 0
    assert result["journals"] == result["markers"] == (1 if basic else 2)
    assert result["pending_before"] == result["pending_after"] == int(pending)
    if pending:
        # A previous, fully valid pair no longer represents the last operation.
        # Never actually put the older files back over the live test snapshot.
        stale = verify(current, closed)
        assert stale["status"] == "invalid", stale
        assert stale["reasons"] == ["different_operation"], stale


def _check_action_upgrade(baseline, actions, stage):
    """Compare the public HA forms, including selectors and response handling."""
    if stage == "rollback":
        assert actions == baseline
        return
    retained = set(baseline) - {"qualify_t300_clock_minute"}
    assert set(actions) == retained | {
        "require_bde_result",
        "get_p2_receive_timing",
        "reconcile_bde_eco_level",
    }
    for key in retained:
        expected = baseline[key]
        if key == "start_t300_acquisition":
            # Only the display labels of the candidate list have changed.
            expected = deepcopy(expected)
            choice = expected["fields"]["candidates"]["selector"]["select"]
            choice["translation_key"] = "t300_acquisition_groups"
        assert actions[key] == expected, key


def _verify_registry(previous, actual):
    """Allow new entities, but never a replacement of an existing row."""
    for key in previous:
        if key == "entities":
            for entity, meta in previous[key].items():
                assert actual[key].get(entity) == meta, (
                    entity,
                    actual[key].get(entity),
                    meta,
                )
        else:
            assert actual[key] == previous[key], (key, actual[key], previous[key])


async def run(root, basic=False, *, device=None, fresh=False):
    import importlib.metadata

    from tools.check_p2_native import frame, telemetry
    from tools.check_t300_native import VERSIONS, WORDS, crc

    for name, version in VERSIONS.items():
        assert importlib.metadata.version(name) == version
    singles = [(*address, 1) for address in WORDS]
    assert len(singles) == 17

    words = {
        **WORDS,
        (3, 1): 0,
        (3, 2): 1,
        (3, 3): 430,
        (3, 9): 10,
        (3, 10): 0,
        (3, 25): 0,
        (3, 39): 1,
        (4, 23): 2,
        (4, 59): 100,
        (4, 60): 20,
    }
    faults = []
    calls = []
    panel_bytes = bytearray()
    tasks = set()
    previous = {}
    original_actions = None
    history = {}
    copies = {}
    journals = {}
    index = 0

    async def accept(reader, writer, *, panel, replacement=False):
        tasks.add(asyncio.current_task())
        try:
            if panel:
                temperature = b""
                if device == "p2":
                    # The second endpoint must not inherit the first T3 value.
                    supply = 220 if replacement else 210
                    outside = -1 if replacement else 0
                    temperature = frame(
                        "224000", 0x03B7, struct.pack("<4h14x", supply, 0, 0, outside)
                    )
                writer.write(
                    (
                        telemetry(3, status=RAW_STATUS[stage][0])
                        if device == "rooms"
                        else telemetry(3)
                    )
                    + temperature
                    + frame("224000", 0x2D4, (100 + index).to_bytes(4, "little"))
                )
                await writer.drain()
                while data := await reader.read(1024):
                    panel_bytes.extend(data)
            else:
                while True:
                    query = await reader.readexactly(8)
                    assert crc(query[:6]) == query[6:]
                    unit, fc = query[:2]
                    address = int.from_bytes(query[2:4], "big")
                    count = int.from_bytes(query[4:6], "big")
                    assert unit == 20 and fc in (3, 4) and 1 <= count <= 6
                    calls.append((fc, address, count))
                    reply = bytes((20, fc, count * 2)) + b"".join(
                        words[fc, n].to_bytes(2, "big")
                        for n in range(address, address + count)
                    )
                    writer.write(reply + crc(reply))
                    await writer.drain()
        except asyncio.IncompleteReadError as error:
            if error.partial:
                faults.append("partial frame")
        except Exception as error:
            faults.append(str(error))
        finally:
            writer.close()
            await writer.wait_closed()
            tasks.discard(asyncio.current_task())

    async with AsyncExitStack() as servers:
        ports = []

        async def open_peer(panel, *, replacement=False):
            server = await servers.enter_async_context(
                await asyncio.start_server(
                    lambda r, w: accept(r, w, panel=panel, replacement=replacement),
                    LOCAL,
                    0,
                )
            )
            ports.append(str(server.sockets[0].getsockname()[1]))

        if device != "t300":
            await open_peer(True)
        if device == "p2":
            await open_peer(True, replacement=True)
        else:
            await open_peer(False)
        stages = ["before", "upgrade", "rollback", "return", "restart"]
        if device and device != "rooms":
            stages = ["fresh", "restart"] if fresh else ["before", "upgrade", "restart"]
        scenario = device or ("basic" if basic else "extended")
        for index, stage in enumerate(stages):
            tag = (
                (EARLIER if basic else BASE)
                if stage in ("before", "rollback")
                else None
            )
            words[4, 14] = 1460 + index
            words[4, 13] = WORDS[4, 13]
            if (device == "t300" and stage == "restart") or (
                not device and stage == "upgrade"
            ):
                words[4, 13] = 0xFFFF  # Just one invalid probe, not a failed cycle.
            source = _copy_sources(root, tag)
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import runpy,sys; runpy.run_path(sys.argv.pop(1))['phase']()",
                str(SCRIPT),
                stage,
                scenario,
                *ports,
                cwd=root,
            )
            try:
                async with asyncio.timeout(45):
                    code = await proc.wait()
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            if tasks:
                await asyncio.wait_for(asyncio.gather(*tasks), 3)
            assert not faults, faults
            assert code == 0 and not panel_bytes, (code, len(panel_bytes))
            extra = {"before": POLL, "upgrade": START}.get(stage, [])
            expected = (
                singles * (2 if stage == "before" else 1) if basic else START + extra
            )
            if device == "p2":
                expected = []
            elif device == "rooms":
                expected = START * (2 if stage == "before" else 1)
            elif device in ("t300", "paired"):
                probe = [(4, 81, 1), (4, 13, 1), (4, 14, 1)]
                expected = {
                    "fresh": probe + singles + START * (1 if device == "paired" else 2),
                    "before": probe + singles,
                    "upgrade": singles + START * 2,
                    "restart": START,
                }[stage]
            assert calls == expected, calls
            current = json.loads((root / "status.json").read_text())
            if device == "rooms":
                actions = current.pop("actions")
                if stage == "before":
                    assert len(actions) == 10 and "qualify_t300_clock_minute" in actions
                    original_actions = actions
                else:
                    _check_action_upgrade(original_actions, actions, stage)
            if device in (None, "rooms") and stage == "upgrade":
                # Only this new option may appear on the existing P2 entry.
                # Rollback and restart must keep the same exact selection.
                entry_id, unique_id, _, _, data, _ = previous["config"][0]
                identity = [
                    entry_id,
                    unique_id,
                    data["profile"],
                    data["host"],
                    data["port"],
                ]
                pin = hashlib.sha256(
                    json.dumps(identity, separators=(",", ":")).encode()
                ).hexdigest()
                assert "p2_reference_binding" not in previous["panel_options"]
                previous["panel_options"]["p2_reference_binding"] = pin
            _verify_registry(previous, current)
            previous = current
            _history(root, current["history"], index, history, stage)
            if not device and not basic:
                _check_tank_history(root, stage)
            if not device and stage == "before":
                copies = _archives(root, basic)
            elif not device:
                assert _archives(root, basic) == copies
                _check_panel_history(root, stage, basic)
                current_journals = _hashes((root / DOMAIN).glob("*/latest.json"))
                assert len(current_journals) == (1 if basic else 2)
                if stage in ("upgrade", "return"):
                    journals = current_journals
                else:
                    assert current_journals == journals
            print(
                stage,
                scenario,
                len(current["entities"]),
                "entities",
                len(calls),
                "synthetic reads",
                flush=True,
            )
            calls.clear()
            shutil.rmtree(source)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--all",
        action="store_true",
        help="Exercise paired upgrades, a fresh pair and independent installations.",
    )
    selection.add_argument(
        "--fresh-pair",
        action="store_true",
        help="Install P2 and T300 together through HA and restart.",
    )
    selection.add_argument(
        "--single-device",
        nargs="?",
        const="both",
        choices=("p2", "t300", "both"),
        help="Run separate fresh-install and 0.18.1 upgrades for each selected device.",
    )
    args = parser.parse_args()
    single = args.single_device
    cases = [] if single or args.fresh_pair else [{"basic": True}, {"basic": False}]
    if args.fresh_pair or args.all:
        cases.append({"device": "paired", "fresh": True})
    if args.all:
        cases.append({"device": "rooms"})
    if single or args.all:
        devices = ("p2", "t300") if args.all or single == "both" else (single,)
        cases += [
            {"device": device, "fresh": fresh}
            for device in devices
            for fresh in (True, False)
        ]
    for case in cases:
        with tempfile.TemporaryDirectory(prefix="proxon-upgrade-") as workdir:
            asyncio.run(run(Path(workdir), **case))
