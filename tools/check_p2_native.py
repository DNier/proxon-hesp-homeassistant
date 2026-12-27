"""Run the P2 selectors and receiver on a temporary native HA installation.

No live configuration, saved capture, real endpoint or test framework is used.
The synthetic peer supplies telemetry only and records any byte sent by HA.
"""

import asyncio
import json
import shutil
import struct
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from types import MappingProxyType


def frame(route, dp, data):
    from custom_components.proxon_hesp.hesp.checksum import checksum

    body = (
        bytes.fromhex(route) + dp.to_bytes(4, "little") + bytes([2 * len(data)]) + data
    )
    return body + checksum(body).to_bytes(2, "little")


def telemetry(mode, *, status="1a100080"):
    return b"".join(
        (
            frame("224000", 0x006C, bytes.fromhex("25000000")),
            frame("224000", 0x051C, bytes(4)),
            frame("118000", 0x0227, struct.pack("<f", 21.0)),
            frame("118000", 0x020A, mode.to_bytes(2, "little")),
            frame("224000", 0x0208, bytes.fromhex(status)),
            frame("118000", 0x01F8, bytes(4)),
            frame("118000", 0x00E1, bytes([3, 0])),
            frame("118007", 0x0191, bytes([1, 0])),
            frame("124000", 0x0191, mode.to_bytes(2, "little")),
        )
    )


async def check(directory):
    port = None
    local = "127.0.0.1"

    def guard(event, args):
        if event == "socket.connect" and args[1] != (local, port):
            raise AssertionError("Only the synthetic receiver is permitted")
        if event == "socket.bind" and args[1] != (local, 0):
            raise AssertionError("Unexpected bind")
        if event == "socket.getaddrinfo" and args[0] != local:
            raise AssertionError("Unexpected name lookup")

    sys.addaudithook(guard)
    from homeassistant import bootstrap, config_entries, loader
    from homeassistant.auth import auth_manager_from_config
    from homeassistant.core import Context, HomeAssistant, callback
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.event import async_track_state_change_event

    hass = HomeAssistant(str(directory))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    assert await bootstrap.async_load_base_functionality(hass)
    # This HA instance lives in a temporary directory, with no login providers.
    hass.auth = await auth_manager_from_config(hass, [], [])
    owner = await hass.auth.async_create_user("Local timing test", local_only=True)
    assert owner.is_admin
    from custom_components.proxon_hesp import __file__ as source
    from custom_components.proxon_hesp.const import (
        BDE_CONTROL_OPTIONS,
        CONF_P2_REFERENCE_DISPLAY,
        DOMAIN,
        PROFILE,
    )
    from custom_components.proxon_hesp.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    assert Path(source).is_relative_to(directory), "wrong integration checkout"

    connections = []
    closed_cleanly = []
    observed = bytearray()

    async def responder(reader, writer):
        done = asyncio.Event()
        connections.append((writer, done))
        try:
            writer.write(telemetry(3 if len(connections) == 1 else 2))
            await writer.drain()
            while data := await reader.read(1024):
                observed.extend(data)
            closed_cleanly.append(True)
        finally:
            writer.close()
            await writer.wait_closed()
            done.set()

    async def select(entity, option, expected_error=None, *, context=None):
        try:
            await hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": entity, "option": option},
                blocking=True,
                context=context,
            )
        except HomeAssistantError as error:
            assert expected_error and error.translation_key == expected_error
        else:
            assert expected_error is None

    async def deliver(raw, entity, expected):
        """Send one independent observation and wait for HA to process it."""
        received = asyncio.Event()

        @callback
        def changed(event):
            state = event.data["new_state"]
            if state is not None and state.state == expected:
                received.set()

        unsubscribe = async_track_state_change_event(hass, [entity], changed)
        try:
            writer, _ = connections[-1]
            writer.write(raw)
            await writer.drain()
            await asyncio.wait_for(received.wait(), 3)
            assert hass.states.is_state(entity, expected)
        finally:
            unsubscribe()

    def check_comparison(entity, status, controller):
        state = hass.states.get(entity)
        assert state.state == status
        assert state.attributes["requested_level"] == 3
        assert state.attributes["controller_level"] == controller

    async def require_mode(entity, mode, context):
        return await hass.services.async_call(
            DOMAIN,
            "require_bde_result",
            {"control": entity, "expected": mode},
            context=context,
            blocking=True,
            return_response=True,
        )

    async with await asyncio.start_server(responder, local, 0) as server:
        port = server.sockets[0].getsockname()[1]
        entry = config_entries.ConfigEntry(
            data={"host": local, "port": port, "profile": PROFILE},
            discovery_keys=MappingProxyType({}),
            domain=DOMAIN,
            minor_version=1,
            options={
                CONF_P2_REFERENCE_DISPLAY: True,
                **dict.fromkeys(BDE_CONTROL_OPTIONS.values(), True),
            },
            source="user",
            subentries_data=(),
            title="P2 simulator",
            unique_id="native_panel",
            version=1,
        )
        registry = er.async_get(hass)
        previous = None
        previous_eco = None
        try:
            for current, other in (
                ("comfort", "eco_winter"),
                ("eco_winter", "comfort"),
            ):
                if previous is None:
                    await hass.config_entries.async_add(entry)
                else:
                    assert await hass.config_entries.async_reload(entry.entry_id)
                await hass.async_block_till_done()
                assert entry.state is config_entries.ConfigEntryState.LOADED, (
                    entry.state
                )
                selector = registry.async_get_entity_id(
                    "select", DOMAIN, "native_panel_bde_control_mode"
                )
                assert selector and (previous is None or selector == previous)
                previous = selector
                assert hass.states.is_state(selector, current)
                await select(selector, current)
                await select(selector, other, "bde_control_mode_preservation")
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_mode_readback"]["mode"] == current
                snapshot = await hass.services.async_call(
                    DOMAIN,
                    "get_p2_receive_timing",
                    {"config_entry_id": entry.entry_id},
                    blocking=True,
                    return_response=True,
                    context=Context(user_id=owner.id),
                )
                recent = snapshot.pop("recent")
                assert recent["complete_minutes"] == 0
                assert len(recent["series"]) == 32
                assert recent["minute_start"]["windows"] == 0
                assert recent["other_windows"]["windows"] == 0
                assert recent["boost"]["action"] is None
                assert recent["boost"]["consecutive_closed_slots"] == 0
                assert snapshot == {
                    "connected": True,
                    "interrupted_by_control": False,
                    "interrupted_by_clock": False,
                    "timing": report["bde_controls"]["timing"],
                }
                assert snapshot["timing"]["receives"] > 0
                assert not observed
                assert report["bde_controls"]["mode_refusal"]["status"] == "not_sent"
                assert report["application_bytes_sent"] == 0
                assert hass.states.is_state(selector, current)

                eco = registry.async_get_entity_id(
                    "select", DOMAIN, "native_panel_bde_control_eco_level"
                )
                assert eco and (previous_eco is None or eco == previous_eco)
                previous_eco = eco
                stored = registry.async_get_entity_id(
                    "sensor", DOMAIN, "native_panel_bde_eco_selection"
                )
                comparison = registry.async_get_entity_id(
                    "sensor", DOMAIN, "native_panel_fan_level_comparison"
                )
                timer = registry.async_get_entity_id(
                    "sensor", DOMAIN, "native_panel_bde_boost_timer"
                )
                remaining = registry.async_get_entity_id(
                    "sensor", DOMAIN, "native_panel_bde_boost_remaining"
                )
                assert stored and comparison and timer and remaining
                if current == "comfort":
                    assert hass.states.is_state(eco, "unavailable")
                    for sensor in (stored, comparison, timer, remaining):
                        assert registry.async_get(sensor).disabled
                        registry.async_update_entity(sensor, disabled_by=None)
                    continue

                # The cyclic request and controller agree. Neither tells us
                # which Eco level is saved on the panel.
                check_comparison(comparison, "matching", 3)
                # The panel moves first. A request matching the old displayed
                # mode must not authorize the next step in this automation.
                await deliver(
                    frame("124000", 0x0191, b"\x03\0"), comparison, "unavailable"
                )
                assert hass.states.is_state(selector, current)
                ctx = Context(user_id=owner.id)
                await select(
                    selector, current, "bde_control_panel_conflict", context=ctx
                )
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_controls"]["panel_conflict"] == "operating_mode"
                await deliver(telemetry(2), comparison, "matching")
                try:
                    await require_mode(selector, current, ctx)
                except HomeAssistantError as error:
                    assert error.translation_key == "bde_result_missing"
                else:
                    raise AssertionError("A later update revived a refused result")

                # This time the step succeeded, but a matching direct reply
                # straddles two reads before the script consumes that result.
                interrupted = Context(user_id=owner.id)
                await select(selector, current, context=interrupted)
                packet = frame("124000", 0x0191, b"\x02\0")
                decoder = entry.runtime_data.decoder
                replies = decoder.stats.bde_mode_replies
                # The matching Eco selection gives us an HA event at which
                # to verify the partial frame before sending the remainder.
                await deliver(
                    frame("124000", 0x0196, b"\x03\0") + packet[:7], stored, "3"
                )
                assert decoder.incomplete_reading
                assert decoder.stats.bde_mode_replies == replies
                await deliver(packet[7:], comparison, "unavailable")
                assert decoder.stats.bde_mode_replies == replies + 1
                assert not decoder.incomplete_reading
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_mode_readback"] is None
                await deliver(telemetry(2), comparison, "matching")
                try:
                    await require_mode(selector, current, interrupted)
                except HomeAssistantError as error:
                    assert error.translation_key == "bde_result_missing"
                else:
                    raise AssertionError("A split reply authorized a follow-up")
                fresh = Context(user_id=owner.id)
                await select(selector, current, context=fresh)
                result = await require_mode(selector, current, fresh)
                assert result["status"] == "unchanged"
                assert not observed
                assert hass.states.is_state(eco, "3")
                assert hass.states.get(eco).attributes["stored_level"] is None
                assert hass.states.is_state(stored, "unknown")
                await select(eco, "3", "bde_control_eco_unknown")
                assert hass.states.is_state(stored, "unknown")
                try:
                    await hass.services.async_call(
                        "select",
                        "select_next",
                        {"entity_id": eco, "cycle": False},
                        blocking=True,
                    )
                except HomeAssistantError as error:
                    assert error.translation_key == "bde_control_eco_unknown"
                else:
                    raise AssertionError("Unconfirmed selection accepted")
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_controls"]["already_current"] is None
                assert report["application_bytes_sent"] == 0 and not observed

                await deliver(frame("124000", 0x0196, b"\x03\x00"), stored, "3")
                assert hass.states.get(eco).attributes["stored_level"] == 3
                assert hass.states.is_state(stored, "3")
                await select(eco, "3")
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_controls"]["already_current"] == "eco_level"
                assert report["application_bytes_sent"] == 0

                # Extra identical demand outside the cyclic sequence. The
                # fresh reply restores the display, never the older result.
                repeated = Context(user_id=owner.id)
                await select(selector, current, context=repeated)
                await deliver(frame("118000", 0x00E1, bytes([3, 0])), stored, "unknown")
                assert hass.states.is_state(eco, "3")
                assert hass.states.get(eco).attributes["stored_level"] is None
                await deliver(frame("124000", 0x0196, b"\x03\x00"), stored, "3")
                try:
                    await require_mode(selector, current, repeated)
                except HomeAssistantError as error:
                    assert error.translation_key == "bde_result_missing"
                else:
                    raise AssertionError("Extra demand preserved the old result")
                await deliver(
                    frame("224000", 0x0208, bytes.fromhex("12100080")),
                    comparison,
                    "different",
                )
                check_comparison(comparison, "different", 2)
                assert hass.states.is_state(eco, "3")
                assert hass.states.is_state(stored, "3")

                # Only the peer supplies this manual start. Even a matching
                # preset reply does not authorize an estimated countdown.
                await deliver(telemetry(3), selector, "comfort")
                assert hass.states.is_state(timer, "off")
                await deliver(frame("124000", 0x0195, bytes([30])), timer, "off")
                assert (
                    hass.states.get(timer).attributes["preset_readback_minutes"] == 30
                )
                await deliver(
                    frame("118000", 0x00E1, bytes([4, 0]))
                    + frame("118000", 0x01F8, bytes([64, 0, 0, 0])),
                    timer,
                    "active_unknown",
                )
                assert hass.states.is_state(remaining, "unknown")
                assert (
                    "duration_at_start_minutes" not in hass.states.get(timer).attributes
                )
                await deliver(frame("118000", 0x01F8, bytes(4)), timer, "off")
                assert hass.states.is_state(remaining, "0")
                report = await async_get_config_entry_diagnostics(hass, entry)
                run = report["bde_boost_last_run"]
                assert run["on_reports"] == 1
                assert run["preset_before_start_minutes"] == 30
                assert run["confirmed_start_minutes"] is None
                assert report["application_bytes_sent"] == 0
        finally:
            if entry.state is config_entries.ConfigEntryState.LOADED:
                assert await hass.config_entries.async_unload(entry.entry_id)
            for _, closed in connections:
                await closed.wait()
            await hass.async_stop(force=True)
    assert len(connections) == len(closed_cleanly) == 2
    assert not observed
    print(
        json.dumps(
            {
                "homeassistant": version("homeassistant"),
                "changes_refused": 2,
                "eco_unknown_refused": True,
                "panel_override_preflight": True,
                "split_reply_revoked_result": True,
                "eco_stored_verified": True,
                "repeated_demand_revoked_result": True,
                "passive_timing_verified": True,
                "passive_boost_verified": True,
                "fan_comparisons": ["matching", "different"],
                "connections_closed": len(connections),
                "outbound_bytes": len(observed),
            }
        )
    )


def main():
    if not __debug__ or version("homeassistant") != "2026.12.0":
        raise RuntimeError("Run with assertions enabled and Home Assistant 2026.12.0")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        components = (
            Path(__file__).resolve().parents[1] / "custom_components" / "proxon_hesp"
        )
        shutil.copytree(
            components,
            directory / "custom_components" / "proxon_hesp",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        asyncio.run(asyncio.wait_for(check(directory), 30))


if __name__ == "__main__":
    main()
