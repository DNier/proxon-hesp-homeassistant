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
from homeassistant.core import Context
from homeassistant.data_entry_flow import InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.bde_controls import (
    bde_current_value,
    bde_permissions,
)
from custom_components.proxon_hesp.hesp.bde_transaction import FEEDBACK_FIELDS
from custom_components.proxon_hesp.hesp.decoder import Reading
from custom_components.proxon_hesp.sensor import BDE_COMMAND_STATUS

GRANTS = c.BDE_CONTROL_OPTIONS
ALL = {option: True for option in GRANTS.values()}
REF = c.CONF_P2_REFERENCE_DISPLAY
MENU = "configure_bde_controls"
DOMAINS = {
    "mode": "select",
    "eco_level": "select",
    "target": "number",
    "boost": "switch",
    "ptc": "switch",
    "cooling": "switch",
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


def command_state(hass):
    status_id = er.async_get(hass).async_get_entity_id(
        "sensor", c.DOMAIN, "panel_bde_command_status"
    )
    if not status_id:
        return None
    status = hass.states.get(status_id)
    assert status is not None
    assert not {
        "operation_id",
        "entry_id",
        "previous",
        "requested",
        "host",
        "port",
    }.intersection(status.attributes)
    return status.state, status.attributes.get("setting")


@asynccontextmanager
async def setup_panel(hass, frames, options, *, expected_connections=1):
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
        assert connections == [("gateway.test", 4196)] * expected_connections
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
        assert command_state(hass) is None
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
        assert command_state(hass) is None
        runtime = entry.runtime_data
        runtime.capture.start()
        runtime.capture.feed(frames["0xe1"])
        chunks = list(runtime.capture.chunks)
        panel_state(runtime)
        await edit(hass, entry, {GRANTS["mode"]: True})
        assert command_state(hass) == ("idle", None)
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
        assert hass.states.is_state(entities["mode"], "unavailable")
        assert runtime.get("operating_mode").value == "comfort"
        panel_state(runtime)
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

        context = Context()

        async def change(key, service, **data):
            await hass.services.async_call(
                DOMAINS[key],
                service,
                {"entity_id": entities[key], **data},
                context=context,
                blocking=True,
            )
            await hass.async_block_till_done()

        panel_state(runtime)
        assert states() == [
            "comfort",
            "unavailable",
            "21.0",
            "off",
            "unknown",
            "unavailable",
        ]
        await change("mode", "select_option", option="comfort")
        await change("boost", "turn_off")
        assert command.await_count == 2  # Session resolves same-value requests.
        command.reset_mock()
        await change("target", "set_value", value=20.5)
        command.assert_awaited_once_with("target", 20.5, context=context)
        assert states()[2] == "21.0"
        panel_state(runtime, target=20.5)
        assert states() == [
            "comfort",
            "unavailable",
            "20.5",
            "off",
            "unknown",
            "unavailable",
        ]
        with pytest.raises(HomeAssistantError):
            await change("target", "set_value", value=20.75)
        assert command.await_count == 1
        await change("target", "set_value", value=21)
        command.assert_awaited_with("target", 21.0, context=context)
        assert type(command.await_args.args[1]) is float
        panel_state(runtime)
        await change("boost", "turn_on")
        command.assert_awaited_with("boost", True, context=context)
        assert states()[3] == "off"
        panel_state(runtime, boost=True, requested=4)
        assert states() == [
            "comfort",
            "unavailable",
            "21.0",
            "on",
            "unavailable",
            "unavailable",
        ]
        await change("boost", "turn_off")
        command.assert_awaited_with("boost", False, context=context)
        panel_state(runtime)
        await change("mode", "select_option", option="eco_winter")
        command.assert_awaited_with("mode", "eco_winter", context=context)
        assert states()[0] == "comfort"
        panel_state(runtime, mode="eco_winter")
        assert states() == [
            "eco_winter",
            "3",
            "21.0",
            "unavailable",
            "unknown",
            "unavailable",
        ]
        await change("eco_level", "select_option", option="2")
        command.assert_awaited_with("eco_level", 2, context=context)
        assert states()[1] == "3"
        panel_state(runtime, mode="eco_winter", requested=2)
        assert states() == [
            "eco_winter",
            "2",
            "21.0",
            "unavailable",
            "unknown",
            "unavailable",
        ]
        await change("eco_level", "select_option", option="3")
        command.assert_awaited_with("eco_level", 3, context=context)
        panel_state(runtime, mode="eco_winter")
        await change("mode", "select_option", option="comfort")
        command.assert_awaited_with("mode", "comfort", context=context)
        assert command.await_count == 8
        command.side_effect = HomeAssistantError("Read-back failed")
        with pytest.raises(HomeAssistantError, match="Read-back failed"):
            await change("mode", "select_option", option="comfort")
        assert command.await_count == 9
        assert states()[0] == "eco_winter"


async def test_active_mode_controls_and_permissions(hass, frames, monkeypatch):
    async with setup_panel(hass, frames, {REF: True, **ALL}) as (entry, command):
        runtime = entry.runtime_data
        session = runtime._bde_session
        monkeypatch.setattr(session, "heat_readback", lambda: True)
        monkeypatch.setattr(session, "cooling_readback", lambda: False)
        entities = ids(hass)
        choices = {
            "off": ("unavailable", "unavailable"),
            "eco_summer": ("unavailable", "off"),
            "eco_winter": ("on", "unavailable"),
            "comfort": ("on", "off"),
            "stove": ("on", "unavailable"),
        }
        mode = hass.states.get(entities["mode"])
        assert set(mode.attributes["options"]) == choices.keys()
        for name, permissions in choices.items():
            panel_state(
                runtime,
                mode=name,
                requested=0 if name == "off" else 3,
                target=22.5,
                rpm=1900.0,
            )
            runtime.values["raw_006c"] = (
                Reading("raw_006c", "a7000000"),
                time.monotonic(),
            )
            runtime.values["room_temperature"] = (
                Reading("room_temperature", 23.8),
                time.monotonic(),
            )
            runtime._notify()
            assert hass.states.is_state(entities["mode"], name)
            assert (
                tuple(hass.states.get(entities[k]).state for k in ("ptc", "cooling"))
                == permissions
            )
            expected = "unavailable" if name == "off" else "22.5"
            assert hass.states.is_state(entities["target"], expected)
        panel_state(runtime, mode="eco_summer")
        command.assert_not_awaited()
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entities["cooling"]}, blocking=True
        )
        command.assert_awaited_once()
        assert command.await_args.args == ("cooling", True)
        assert hass.states.is_state(entities["cooling"], "off")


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
        ("raw_006c", "65000000"),
        ("raw_006c", "45000000"),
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
    runtime.control_input.side_effect = lambda name: Reading(name, values[name])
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
            {"rpm": None},
            {"target": None},
            {"target": 31.0, "mode": "eco_winter"},
            {"rpm": 10001.0, "mode": "eco_winter"},
            {"mode": "eco_summer", "boost": True},
            {"mode": None},
            {"boost": None},
            {"requested": None},
            {"boost": True},
            {"requested": 4},
            {"mode": "eco_winter", "boost": True},
        ]:
            panel_state(runtime, **state)
            assert all(
                entity.state == "unavailable"
                or entity.attributes.get("write_blocked") is True
                for entity in map(hass.states.get, ids(hass).values())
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
        assert mode.current_option == "comfort"
        assert mode.extra_state_attributes["write_blocked"] is True
        with pytest.raises(HomeAssistantError):
            await mode.async_select_option("eco_winter")
        command.assert_not_awaited()


@pytest.mark.parametrize("operation", ["disable", "remove"])
async def test_retiring_control_stops_only_its_pending_action(
    hass, operation, tmp_path, monkeypatch
):
    from custom_components.proxon_hesp.hesp import transport
    from tests.test_bde_temperature_ha import _cycle
    from tests.test_bde_transaction import COMFORT

    monkeypatch.setattr(transport, "select", Mock(return_value=([], [], [])))
    hass.config.config_dir = str(tmp_path)
    # Deliver the same mode, stage and drive reports as a real target action.
    stream = {"comfort": b"".join(_cycle(COMFORT))}
    async with setup_panel(hass, stream, {REF: True, **ALL}) as (entry, command):
        runtime = entry.runtime_data
        runtime.writer.is_closing.return_value = False
        session = runtime._bde_session
        for source, keys in (
            ("controller_fan_level", ("raw_0208",)),
            ("fan_controls", ("fan_supply_control", "fan_extract_control")),
        ):
            samples = [runtime.values[k][0] for k in keys]
            session.observe_setting(
                source, samples, runtime.values[keys[0]][1], time.monotonic()
            )
        command.side_effect = session.execute
        registry = er.async_get(hass)
        entities = ids(hass)
        target = hass.data[number.DATA_COMPONENT].get_entity(entities["target"])
        task = asyncio.create_task(target.async_set_native_value(20.5))
        await asyncio.sleep(0)
        try:
            if task.done():
                await task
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
            # Wait for the durable abort before releasing the entry.
            with pytest.raises(HomeAssistantError) as error:
                async with asyncio.timeout(5):
                    await task
            assert error.value.translation_key == "bde_control_aborted"
            assert session.pending is None
            assert runtime.connected and "target" in runtime.bde_permissions
            assert not target.available
            with pytest.raises(HomeAssistantError) as error:
                await target.async_set_native_value(20.5)
            assert error.value.translation_key == "bde_control_unavailable"
            command.assert_awaited_once_with("target", 20.5, context=None)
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
    assert options["data_schema"]({}) == dict.fromkeys(
        {*ALL, c.CONF_BDE_AUTO_READ}, False
    )
    assert entry.options == {}
    hass.config_entries.async_update_entry(entry, options={"other": 1})
    result = await flow.async_configure(form["flow_id"], ALL)
    assert result["reason"] == "options_changed"
    assert entry.options == {"other": 1}


async def test_auto_read_is_separate_from_control_grants(hass):
    auto = c.CONF_BDE_AUTO_READ
    entry = create_entry(hass, {REF: True, GRANTS["ptc"]: True})
    flow = hass.config_entries.options
    for previous, selected in ((False, True), (True, False)):
        form = await flow.async_init(entry.entry_id)
        review = await flow.async_configure(form["flow_id"], {MENU: True})
        assert review["data_schema"]({})[auto] is previous
        await flow.async_configure(form["flow_id"], {auto: selected})
        assert (auto in entry.options) is selected
        assert bde_permissions(entry) == {"ptc"}

    await edit(hass, entry, {auto: True, GRANTS["ptc"]: False})
    assert entry.options[auto] is True and not bde_permissions(entry)
    form = await flow.async_init(entry.entry_id)
    await flow.async_configure(form["flow_id"], {REF: False})
    assert auto not in entry.options


@pytest.mark.parametrize("review", [False, True])
@pytest.mark.parametrize("change", ["options", "data", "nested", "none"])
async def test_old_panel_form_cannot_restore_an_interrupted_grant(
    hass, monkeypatch, change, review
):
    """Cover both the main form (manual clock consent) and BDE permissions."""
    entries = hass.config_entries
    entry = create_entry(hass, {c.CONF_EVENT_CAPTURE: True, "other": [1]})
    flow = entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    if review:
        step = await flow.async_configure(fid, {REF: True, MENU: True})
        assert step["step_id"] == "bde_controls"
    if change in ("options", "data"):
        monkeypatch.setattr(config_entries, "utcnow", lambda: entry.modified_at)
        old = dict(getattr(entry, change))
        delta = {c.CONF_EVENT_CAPTURE: False} if change == "options" else {"port": 4296}
        assert entries.async_update_entry(entry, **{change: {**old, **delta}})
        assert entries.async_update_entry(entry, **{change: old})
    elif change == "nested":
        entry.options["other"].append(2)
    else:
        assert not entries.async_update_entry(entry, options=dict(entry.options))
    current = entry.options
    result = await flow.async_configure(fid, ALL if review else {REF: True})
    if change == "none":
        assert result["type"] == "create_entry" and entry.options[REF] is True
        assert entry.options["other"] == [1]
        assert set(entry.options).intersection(ALL) == (set(ALL) if review else set())
    else:
        assert result["type"] == "abort" and result["reason"] == "options_changed"
        assert entry.options is current and REF not in entry.options
        assert not set(entry.options).intersection(ALL)
    assert entry.options[c.CONF_EVENT_CAPTURE] is True


@pytest.mark.parametrize("change", ["reload", "reenable"])
async def test_bde_grant_needs_new_review_after_receiver_replacement(
    hass, frames, change
):
    entries = hass.config_entries
    options = {REF: True, GRANTS["boost"]: True, c.CONF_EVENT_CAPTURE: True}
    async with setup_panel(hass, frames, options, expected_connections=2) as (
        entry,
        command,
    ):
        original, runtime = entry.options, entry.runtime_data
        fid = (await entries.options.async_init(entry.entry_id))["flow_id"]
        grant = await entries.options.async_configure(fid, {REF: True, MENU: True})
        assert grant["step_id"] == "bde_controls"
        if change == "reload":
            assert await entries.async_reload(entry.entry_id)
        else:
            await entries.async_set_disabled_by(
                entry.entry_id, config_entries.ConfigEntryDisabler.USER
            )
            await entries.async_set_disabled_by(entry.entry_id, None)
        await hass.async_block_till_done()
        assert entry.runtime_data is not runtime and entry.options is original
        saved = await entries.options.async_configure(fid, ALL)
        assert saved["type"] == "abort" and saved["reason"] == "options_changed"
        await hass.async_block_till_done()
        assert entry.options is original and entry.runtime_data.bde_permissions == {
            "boost"
        }
        command.assert_not_awaited()


async def test_reselecting_reference_cannot_revive_old_permissions(hass):
    clocks = {c.CONF_AUTO_CLOCK_SYNC: True, c.CONF_RECONNECT_CLOCK_SYNC: True}
    entry = create_entry(hass, {**ALL, **clocks, "other": 1})
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(form["flow_id"], {REF: True})
    assert result["type"] == "create_entry"
    assert entry.options[REF] is True and entry.options["other"] == 1
    assert not set(entry.options).intersection(ALL)
    assert not set(entry.options).intersection(clocks)
    assert not bde_permissions(entry)


async def test_reconfiguring_endpoint_clears_grants(hass):
    clocks = {c.CONF_AUTO_CLOCK_SYNC: True, c.CONF_RECONNECT_CLOCK_SYNC: True}
    entry = create_entry(
        hass, {REF: True, **ALL, **clocks, c.CONF_BDE_AUTO_READ: True, "other": 2}
    )
    flow = hass.config_entries.options
    old_form = await flow.async_init(entry.entry_id)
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
        assert entry.options == {"other": 2}
        assert not bde_permissions(entry)
    stale = await flow.async_configure(old_form["flow_id"], {REF: True})
    assert stale["reason"] == "options_changed"
    assert entry.options == {"other": 2}
    form = await flow.async_init(entry.entry_id)
    assert form["data_schema"]({})[REF] is False
    result = await flow.async_configure(form["flow_id"], {REF: True})
    assert result["type"] == "create_entry"
    assert entry.options[REF] is True and entry.options["other"] == 2
    assert not set(entry.options).intersection({*ALL, *clocks})


@pytest.mark.parametrize(
    "name", ["strings.json", "translations/de.json", "translations/en.json"]
)
def test_control_labels(name):
    strings = json.loads((Path("custom_components/proxon_hesp") / name).read_text())
    status = strings["entity"]["sensor"][BDE_COMMAND_STATUS.key]
    assert set(status["state"]) == set(BDE_COMMAND_STATUS.options)
    assert set(status["state_attributes"]["setting"]["state"]) == {*GRANTS, "duration"}
    assert set(status["state_attributes"]["conflict"]["state"]) == FEEDBACK_FIELDS
    assert strings["config"]["abort"]["already_in_progress"]
    fields = strings["options"]["step"]["bde_controls"]["data"]
    assert set(fields) == {*ALL, c.CONF_BDE_AUTO_READ}
    for key, platform in DOMAINS.items():
        assert strings["entity"][platform][GRANTS[key]]["name"]


@pytest.mark.parametrize(
    "name", ["strings.json", "translations/de.json", "translations/en.json"]
)
def test_control_recovery_notices(name):
    strings = json.loads((Path("custom_components/proxon_hesp") / name).read_text())
    for key in ("blocked", "mismatch", "storage", "unconfirmed"):
        assert strings["exceptions"]["bde_control_" + key]["message"]
    for key in ("storage", "binding", "waiting", "eco_level"):
        issue = strings["issues"]["bde_control_" + key]
        assert "{name}" in issue["title"]
        assert ("{operation_id}" in issue["description"]) == (key == "eco_level")
    fields = strings["services"]["reconcile_bde_eco_level"]["fields"]
    assert fields.keys() == {"config_entry_id", "operation_id", "fixed_level"}
