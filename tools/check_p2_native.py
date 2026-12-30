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
from datetime import UTC, datetime, timedelta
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
            frame("118000", 0x0226, struct.pack("<f", 21.25)),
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
    from custom_components.proxon_hesp.hesp.calendar import calendar_payload

    assert Path(source).is_relative_to(directory), "wrong integration checkout"

    connections = []
    closed_cleanly = []
    observed = bytearray()

    async def responder(reader, writer):
        done = asyncio.Event()
        connections.append((writer, done))
        try:
            mode = 3 if len(connections) == 1 else 2
            cooling = (mode - 2).to_bytes(2, "little")
            # One mode report and two equal words do not bracket a selection.
            # Check this independently on both sides of the HA reload.
            writer.write(
                telemetry(mode)
                + frame("118000", 0x022C, cooling)
                + frame("124000", 0x022A, cooling)
                + frame("118000", 0x022A, struct.pack("<f", 21.0))
            )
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
            assert expected_error and error.translation_key == expected_error, (
                entity,
                option,
                error.translation_key,
            )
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

    def check_comparison(entity, status, controller, *, selection_match=None):
        state = hass.states.get(entity)
        assert state.state == status
        assert state.attributes["requested_level"] == 3
        assert state.attributes["controller_level"] == controller
        if selection_match is None:
            assert "stored_level" not in state.attributes
            assert "selection_match" not in state.attributes
        else:
            assert state.attributes["stored_level"] == 3
            assert state.attributes["selection_match"] == selection_match

    async def require_result(entity, expected, context):
        return await hass.services.async_call(
            DOMAIN,
            "require_bde_result",
            {"control": entity, "expected": expected},
            context=context,
            blocking=True,
            return_response=True,
        )

    async def check_return_to_comfort(selector):
        target = registry.async_get_entity_id(
            "number", DOMAIN, "native_panel_bde_control_target"
        )
        boost = registry.async_get_entity_id(
            "switch", DOMAIN, "native_panel_bde_control_boost"
        )
        assert boost and hass.states.is_state(boost, "off")
        assert target and hass.states.is_state(target, "21.0")
        await deliver(telemetry(2), selector, "eco_winter")
        # 0227 precedes 020A in telemetry(). This one can still belong to Eco.
        await deliver(telemetry(3), selector, "comfort")
        assert hass.states.is_state(target, "unavailable")
        assert hass.states.is_state(boost, "off")
        assert hass.states.get(boost).attributes["write_blocked"]

        async def repeat_off(context):
            await hass.services.async_call(
                "switch",
                "turn_off",
                {"entity_id": boost},
                blocking=True,
                context=context,
            )

        async def set_and_check(value):
            context = Context(user_id=owner.id)
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": target, "value": value},
                blocking=True,
                context=context,
            )
            report = await async_get_config_entry_diagnostics(hass, entry)
            assert report["bde_controls"]["reservations_started"] == 0
            assert report["application_bytes_sent"] == 0 and not observed
            return await require_result(target, str(value), context)

        # HA can skip an unavailable number without raising. A follow-up
        # must still fail explicitly for that service call's context.
        try:
            await set_and_check(21.0)
        except HomeAssistantError as error:
            assert error.translation_key == "bde_result_missing"
        else:
            raise AssertionError("Previous mode's target authorized a follow-up")
        # A fresh setpoint is sufficient without 00D7. A contradictory
        # panel reply must still prevent a no-op from authorizing a follow-up.
        await deliver(frame("118000", 0x0227, struct.pack("<f", 22.5)), target, "22.5")
        assert hass.states.is_state(selector, "comfort")
        assert (await set_and_check(22.5))["status"] == "unchanged"
        await deliver(frame("124000", 0x0194, struct.pack("<f", 18.5)), target, "22.5")
        assert hass.states.get(target).attributes["panel_target_c"] == 18.5
        assert hass.states.get(target).attributes["target_comparison"] == "different"
        try:
            await set_and_check(22.5)
        except HomeAssistantError as error:
            assert error.translation_key == "bde_control_panel_conflict"
        else:
            raise AssertionError("Conflicting panel target authorized a follow-up")
        report = await async_get_config_entry_diagnostics(hass, entry)
        assert report["bde_controls"]["panel_conflict"] == "target_temperature"
        assert report["bde_controls"]["reservations_started"] == 0
        assert report["application_bytes_sent"] == 0 and not observed
        # Apply the drive observation before the next, observable setpoint edge.
        await deliver(
            frame("224000", 0x00D7, struct.pack("<ff", 5200, 5200))
            + frame("124000", 0x0195, bytes([60]))
            + frame("118000", 0x0227, struct.pack("<f", 21.0)),
            target,
            "21.0",
        )
        assert (await set_and_check(21.0))["status"] == "unchanged"
        assert hass.states.is_state(boost, "off")
        refused = Context(user_id=owner.id)
        try:
            await repeat_off(refused)
        except HomeAssistantError as error:
            assert error.translation_key == "bde_control_panel_conflict"
        else:
            raise AssertionError("Unexpected duration confirmed a repeated OFF")
        report = await async_get_config_entry_diagnostics(hass, entry)
        assert report["bde_controls"]["panel_conflict"] == "duration"
        assert report["bde_controls"]["reservations_started"] == 0
        assert report["application_bytes_sent"] == 0 and not observed
        await deliver(
            frame("124000", 0x0195, bytes([30]))
            + frame("118000", 0x0227, struct.pack("<f", 20.5)),
            target,
            "20.5",
        )
        assert (await set_and_check(20.5))["status"] == "unchanged"
        assert hass.states.is_state(selector, "comfort")
        await deliver(frame("118000", 0x0227, struct.pack("<f", 21.0)), target, "21.0")
        assert hass.states.is_state(selector, "comfort")
        retry = Context(user_id=owner.id)
        await repeat_off(retry)
        assert (await require_result(boost, "off", retry))["status"] == "unchanged"

        # No visible mode switch is needed. A rejected 020A followed by
        # Comfort in one delivery also breaks the binding to the old 0227.
        await deliver(
            frame("118000", 0x020A, b"\xff\xff") + frame("118000", 0x020A, b"\x03\x00"),
            target,
            "unavailable",
        )
        assert hass.states.is_state(selector, "comfort")
        try:
            await set_and_check(21.0)
        except HomeAssistantError as error:
            assert error.translation_key == "bde_result_missing"
        else:
            raise AssertionError("Rejected mode restored an older target")
        await deliver(frame("118000", 0x0227, struct.pack("<f", 20.5)), target, "20.5")
        assert (await set_and_check(20.5))["status"] == "unchanged"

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
                assert set(hass.states.get(selector).attributes["options"]) == {
                    "comfort",
                    "eco_winter",
                    "eco_summer",
                    "stove",
                    "off",
                }
                await select(selector, current)
                # All five modes are selectable. A conflicting direct target
                # still blocks a transition before any reservation or query.
                target = registry.async_get_entity_id(
                    "number", DOMAIN, "native_panel_bde_control_target"
                )
                await deliver(
                    frame("124000", 0x0194, struct.pack("<f", 20.5)), target, "21.0"
                )
                await select(selector, other, "bde_control_panel_conflict")
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_mode_readback"]["mode"] == current
                # Both the no-op and the refusal precede reservation, even
                # after HA reloads the same entry in another observed mode.
                assert report["bde_controls"]["reservations_started"] == 0
                assert report["bde_controls"]["handoff_rejections"] == {}
                cooling = report["bde_cooling"]
                expected = int(current == "comfort")
                assert cooling["readback"]["value"] == expected
                assert cooling["report"]["value"] == expected
                assert cooling["comparison"] is None
                assert cooling["comfort_selection_at_readback"] is None
                assert report["statistics"]["bde_cooling_replies"] == 1
                assert report["statistics"]["bde_cooling_reports"] == 1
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
                timing = snapshot["timing"]
                assert timing["receives"] > 0
                assert timing["complete_bundles"] == (
                    timing["bundles_one_callback"]
                    + timing["bundles_multiple_callbacks"]
                    + timing["bundles_unknown_callbacks"]
                )
                assert timing["timing_candidates"] == 0
                assert not observed
                assert report["bde_controls"]["panel_conflict"] == "target_temperature"
                assert report["application_bytes_sent"] == 0
                assert hass.states.is_state(selector, current)
                await deliver(
                    frame("118000", 0x0227, struct.pack("<f", 20.5)), target, "20.5"
                )
                await deliver(
                    frame("118000", 0x0227, struct.pack("<f", 21.0)), target, "21.0"
                )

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
                clock = registry.async_get_entity_id(
                    "sensor", DOMAIN, "native_panel_device_clock_check_status"
                )
                difference = registry.async_get_entity_id(
                    "sensor", DOMAIN, "native_panel_device_clock_difference"
                )
                assert stored and comparison and timer and remaining
                assert clock and difference
                if current == "comfort":
                    assert hass.states.is_state(eco, "unavailable")
                    await check_return_to_comfort(selector)
                    for sensor in (
                        stored,
                        comparison,
                        timer,
                        remaining,
                        clock,
                        difference,
                    ):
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
                    await require_result(selector, current, ctx)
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
                    await require_result(selector, current, interrupted)
                except HomeAssistantError as error:
                    assert error.translation_key == "bde_result_missing"
                else:
                    raise AssertionError("A split reply authorized a follow-up")
                fresh = Context(user_id=owner.id)
                await select(selector, current, context=fresh)
                result = await require_result(selector, current, fresh)
                assert result["status"] == "unchanged"
                assert not observed
                assert hass.states.is_state(eco, "3")
                assert hass.states.get(eco).attributes["stored_level"] is None
                assert hass.states.is_state(stored, "unknown")
                await select(eco, "3", "bde_control_eco_unknown")
                assert hass.states.is_state(stored, "unknown")
                # Exercise the new upper bound. Level 3 now has a successor.
                await deliver(frame("118000", 0x00E1, bytes([4, 0])), eco, "4")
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
                await deliver(telemetry(2), eco, "3")
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_controls"]["already_current"] is None
                assert report["application_bytes_sent"] == 0 and not observed

                await deliver(frame("124000", 0x0196, b"\x03\x00"), stored, "3")
                assert hass.states.get(eco).attributes["stored_level"] == 3
                assert hass.states.is_state(stored, "3")
                check_comparison(comparison, "matching", 3, selection_match="both")
                await select(eco, "3")
                report = await async_get_config_entry_diagnostics(hass, entry)
                assert report["bde_controls"]["already_current"] == "eco_level"
                assert report["bde_controls"]["reservations_started"] == 0
                assert report["bde_controls"]["handoff_rejections"] == {}
                assert report["application_bytes_sent"] == 0

                # Extra identical demand outside the cyclic sequence. The
                # fresh reply restores the display, never the older result.
                repeated = Context(user_id=owner.id)
                await select(eco, "3", context=repeated)
                await deliver(frame("118000", 0x00E1, bytes([3, 0])), stored, "unknown")
                assert hass.states.is_state(eco, "3")
                assert hass.states.get(eco).attributes["stored_level"] is None
                check_comparison(comparison, "matching", 3)
                await deliver(frame("124000", 0x0196, b"\x03\x00"), stored, "3")
                try:
                    await require_result(eco, "3", repeated)
                except HomeAssistantError as error:
                    assert error.translation_key == "bde_result_missing"
                else:
                    raise AssertionError("Extra demand preserved the old result")
                await deliver(
                    frame("224000", 0x0208, bytes.fromhex("12100080")),
                    comparison,
                    "different",
                )
                check_comparison(
                    comparison, "different", 2, selection_match="request_only"
                )
                assert hass.states.is_state(eco, "3")
                assert hass.states.is_state(stored, "3")

                # Only the peer supplies this manual start. Even a matching
                # preset reply does not authorize an estimated countdown.
                await deliver(telemetry(3), selector, "comfort")
                await deliver(
                    frame("118000", 0x0227, struct.pack("<f", 21.0)),
                    target,
                    "21.0",
                )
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

                # Check that a later invalid weekday cannot refresh the clock.
                # The calendar comparison works without clock sync permissions.
                assert hass.states.is_state(clock, "not_checked")
                earlier = datetime.now(UTC) - timedelta(days=2)
                valid = frame("224000", 0x032E, calendar_payload(earlier))
                invalid = frame("224000", 0x032E, bytes.fromhex("0cc02202"))
                assert hass.states.is_state(difference, "unavailable")
                await deliver(valid, clock, "device_behind")
                prior = hass.states.get(clock).attributes
                assert prior["last_device_local"] == earlier.strftime("%Y-%m-%dT%H:%M")
                assert (
                    int(hass.states.get(difference).state)
                    == prior["last_device_minus_ha_minutes"]
                )
                await deliver(invalid, clock, "invalid_calendar")
                assert hass.states.is_state(difference, "unavailable")
                latest = hass.states.get(clock).attributes
                assert latest["last_comparison_utc"] == prior["last_comparison_utc"]
                assert latest["last_device_local"] == prior["last_device_local"]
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
                "mode_conflicts_refused": 2,
                "eco_unknown_refused": True,
                "panel_override_preflight": True,
                "split_reply_revoked_result": True,
                "eco_stored_verified": True,
                "eco_comparison_attributes_verified": True,
                "repeated_demand_revoked_result": True,
                "comfort_target_after_mode_verified": True,
                "boost_target_after_mode_verified": True,
                "boost_preset_conflict_verified": True,
                "fresh_target_without_drive_verified": True,
                "conflicting_target_refused": True,
                "passive_timing_verified": True,
                "passive_clock_history_verified": True,
                "cooling_comparison_without_permission": True,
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
