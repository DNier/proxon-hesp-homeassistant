"""Verify the received stream across native HA boost calls, without a gateway."""

import asyncio
import json
import struct

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests import test_bde_ha_boost_transitions, test_bde_ha_replay
from tests.test_bde_control_entities import GRANTS, edit
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ, BoostChange
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import BOOST, COMFORT, frame, reply
from tests.test_operating_telemetry import HEATING, STOPPED
from tests.test_p2_capture_retention import mark, options
from tools import verify_bde_boost


async def prepare(change):
    async with asyncio.timeout(5):
        while change.session._action is None:
            if change.task.done():
                await change.task
                pytest.fail("No switch action started")
            await asyncio.sleep(0)
        for _ in range(4):
            await change.rotation(change.before)


async def capture_trial(hass, monkeypatch, tmp_path, *, interrupted):
    """Keep both operation IDs across a no-op, never across a reversal."""
    hass.config.config_dir = str(tmp_path)
    # Include actual decoded speed frames for the three diagnostic exports.
    regular = test_bde_ha_replay.cycle

    def with_speeds(state):
        frames = regular(state)
        rpm = 2450 if state.boost else 1740
        frames[73] = frame("224000", 0xC9, struct.pack("<ff", rpm, rpm + 20))
        return frames

    for module in (test_bde_ha_replay, test_bde_ha_boost_transitions):
        monkeypatch.setattr(module, "cycle", with_speeds)
    async with replay(hass, monkeypatch, COMFORT, timers=True) as peer:
        session, writer, receive = peer
        # Establish a normal flag interval after the bundled startup input.
        for i, raw in enumerate(with_speeds(COMFORT)):
            await receive(100 + (i // 2 * 100 + i % 2 * 80) / 1000, raw)
        exports = [await async_get_config_entry_diagnostics(hass, session.entry)]
        prior = None
        receipts = {}
        for before, after, key in [(COMFORT, BOOST, "on"), (BOOST, COMFORT, "off")]:
            change = BoostChange(hass, *peer, before, after, prior=prior)
            if prior is None:
                change.turn = 1
            try:
                async with asyncio.timeout(5):
                    await prepare(change)
                    await change.rotation(before, PRESET, reply(0x195, 30))
                    await change.rotation(before, READ, reply(0x19A, before.boost))
                    await change.rotation(change.lagging, change.command, ACK)
                    await change.rotation(after, READ, reply(0x19A, after.boost))
                    await change.task
            finally:
                change.task.cancel()
                await asyncio.gather(change.task, return_exceptions=True)
            await change.rotation(after)
            report = await async_get_config_entry_diagnostics(hass, session.entry)
            exports.append(report)
            controls = report["bde_controls"]
            proof = report["bde_boost_operations"][key]
            assert controls["status"] == "confirmed"
            assert controls["operation_id"] == proof["operation_id"]
            assert proof["readback"] is after.boost
            assert proof["ms_from_set"]["confirmed"] == 8700
            assert [
                row["controller"] for row in report["bde_boost_fan_response"][key]
            ] == [before.level, before.level, after.level, after.level]
            receipts[key] = proof
            await hass.services.async_call(
                "switch", "turn_" + key, {"entity_id": change.entity}, blocking=True
            )
            expected = {"off": proof} if interrupted and key == "off" else receipts
            assert session.runtime.diagnostics()["bde_boost_operations"] == expected
            assert set(report["bde_boost_fan_response"]) == set(expected)
            if interrupted and key == "on":
                # Direct replies show OFF and ON before the next cyclic flag.
                next_rotation = 100 + change.turn * 4.9
                await change.receive(next_rotation - 0.015, reply(0x19A, False))
                await change.receive(next_rotation - 0.005, reply(0x19A, True))
            prior = change
        assert receipts["on"]["operation_id"] != receipts["off"]["operation_id"]
        assert session.confirmed == session.attempted == 2
        assert writer.write.call_count == 8
        assert session.sent_bytes == 94
    return exports


@pytest.mark.parametrize("interrupted", [False, True])
async def test_two_confirmed_switches_on_one_ha_receiver(
    hass, monkeypatch, tmp_path, interrupted, capsys
):
    exports = await capture_trial(hass, monkeypatch, tmp_path, interrupted=interrupted)
    paths = [tmp_path / f"{step}.json" for step in ("before", "on", "off")]
    for path, data in zip(paths, exports, strict=True):
        await hass.async_add_executor_job(
            path.write_text, json.dumps({"data": data}, default=str)
        )
    result = await hass.async_add_executor_job(
        verify_bde_boost.main, list(map(str, paths))
    )
    output = capsys.readouterr().out.strip()
    if interrupted:
        assert output == "incomplete series"
        assert result == 1
    else:
        assert output == "consistent_measurements panel_check_separate"
        assert result == 0


async def operate(change, outcome, markers):
    """Keep the caller's recording open across preparation and completion."""
    await prepare(change)
    markers.append(await mark(change.hass, change.session.entry))
    if outcome == "revoked":
        await edit(change.hass, change.session.entry, {GRANTS["boost"]: False})
        await change.rejected()
        change.writer.write.assert_not_called()
    elif outcome == "conflict":
        await change.rotation(change.before, PRESET, reply(0x195, 60))
        await change.rejected()
    elif outcome == "unconfirmed":
        await change.set_once()
        await change.rotation(change.lagging, READ, reply(0x19A, change.before.boost))
        await change.rejected("readback")
    elif outcome == "disconnect":
        await change.early_readback()
        await change.receive(100 + change.turn * 4.9, None)
        await change.rejected("cyclic_values")
    else:
        assert outcome == "confirmed"
        await change.early_readback()
        await change.rotation(change.after, converging=True)
        await change.confirmed()


@pytest.mark.parametrize(
    ("before", "after"), [(COMFORT, BOOST), (BOOST, COMFORT)], ids=["on", "off"]
)
@pytest.mark.parametrize(
    "outcome", ["revoked", "conflict", "unconfirmed", "disconnect", "confirmed"]
)
async def test_manual_and_event_recordings_span_boost_service(
    hass, monkeypatch, tmp_path, before, after, outcome
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before, timers=True) as (
        session,
        writer,
        feed,
    ):
        entry = session.entry
        await options(hass, entry)
        button = er.async_get(hass).async_get_entity_id(
            "button", DOMAIN, "panel_capture_start"
        )
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )
        received = []

        async def receive(at, raw):
            if raw is not None:
                received.append(raw)
            await feed(at, raw)

        # A recorded compressor transition starts a real automatic window
        # with prehistory. The compressor is stopped before the service call.
        await receive(100.01, STOPPED)
        await receive(100.02, HEATING)
        await receive(100.03, STOPPED)
        markers = [await mark(hass, entry)]
        runtime = entry.runtime_data
        automatic = runtime.event_capture
        events = automatic.export()["events"]
        assert [row["type"] for row in events] == [
            "compressor_started",
            "compressor_stopped",
        ]
        timers = (runtime.capture.timer, automatic.capture.timer)
        change = BoostChange(hass, session, writer, receive, before, after)
        change.turn = 1  # Start the first synthetic rotation after the prehistory.
        try:
            await operate(change, outcome, markers)
        finally:
            change.task.cancel()
            await asyncio.gather(change.task, return_exceptions=True)

        if outcome != "disconnect":
            # Both windows must keep receiving after journal completion.
            await receive(100 + change.turn * 4.9, HEATING)
        assert writer.write.call_args_list == change.expected
        writer.writelines.assert_not_called()
        assert entry.runtime_data is runtime
        report = await async_get_config_entry_diagnostics(hass, entry)
        if outcome == "confirmed":
            key = "on" if after.boost else "off"
            proof = report["bde_boost_operations"][key]
            assert proof["operation_id"] == session.journal.record.operation_id
            assert proof["previous"] is before.boost
            assert proof["readback"] is after.boost
            assert proof["preset_minutes"] == 30
            # The readback arrived one rotation before the final stage.
            assert proof["ms_from_set"] == {
                "preset": -9779,
                "previous": -4879,
                "acknowledgement": 21,
                "flag": 3380,
                "readback": 4921,
                "confirmed": 13600,
            }
        else:
            assert report["bde_boost_operations"] is None
        manual, event = report["capture"], report["event_capture"]
        assert manual["observations"] == markers
        assert event["capture_count"] == 1
        windows = [manual, event]
        if outcome == "disconnect":
            assert all(timer.cancelled() for timer in timers)
            assert manual["status"] == event["completion_reason"] == "disconnected"
            assert event["status"] == "ready"
            assert event["events"] == events
            assert event["passive_capture"] is None
        else:
            assert timers == (runtime.capture.timer, automatic.capture.timer)
            assert all(not timer.cancelled() for timer in timers)
            assert manual["status"] == event["status"] == "recording"
            assert event["events"][:-1] == events
            assert event["events"][-1]["type"] == "compressor_started"
            windows.append(event["passive_capture"])
        # Direct replies and ACKs are received data. Local outgoing requests
        # must neither enter these recordings nor displace passive telemetry.
        for window in windows:
            assert window["bytes"] == sum(map(len, received))
            assert [bytes.fromhex(row["hex"]) for row in window["chunks"]] == received
