"""HA receiver lifetime and panel operations, on a memory writer only."""

import asyncio
import hashlib
import struct
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import bde_session, const
from custom_components.proxon_hesp.coordinator import ProxonRuntime
from custom_components.proxon_hesp.hesp import bde_window, transport
from custom_components.proxon_hesp.hesp.checksum import checksum
from custom_components.proxon_hesp.hesp.decoder import Reading


def wire(data):
    body = bytes.fromhex(data)
    return body + checksum(body).to_bytes(2, "little")


@pytest.fixture(name="panel")
async def panel_fixture(monkeypatch, hass, tmp_path):
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    runtime = ProxonRuntime(hass, "panel.test", 4196, p2_reference_display=True)
    entry = SimpleNamespace(
        state=ConfigEntryState.LOADED,
        entry_id="test_panel",
        unique_id="panel",
        pref_disable_new_entities=False,
        title="Panel",
        disabled_by=None,
        runtime_data=runtime,
        data={
            "host": runtime.host,
            "port": runtime.port,
            const.CONF_PROFILE: const.PROFILE,
        },
        options={
            const.CONF_P2_REFERENCE_DISPLAY: True,
            const.BDE_CONTROL_OPTIONS["target"]: True,
        },
    )
    monkeypatch.setattr(hass.config_entries, "async_get_entry", lambda ident: entry)
    er.async_get(hass).async_get_or_create(
        "number",
        const.DOMAIN,
        f"panel_{const.BDE_CONTROL_OPTIONS['target']}",
        config_entry=entry,
        disabled_by=None,
    )
    await runtime._bde_session.open(entry)
    runtime.configure_bde_controls(frozenset({"target"}))
    runtime.connected = True
    writer = Mock()
    writer.is_closing.return_value = False
    writer.transport.get_write_buffer_size.return_value = 0
    sock = object()
    writer.get_extra_info.return_value = sock
    monkeypatch.setattr(bde_session, "select", Mock(return_value=([], [sock], [])))
    monkeypatch.setattr(transport, "select", Mock(return_value=([], [], [])))
    runtime._set_writer(writer)
    runtime._reader = transport.ReceiptReader()
    for k, v in {
        "operating_mode": "comfort",
        "intensive_ventilation": False,
        "fan_level": 3,
        "compressor_rpm": 0.0,
        "raw_006c": "25000000",
        "room_temperature": 21.3,
        "target_temperature": 21.0,
    }.items():
        runtime.values[k] = (Reading(k, v), time.monotonic())

    # A complete synthetic P2-shaped cycle. Use a distinct fingerprint but
    # run the real parser, timing, direct reply, confirmation and runtime code.
    cycle = [wire(f"224000{i:02x}3000000200") for i in range(98)]
    for i, body in {
        0: "224000d90200000800000000",
        1: "108000df020000041c00",
        34: "2240001c0500000800000000",
        53: "11800027020000080000a841",
        59: "1180000a020000040300",
        66: "22400008020000081a100080",
        67: "118000f80100000800000000",
        69: "118000e1000000040300",
        76: "224000d700000010" + struct.pack("<ff", 5200, 5200).hex(),
        97: "108000d9020000040100",
    }.items():
        cycle[i] = wire(body)
    # Include the two complete fan reports in the initial Comfort snapshot.
    for data in (cycle[66], cycle[76]):
        stamp = time.monotonic()
        runtime._capture_data(data, stamp)
        for reading in runtime.decoder.feed(data):
            runtime.values[reading.key] = (reading, stamp)
    ident = b"".join(f[:-2] if f[0] == 16 else f[:8] for f in cycle)
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(ident).hexdigest())
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(
        bde_session, "time", SimpleNamespace(monotonic=lambda: clock.now)
    )

    # This synchronous replay jumps directly to the next packet. Drive the
    # scheduled send first, at the same offset as the async receiver fixture.
    session = runtime._bde_session
    schedule = session._schedule_turnaround

    def advance_serial_clock(action, writer, frame, reserved):
        schedule(action, writer, frame, reserved)
        session._turnaround.cancel()
        clock.now = reserved + 0.005
        session._send_reserved(action, writer, frame, reserved)

    monkeypatch.setattr(session, "_schedule_turnaround", advance_serial_clock)

    def feed(at, data, elapsed=0.001):
        clock.now = at
        if lead := runtime._bde_session._lead:
            lead.timer.cancel()
            lead.sample()
        runtime._capture_data(data, at)
        if elapsed is not None:
            runtime._bde_session.processed(elapsed)

    def simulate(end=8, *, before=None, after=None, missing=False, processing=None):
        processing = processing or {}
        for i in range(end * 98 + 2):
            turn, index = divmod(i, 98)
            at = 100 + (i // 2 * 100 + i % 2 * 80) / 1000
            if (turn, index) == (5, 0) and before:
                before()
            if (turn, index) == (6, 0) and after:
                after()
            if turn == 5:
                cycle[53] = wire("11800027020000080000a441")
            feed(at, cycle[index], processing.get((turn, index), 0.001))
            if (
                index == 0
                and turn in (4, 5, 6)
                and runtime._bde_session.pending
                and not runtime._bde_session.pending.done()
            ):
                direct = {
                    4: "12400094010000080000a841",
                    5: "13c0009401000000",
                    6: "12400094010000080000a441",
                }
                if not (missing and turn == 6):
                    feed(at + 0.021, wire(direct[turn]))

    try:
        yield runtime, writer, entry, simulate
    finally:
        await runtime._bde_session.close()


async def begin(rt):
    task = asyncio.create_task(rt.async_bde_control("target", 20.5))
    async with asyncio.timeout(5):
        while rt._bde_session._action is None:
            if task.done():
                await task
                pytest.fail("No active panel transaction")
            await asyncio.sleep(0)
    return task


@pytest.mark.parametrize("turn", [4, 5, 6], ids=["read", "set", "readback"])
@pytest.mark.parametrize("duration", [None, -1.0, float("nan"), 0.014, 0.020, 0.5])
async def test_slow_or_missing_processing_sample_cannot_authorize_output(
    panel, turn, duration
):
    rt, writer, _, simulate = panel
    session = rt._bde_session
    task = await begin(rt)
    # Delay only the request preceding the trigger. Its simulated response
    # still arrives exactly 20 ms later, with an empty socket and buffer.
    simulate(processing={(turn - 1, 97): duration})
    with pytest.raises(HomeAssistantError):
        await task
    assert writer.write.call_count == turn - 4
    assert session.status == ("unconfirmed" if turn == 6 else "aborted")
    assert session.blocked is (turn == 6)


async def test_real_runtime_confirms_only_after_readback(panel):
    rt, writer, _, simulate = panel
    task = await begin(rt)
    simulate(processing={(4, 96): 0.020, (4, 97): 0.013999})
    await task
    sent = [args.args[0].hex() for args in writer.write.call_args_list]
    assert sent == [
        "10400094010000040100cf60",
        "31400094010000080000a441522f",
        "10400094010000040100cf60",
    ]
    assert rt.application_bytes_sent == 38
    assert rt._bde_session.diagnostics()["settings_confirmed"] == 1
    assert rt._bde_session.pending is None
    assert rt.get("target_temperature").value == 21.0  # No optimistic update.


@pytest.mark.parametrize(
    "reason",
    [
        "closed",
        "revoked",
        "endpoint",
        "profile",
        "queue",
        "options",
        "cancel",
        "unload",
        "clock",
    ],
)
async def test_inflight_revocation_before_setting(panel, reason):
    rt, writer, entry, simulate = panel
    task = await begin(rt)

    def change():
        if reason == "closed":
            rt._set_writer(None)
        if reason == "revoked":
            rt.configure_bde_controls(frozenset())
        if reason == "endpoint":
            entry.data["host"] = "changed.test"
        if reason == "profile":
            rt.configure_p2_reference_display(False)
        if reason == "queue":
            writer.transport.get_write_buffer_size.return_value = 10
        if reason == "options":
            entry.options[const.BDE_CONTROL_OPTIONS["target"]] = False
        if reason == "cancel":
            task.cancel()
        if reason == "unload":
            entry.state = ConfigEntryState.UNLOAD_IN_PROGRESS
        if reason == "clock":
            rt._clock_pending = asyncio.get_running_loop().create_future()

    simulate(before=change)
    with pytest.raises(
        asyncio.CancelledError if reason == "cancel" else HomeAssistantError
    ):
        await task
    assert writer.write.call_count == 1 and writer.write.call_args.args[0][0] == 16
    assert rt._bde_session.status == "aborted"
    assert rt._bde_session.pending is None


@pytest.mark.parametrize("reason", ["missing", "disconnect", "io"])
async def test_uncertain_result_never_retries(panel, reason):
    rt, writer, _, simulate = panel
    task = await begin(rt)
    if reason == "io":
        writer.write.side_effect = [None, ConnectionError()]
    simulate(
        after=(lambda: rt._set_writer(None)) if reason == "disconnect" else None,
        missing=reason == "missing",
    )
    with pytest.raises(HomeAssistantError) as error:
        await task
    assert error.value.translation_key == "bde_control_unconfirmed"
    assert sum(c.args[0][0] == 0x31 for c in writer.write.call_args_list) == 1
    assert rt._bde_session.status == "unconfirmed"
    assert rt._bde_session.confirmed == 0


async def test_no_background_actions_clock_races_or_duplicate_commands(panel):
    rt, writer, _, simulate = panel
    simulate()
    await rt.async_bde_control("target", 21.0)
    for key, value in (("mode", "eco_winter"), ("target", 22.25), ("019D", 3)):
        with pytest.raises(HomeAssistantError):
            await rt.async_bde_control(key, value)
    task = await begin(rt)
    with pytest.raises(HomeAssistantError) as error:
        await rt.async_bde_control("target", 21.0)
    assert error.value.translation_key == "bde_control_busy"
    with pytest.raises(HomeAssistantError):
        await rt.sync_clock()
    with pytest.raises(HomeAssistantError):
        await rt.async_bde_control("target", 20.5)
    await rt.stop()
    with pytest.raises(HomeAssistantError):
        await task
    writer.write.assert_not_called()


async def test_first_read_deadline_stops_without_a_command(panel, monkeypatch):
    rt, writer, _, _ = panel
    session = rt._bde_session
    monkeypatch.setattr(bde_session.PanelChange, "latest_pre_read", lambda _: 100)
    with pytest.raises(HomeAssistantError) as error:
        await rt.async_bde_control("target", 20.5)
    assert error.value.translation_key == "bde_control_no_window"
    assert session.command_status() == ("aborted", "target")
    assert session.command_attributes()["abort_reason"] == "no_window"
    assert not session.blocked and session.pending is None
    writer.write.assert_not_called()


async def test_silence_expires_and_cleans_up(panel, monkeypatch):
    rt, writer, _, _ = panel
    monkeypatch.setattr(bde_session, "TIMEOUT", 0)
    with pytest.raises(HomeAssistantError):
        await rt.async_bde_control("target", 20.5)
    assert rt._bde_session.pending is None
    writer.write.assert_not_called()


@pytest.mark.parametrize(
    "reason", ["unread", "socket", "deferred", "room", "valve", "stale"]
)
async def test_no_delayed_or_out_of_context_settings(panel, reason):
    rt, writer, _, simulate = panel
    task = await begin(rt)

    def change():
        if reason == "unread":
            bde_session.select.return_value = ([1], [1], [])
        if reason == "socket":
            writer.get_extra_info.return_value = None
        if reason == "deferred":
            writer.transport.get_write_buffer_size.side_effect = [0, 0, 5]
        if reason == "room":
            rt.values["room_temperature"] = (
                Reading("room_temperature", 61.0),
                time.monotonic(),
            )
        if reason == "valve":
            rt.values["raw_006c"] = (Reading("raw_006c", "ffffffff"), time.monotonic())
        if reason == "stale":
            rt.values.pop("raw_006c")

    simulate(before=change)
    with pytest.raises(HomeAssistantError):
        await task
    if reason == "deferred":
        writer.transport.abort.assert_called_once()
        assert rt._bde_session.status == "unconfirmed"
    else:
        assert writer.write.call_count == 1 and writer.write.call_args.args[0][0] == 16
        assert rt._bde_session.status == "aborted"


@pytest.mark.parametrize("reason", ["cancel", "io", "disconnect", "no-readback"])
async def test_uncertain_set_blocks_panel_and_clock_even_after_reopen(panel, reason):
    rt, writer, entry, simulate = panel
    task = await begin(rt)
    if reason == "io":
        writer.write.side_effect = [None, ConnectionError()]
    callbacks = {"cancel": task.cancel, "disconnect": lambda: rt._set_writer(None)}
    simulate(after=callbacks.get(reason), missing=reason == "no-readback")
    with pytest.raises(
        asyncio.CancelledError if reason == "cancel" else HomeAssistantError
    ):
        await task
    writer.write.reset_mock()
    rt._set_writer(writer)
    if reason == "disconnect":
        # As in _run, the receiver announces a connection only after opening
        # the stream. Its previous samples cannot return with the writer.
        assert not rt.connected and not rt.values
        rt.connected = True
    session = rt._bde_session
    assert session.blocked and session.status == "unconfirmed"
    op = session.diagnostics()["operation_id"]
    assert op
    await session.close()
    session = rt._bde_session = bde_session.BdeSession(rt, True)
    await session.open(entry)
    rt.configure_bde_controls(frozenset({"target"}))
    assert session.diagnostics()["operation_id"] == op
    assert session.diagnostics()["missing_confirmation"] == (
        "acknowledgement" if reason == "io" else "readback"
    )
    assert session.blocked and session.status == "unconfirmed"
    for operation in (rt.sync_clock(), rt.async_bde_control("target", 20.5)):
        with pytest.raises(HomeAssistantError) as error:
            await operation
        assert error.value.translation_key == "bde_control_blocked"
    writer.write.assert_not_called()


async def test_configuration_identity_change_during_pre_read_aborts(panel):
    rt, writer, entry, simulate = panel
    task = await begin(rt)
    simulate(before=lambda: setattr(entry, "unique_id", "replacement"))
    with pytest.raises(HomeAssistantError) as error:
        await task
    assert error.value.translation_key == "bde_control_aborted"
    assert rt._bde_session.journal.record.status == "aborted"
    assert writer.write.call_count == 1 and writer.write.call_args.args[0][0] == 16


async def test_noop_preserves_history_and_never_reserves(panel):
    rt, writer, _, _ = panel
    await rt.async_bde_control("target", 21.0)
    assert rt._bde_session.diagnostics()["already_current"] == "target"
    assert rt._bde_session.journal.record is None
    writer.write.assert_not_called()


async def test_capture_is_continuous_across_a_control_operation(panel):
    rt, _, _, simulate = panel
    rt.capture.start()
    try:
        task = await begin(rt)
        simulate()
        await task
        assert rt.capture.reason == "recording"
        assert len(rt.capture.chunks) == 8 * 98 + 2 + 3
    finally:
        rt.capture.stop()
