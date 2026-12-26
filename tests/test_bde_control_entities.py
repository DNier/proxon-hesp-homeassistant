"""HA permissions and native BDE controls using only an in-memory receiver."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant import config_entries
from homeassistant.components import number
from homeassistant.data_entry_flow import InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.bde_controls import (
    bde_current_value,
    bde_permissions,
)
from custom_components.proxon_hesp.hesp.decoder import Reading

GRANTS = c.BDE_CONTROL_OPTIONS
ALL = {option: True for option in GRANTS.values()}
REF = c.CONF_P2_REFERENCE_DISPLAY
MENU = "configure_bde_controls"
DOMAINS = {
    "mode": "select",
    "eco_level": "select",
    "target": "number",
    "boost": "switch",
}
DEFAULT = {"host": "gateway.test", "port": 4196, "profile": c.PROFILE}


def create_entry(hass, options):
    entry = MockConfigEntry(
        domain=c.DOMAIN,
        title="PROXON",
        unique_id="panel",
        data=DEFAULT,
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


def ids(hass):
    registry = er.async_get(hass)
    return {
        key: registry.async_get_entity_id(domain, c.DOMAIN, f"panel_{GRANTS[key]}")
        for key, domain in DOMAINS.items()
    }


@asynccontextmanager
async def setup_panel(hass, frames, options):
    writer = Mock()
    command = AsyncMock()
    connections = []

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        connections.append((host, port))
        reader = asyncio.StreamReader()
        writer_callback(writer)
        reader.feed_data(b"".join(frames.values()))
        yield reader

    entry = create_entry(hass, options)
    with (
        patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver),
        patch(
            "custom_components.proxon_hesp.coordinator.ProxonRuntime.async_bde_control",
            command,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        try:
            yield entry, command
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
        assert connections == [("gateway.test", 4196)]
        writer.write.assert_not_called()


def panel_state(
    runtime, mode="comfort", boost=False, requested=3, target=21.0, rpm=0.0
):
    for key, value in {
        "operating_mode": mode,
        "intensive_ventilation": boost,
        "fan_level": requested,
        "target_temperature": target,
        "compressor_rpm": rpm,
        "raw_006c": "25000000",
        "room_temperature": 21.3,
    }.items():
        if value is None:
            runtime.values.pop(key, None)
        else:
            runtime.values[key] = (Reading(key, value), time.monotonic())
    runtime._notify()


async def edit(hass, entry, controls):
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    settings = await flow.async_configure(form["flow_id"], {REF: True, MENU: True})
    assert settings["step_id"] == "bde_controls"
    result = await flow.async_configure(form["flow_id"], controls)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    "options", [{}, {REF: True}, ALL, {REF: True, GRANTS["mode"]: 1}]
)
async def test_controls_dormant_without_explicit_grants(hass, frames, options):
    async with setup_panel(hass, frames, options) as (entry, command):
        assert not entry.runtime_data.bde_permissions
        assert not any(ids(hass).values())
        command.assert_not_awaited()


async def test_passive_panel_broadcasts_win_over_independent_replies(hass, frames):
    from tests.test_bde_boost_readback import DIRECT_ON
    from tests.test_bde_fan_readback import CONTROLLER, ECO, REPLIES, REQUEST
    from tests.test_intensive_ventilation import OFF

    # Replay separate fixture frames, deliberately mixing observation contexts.
    stream = {
        **frames,
        "0x20a": bytes.fromhex("1180000a020000040300caef"),
        "flags": OFF,
        "valves": bytes.fromhex("2240006c00000008250000000da9"),
        "room": bytes.fromhex("11800026020000080000a841391c"),
        "rpm": bytes.fromhex("2240001c0500000800000000ea60"),
        "direct": DIRECT_ON
        + REPLIES[REQUEST][4]
        + REPLIES[CONTROLLER][4]
        + REPLIES[ECO][2],
    }
    async with setup_panel(hass, stream, {REF: True, **ALL}) as (entry, command):
        entities = ids(hass)
        assert hass.states.is_state(entities["mode"], "comfort")
        assert hass.states.is_state(entities["boost"], "off")
        assert hass.states.is_state(entities["target"], "21.0")
        assert hass.states.is_state(entities["eco_level"], "unavailable")
        assert entry.runtime_data.application_bytes_sent == 0
        command.assert_not_awaited()


async def test_individual_grants_and_revocation_preserve_receiver_and_capture(
    hass, frames
):
    initial = {REF: True, "other": 12, c.CONF_EVENT_CAPTURE: True}
    async with setup_panel(hass, frames, initial) as (entry, command):
        runtime = entry.runtime_data
        runtime.capture.start()
        runtime.capture.feed(frames["0xe1"])
        chunks = list(runtime.capture.chunks)
        panel_state(runtime)
        await edit(hass, entry, {GRANTS["mode"]: True})
        assert runtime.bde_permissions == {"mode"}
        entities = ids(hass)
        assert [k for k in entities if entities[k]] == ["mode"]
        assert hass.states.is_state(entities["mode"], "comfort")
        await edit(hass, entry, {GRANTS["mode"]: False, GRANTS["boost"]: True})
        assert runtime.bde_permissions == {"boost"}
        assert hass.states.is_state(entities["mode"], "unavailable")
        assert hass.states.is_state(ids(hass)["boost"], "off")
        flow = hass.config_entries.options
        form = await flow.async_init(entry.entry_id)
        await flow.async_configure(form["flow_id"], {REF: False})
        await hass.async_block_till_done()
        assert not runtime.bde_permissions
        assert not set(entry.options).intersection(ALL)
        assert hass.states.is_state(ids(hass)["boost"], "unavailable")
        await edit(hass, entry, {GRANTS["mode"]: True})
        assert runtime.bde_permissions == {"mode"}
        assert ids(hass)["mode"] == entities["mode"]
        assert hass.states.is_state(entities["mode"], "comfort")
        assert entry.runtime_data is runtime
        assert runtime.capture.reason == "recording"
        assert runtime.capture.chunks == chunks
        assert runtime.event_capture.enabled
        assert entry.options["other"] == 12
        command.assert_not_awaited()


async def test_native_commands_use_only_passive_state_and_do_not_predict_success(
    hass, frames
):
    async with setup_panel(hass, frames, {REF: True, **ALL}) as (entry, command):
        runtime = entry.runtime_data
        entities = ids(hass)
        assert all(entities.values())

        def states():
            return [hass.states.get(entity).state for entity in entities.values()]

        async def change(key, service, **data):
            await hass.services.async_call(
                DOMAINS[key],
                service,
                {"entity_id": entities[key], **data},
                blocking=True,
            )
            await hass.async_block_till_done()

        panel_state(runtime)
        assert states() == ["comfort", "unavailable", "21.0", "off"]
        await change("mode", "select_option", option="comfort")
        await change("boost", "turn_off")
        assert command.await_count == 2  # Session resolves same-value requests.
        command.reset_mock()
        await change("target", "set_value", value=20.5)
        command.assert_awaited_once_with("target", 20.5)
        assert states()[2] == "21.0"
        panel_state(runtime, target=20.5)
        assert states() == ["unavailable", "unavailable", "20.5", "unavailable"]
        with pytest.raises(HomeAssistantError):
            await change("target", "set_value", value=20.75)
        assert command.await_count == 1
        await change("target", "set_value", value=21)
        command.assert_awaited_with("target", 21.0)
        assert type(command.await_args.args[1]) is float
        panel_state(runtime)
        await change("boost", "turn_on")
        command.assert_awaited_with("boost", True)
        assert states()[3] == "off"
        panel_state(runtime, boost=True, requested=4)
        assert states() == ["unavailable", "unavailable", "unavailable", "on"]
        await change("boost", "turn_off")
        command.assert_awaited_with("boost", False)
        panel_state(runtime)
        await change("mode", "select_option", option="eco_winter")
        command.assert_awaited_with("mode", "eco_winter")
        assert states()[0] == "comfort"
        panel_state(runtime, mode="eco_winter")
        assert states() == ["eco_winter", "3", "unavailable", "unavailable"]
        await change("eco_level", "select_option", option="2")
        command.assert_awaited_with("eco_level", 2)
        assert states()[1] == "3"
        panel_state(runtime, mode="eco_winter", requested=2)
        assert states() == ["unavailable", "2", "unavailable", "unavailable"]
        await change("eco_level", "select_option", option="3")
        command.assert_awaited_with("eco_level", 3)
        panel_state(runtime, mode="eco_winter")
        await change("mode", "select_option", option="comfort")
        command.assert_awaited_with("mode", "comfort")
        assert command.await_count == 8
        command.side_effect = HomeAssistantError("Read-back failed")
        with pytest.raises(HomeAssistantError, match="Read-back failed"):
            await change("mode", "select_option", option="comfort")
        assert command.await_count == 9
        assert states()[0] == "eco_winter"


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("compressor_rpm", False),
        ("compressor_rpm", 0),
        ("compressor_rpm", float("nan")),
        ("target_temperature", 21),
        ("target_temperature", float("inf")),
        ("fan_level", 3.0),
        ("intensive_ventilation", 0),
        ("operating_mode", 3),
    ],
)
def test_current_value_requires_exact_decoded_types(field, bad):
    values = {
        "operating_mode": "comfort",
        "intensive_ventilation": False,
        "fan_level": 3,
        "target_temperature": 21.0,
        "compressor_rpm": 0.0,
        "raw_006c": "25000000",
        "room_temperature": 21.3,
    }
    runtime = Mock()
    runtime.get.side_effect = lambda name: Reading(name, values[name])
    assert bde_current_value(runtime, "mode") == "comfort"
    assert bde_current_value(runtime, "boost") is False
    assert bde_current_value(runtime, "target") == 21.0
    assert bde_current_value(runtime, "unsupported") is None
    values[field] = bad
    assert all(bde_current_value(runtime, key) is None for key in GRANTS)


async def test_missing_context_or_permission_refuses_even_stale_calls(hass, frames):
    from custom_components.proxon_hesp.switch import BdeBoost

    async with setup_panel(hass, frames, {REF: True, **ALL}) as (entry, command):
        runtime = entry.runtime_data
        switch = BdeBoost(entry, "boost")
        for state in [
            {"rpm": 1.0},
            {"rpm": None},
            {"target": None},
            {"target": 21.5},
            {"target": 20.5, "boost": True, "requested": 4},
            {"target": 20.5, "mode": "eco_winter"},
            {"rpm": 500.0, "boost": True, "requested": 4},
            {"rpm": 500.0, "mode": "eco_winter"},
            {"mode": "eco_summer"},
            {"mode": None},
            {"boost": None},
            {"requested": None},
            {"boost": True},
            {"requested": 4},
            {"mode": "eco_winter", "boost": True},
        ]:
            panel_state(runtime, **state)
            assert all(
                hass.states.is_state(entity, "unavailable")
                for entity in ids(hass).values()
            )
            with pytest.raises(HomeAssistantError):
                await switch.async_turn_on()
        panel_state(runtime)
        runtime.connected = False
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_on()
        runtime.connected = True
        assert switch.available
        hass.config_entries.async_update_entry(entry, options={REF: True})
        # Deliberately do not yield to the options listener first.
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_on()
        await hass.async_block_till_done()
        assert not runtime.bde_permissions
        command.assert_not_awaited()


async def test_expired_compressor_sample_blocks_even_before_the_ha_sweep(hass, frames):
    from custom_components.proxon_hesp.select import BdeMode

    async with setup_panel(hass, frames, {REF: True, **ALL}) as (entry, command):
        runtime = entry.runtime_data
        panel_state(runtime)
        mode = BdeMode(entry, "mode")
        assert mode.available
        key = "compressor_rpm"
        runtime.values[key] = (Reading(key, 0.0), time.monotonic() - c.STALE_SECONDS)
        assert not mode.available
        with pytest.raises(HomeAssistantError):
            await mode.async_select_option("eco_winter")
        command.assert_not_awaited()


@pytest.mark.parametrize("operation", ["disable", "remove"])
async def test_retiring_control_stops_only_its_pending_action(hass, frames, operation):
    async with setup_panel(hass, frames, {REF: True, **ALL}) as (entry, command):
        runtime = entry.runtime_data
        panel_state(runtime)
        runtime.writer.is_closing.return_value = False
        session = runtime._bde_session
        command.side_effect = session.execute
        registry = er.async_get(hass)
        entities = ids(hass)
        target = hass.data[number.DATA_COMPONENT].get_entity(entities["target"])
        task = asyncio.create_task(target.async_set_native_value(20.5))
        await asyncio.sleep(0)
        try:
            assert session.pending is not None
            registry.async_update_entity(
                entities["boost"], disabled_by=er.RegistryEntryDisabler.USER
            )
            await hass.async_block_till_done()
            assert not session.pending.done()
            if operation == "disable":
                registry.async_update_entity(
                    target.entity_id, disabled_by=er.RegistryEntryDisabler.USER
                )
            else:
                registry.async_remove(target.entity_id)
            await hass.async_block_till_done()
            assert task.done()
            with pytest.raises(HomeAssistantError) as error:
                await task
            assert error.value.translation_key == "bde_control_aborted"
            assert session.pending is None
            assert runtime.connected and "target" in runtime.bde_permissions
            assert not target.available
            with pytest.raises(HomeAssistantError) as error:
                await target.async_set_native_value(20.5)
            assert error.value.translation_key == "bde_control_unavailable"
            command.assert_awaited_once_with("target", 20.5)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_permission_form_is_explicit_and_stale_submission_aborts(hass):
    entry = create_entry(hass, {})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await flow.async_configure(form["flow_id"], {GRANTS["mode"]: True})
    error = await flow.async_configure(form["flow_id"], {MENU: True})
    assert error["errors"] == {REF: "bde_reference_required"}
    options = await flow.async_configure(form["flow_id"], {REF: True, MENU: True})
    assert options["data_schema"]({}) == dict.fromkeys(ALL, False)
    assert entry.options == {}
    hass.config_entries.async_update_entry(entry, options={"other": 1})
    result = await flow.async_configure(form["flow_id"], ALL)
    assert result["reason"] == "options_changed"
    assert entry.options == {"other": 1}


async def test_reselecting_reference_cannot_revive_old_permissions(hass):
    entry = create_entry(hass, {**ALL, "other": 1})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(form["flow_id"], {REF: True})
    assert result["type"] == "create_entry"
    assert entry.options[REF] is True and entry.options["other"] == 1
    assert not set(entry.options).intersection(ALL)
    assert not bde_permissions(entry)


async def test_reconfiguring_endpoint_clears_grants(hass):
    entry = create_entry(hass, {REF: True, **ALL, "other": 2})
    with (
        patch("custom_components.proxon_hesp.config_flow.probe"),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await hass.config_entries.flow.async_init(
            c.DOMAIN,
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "entry_id": entry.entry_id,
            },
            data={**DEFAULT, "name": "PROXON", "port": 4296},
        )
        assert result["reason"] == "reconfigure_successful"
        assert entry.options == {REF: True, "other": 2}
        assert not bde_permissions(entry)


@pytest.mark.parametrize(
    "name", ["strings.json", "translations/de.json", "translations/en.json"]
)
def test_control_labels(name):
    strings = json.loads((Path("custom_components/proxon_hesp") / name).read_text())
    assert set(strings["options"]["step"]["bde_controls"]["data"]) == set(ALL)
    for key, platform in DOMAINS.items():
        assert strings["entity"][platform][GRANTS[key]]["name"]
