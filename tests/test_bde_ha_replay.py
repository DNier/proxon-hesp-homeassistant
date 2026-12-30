"""Replay a native HA boost service call through the receiver without a socket."""

import asyncio
import hashlib
import struct
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import (
    bde_session,
    capture,
    coordinator,
    event_capture,
)
from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp import bde_window, transport
from tests.test_bde_control_entities import GRANTS, REF, create_entry, ids
from tests.test_bde_transaction import (
    BOOST,
    COMFORT,
    NEXT,
    TRIGGER,
    frame,
    query,
    reply,
)


def cycle(state):
    """Populate the regular telemetry slots in a synthetic 98-frame rotation."""
    frames = [frame("224000", 0x3000 + i, b"\0") for i in range(98)]
    frames[0] = TRIGGER
    frames[1] = NEXT
    frames[31] = frame("224000", 0x6C, b"\x25\0\0\0")
    rpm = 2450 if state.boost else 1740
    frames[74] = frame("224000", 0xC9, struct.pack("<ff", rpm, rpm + 20))
    frames[97] = frame("108000", 0x2D9, b"\x01\0")
    for pos, (_, raw) in zip(
        (34, 53, 59, 66, 67, 69, 76), state.telemetry(), strict=True
    ):
        frames[pos] = raw
    return frames


@asynccontextmanager
async def replay(
    hass, monkeypatch, before, *, timers=False, prior_boost=None, grant="boost"
):
    # Only the fingerprint of the synthetic traffic differs from a field cycle.
    initial = cycle(before)
    ident = b"".join(f[:-2] if f[0] == 0x10 else f[:8] for f in initial)
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(ident).hexdigest())
    reader = transport.ReceiptReader()
    writer = Mock()
    writer.is_closing.return_value = False
    writer.transport.get_write_buffer_size.return_value = 0
    sock = object()
    writer.get_extra_info.return_value = sock
    monkeypatch.setattr(bde_session, "select", Mock(return_value=([], [sock], [])))
    monkeypatch.setattr(transport, "select", Mock(return_value=([], [], [])))
    now = 100.0
    monkeypatch.setattr(bde_session, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(transport, "time", bde_session.time)
    # Delivery age must use the same clock even without optional timer entities.
    monkeypatch.setattr(coordinator, "time", bde_session.time)
    # Recording windows and edge detection use the same receipt timestamps.
    monkeypatch.setattr(capture, "time", bde_session.time)
    monkeypatch.setattr(event_capture, "time", bde_session.time)

    # A passive export also checks UTC drift against this simulated clock.
    class CaptureDateTime(datetime):
        @classmethod
        def now(cls, tz):
            return cls.fromtimestamp(1_700_000_000 + now, tz)

    monkeypatch.setattr(capture, "datetime", CaptureDateTime)
    monkeypatch.setattr(event_capture, "datetime", CaptureDateTime)
    # A simulated rotation takes 4.9 s on both clocks. Real pytest runtime
    # would otherwise break the passive series at every 80 ms interval.
    monkeypatch.setattr(bde_session, "wall_time", lambda: 1_700_000_000 + now)

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        writer_callback(writer)
        reader.feed_data(b"".join(initial))
        yield reader

    monkeypatch.setattr(coordinator, "open_receiver", receiver)
    entry = create_entry(hass, {REF: True, GRANTS[grant]: True})
    if prior_boost is not None:
        # Simulate a restart after reservation, before recording the outcome.
        old = BdeJournal()
        await old.open(hass, entry)
        await old.reserve(entry, "boost", prior_boost, not prior_boost)
    if timers:
        for key in ("bde_boost_timer", "bde_boost_remaining"):
            er.async_get(hass).async_get_or_create(
                "sensor", DOMAIN, f"panel_{key}", config_entry=entry, disabled_by=None
            )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data

    session = runtime._bde_session
    schedule = session._schedule_turnaround

    scheduled = None

    def reserve_slot(action, writer, frame, reserved):
        nonlocal scheduled
        schedule(action, writer, frame, reserved)
        session._turnaround.cancel()
        scheduled = action, writer, frame, reserved

    monkeypatch.setattr(session, "_schedule_turnaround", reserve_slot)

    async def receive(at, raw, *, final=False):
        nonlocal now, scheduled
        now = at
        # Virtual time advances directly to a delivery. Exercise the final
        # timer callback before the receiver acquires those bytes.
        if raw is not None and (lead := runtime._bde_session._lead):
            lead.timer.cancel()
            lead.sample()
        if raw is None:
            disconnected = asyncio.Event()
            unsubscribe = runtime.listen(
                lambda: None if runtime.connected else disconnected.set()
            )
            try:
                reader.feed_eof()
                async with asyncio.timeout(2):
                    await disconnected.wait()
            finally:
                unsubscribe()
            return
        decoder = runtime.decoder
        expected = decoder.stats.bytes_received + len(raw)
        reader.feed_data(raw)
        if final:
            # Deliver EOF before HA resumes. Disconnect replaces the decoder.
            reader.feed_eof()
        # One isolated receive per trigger or reply, including the real decoder.
        await asyncio.sleep(0)
        assert decoder.stats.bytes_received == expected
        # The receiver timestamps the trigger before the serial timer fires.
        if scheduled is not None:
            action, output, frame, reserved = scheduled
            scheduled = None
            now = reserved + 0.005
            with monkeypatch.context() as tick:
                tick.setattr(bde_session.time, "monotonic", lambda: now)
                session._send_reserved(action, output, frame, reserved)
        if final:
            assert not runtime.connected
        else:
            assert runtime.decoder is decoder

    try:
        writer.write.assert_not_called()
        yield runtime._bde_session, writer, receive
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("before", "after", "interrupted", "prior_conflict"),
    [
        (COMFORT, BOOST, False, False),
        (BOOST, COMFORT, False, False),
        (BOOST, COMFORT, False, True),
        (COMFORT, BOOST, True, False),
    ],
    ids=(
        "turn-on",
        "turn-off",
        "turn-off-after-preset-conflict",
        "panel-change-before-set",
    ),
)
async def test_boost_service_replay(
    hass, monkeypatch, tmp_path, before, after, interrupted, prior_conflict
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before, timers=True) as (
        session,
        writer,
        receive,
    ):
        registry = er.async_get(hass)
        status = registry.async_get_entity_id("sensor", DOMAIN, "panel_bde_boost_timer")
        minutes = registry.async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_boost_remaining"
        )
        assert hass.states.is_state(status, "active_unknown" if before.boost else "off")
        assert hass.states.is_state(minutes, "unknown" if before.boost else "0")
        entity = ids(hass)["boost"]
        desired = "on" if after.boost else "off"
        initial = "on" if before.boost else "off"
        assert hass.states.is_state(entity, initial)
        if prior_conflict:
            # An actual change checks 0195 again before it can send 019A.
            await receive(100, reply(0x195, 60))

        async def command():
            await hass.services.async_call(
                "switch", f"turn_{desired}", {"entity_id": entity}, blocking=True
            )

        exchanges = {
            4: (query(0x195), reply(0x195, 30)),
            5: (query(0x19A), reply(0x19A, before.boost)),
            6: (frame("314000", 0x19A, bytes([after.boost])), frame("13c000", 0x19A)),
            7: (query(0x19A), reply(0x19A, after.boost)),
        }
        expected = []
        task = asyncio.create_task(command())
        try:
            async with asyncio.timeout(5):
                # The session reserves its slot before journal persistence.
                while session._action is None:
                    if task.done():
                        await task
                        pytest.fail("Service finished without starting a transaction")
                    await asyncio.sleep(0)
                assert session.pending is not None
                for turn in range(6 if interrupted else 8):
                    state = before
                    if interrupted and turn == 5:
                        state = after
                    elif turn == 6:
                        # Demand changes immediately but 0208 is still one turn behind.
                        state = replace(after, controller=before.level)
                    elif turn == 7:
                        state = after
                    for index, raw in enumerate(cycle(state)):
                        at = (
                            100
                            + turn * 4.9
                            + (index // 2 * 100 + index % 2 * 80) / 1000
                        )
                        await receive(at, raw)
                        if index == 0 and turn in exchanges:
                            request, response = exchanges[turn]
                            expected.append(call(request))
                            assert writer.write.call_args_list == expected
                            await receive(at + 0.021, response)
                        if (turn, index) == (6, 1):
                            # A SET acknowledgement is not passive state feedback.
                            assert hass.states.is_state(entity, initial)
                        if (turn, index) in ((7, 1), (7, 69)):
                            assert hass.states.is_state(entity, desired)
                            assert not task.done()
                            assert not session.pending.done()
                            if after.boost:
                                assert hass.states.is_state(status, "active_unknown")
                                assert hass.states.is_state(minutes, "unknown")
                if interrupted:
                    with pytest.raises(HomeAssistantError) as error:
                        await task
                    assert error.value.translation_key == "bde_control_aborted"
                    assert session.attempted == session.confirmed == 0
                else:
                    await task
                    assert session.attempted == session.confirmed == 1
                assert session.pending is None
                assert hass.states.is_state(entity, desired)
                # Repeating the current setting must not even perform a pre-read.
                await command()
                assert writer.write.call_args_list == expected
                if interrupted:
                    assert hass.states.is_state(status, "active_unknown")
                    assert hass.states.is_state(minutes, "unknown")
                elif not after.boost:
                    assert hass.states.is_state(status, "off")
                    assert hass.states.is_state(minutes, "0")
                else:
                    assert hass.states.is_state(status, "active_estimated")
                    assert hass.states.is_state(minutes, "30")
                    assert (
                        hass.states.get(status).attributes["duration_at_start_minutes"]
                        == 30
                    )
                    # Measure from the first observed ON, not the later confirmation.
                    start = 100 + 6 * 4.9 + 3.38
                    active = cycle(BOOST)[67]
                    for second in range(10, 1801, 5):
                        await receive(start + second, active)
                        if second == 10:
                            await receive(start + second + 1, reply(0x195, 30))
                        if second < 1800:
                            assert hass.states.is_state(minutes, str(30 - second // 60))
                        else:
                            assert hass.states.is_state(status, "active_unknown")
                            assert hass.states.is_state(minutes, "unknown")
                    assert hass.states.is_state(
                        registry.async_get_entity_id(
                            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
                        ),
                        "on",
                    )
                    await receive(start + 1805, cycle(COMFORT)[67])
                    assert hass.states.is_state(status, "off")
                    assert hass.states.is_state(minutes, "0")
                    # The accepted HA preset belongs to the original start even
                    # after a second duration reply and expiry of the estimate.
                    assert session.runtime.diagnostics()["bde_boost_last_run"] == {
                        "on_reports": 361,
                        "first_on_to_first_off_s": 1805,
                        "first_on_to_last_on_s": 1800,
                        "preceding_off_to_first_off_s": 1809.9,
                        "longest_flag_interval_s": 5.1,
                        "preset_before_start_minutes": 30,
                        "confirmed_start_minutes": 30,
                        "preset_replies_during_run": 1,
                        "unmapped_presets_during_run": 0,
                    }
                    assert writer.write.call_args_list == expected
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def read_selection(hass, session, user, key="boost_preset"):
    return hass.services.async_call(
        DOMAIN,
        f"read_bde_{key}",
        {"config_entry_id": session.entry.entry_id},
        context=Context(user_id=user.id),
        blocking=True,
        return_response=True,
    )


async def await_query(session, writer, receive, task, state, point, *, withheld=False):
    while session._action is None:
        if task.done():
            await task
            pytest.fail("No selection read")
        await asyncio.sleep(0)
    for turn in range(4):
        for index, packet in enumerate(cycle(state)):
            offset = (index // 2 * 100 + index % 2 * 80) / 1000
            await receive(100 + turn * 4.9 + offset, packet)
    at = 100 + 4 * 4.9
    await receive(at, TRIGGER)
    if withheld:
        writer.write.assert_not_called()
    else:
        writer.write.assert_called_once_with(query(point))
    return at


@pytest.mark.parametrize("late", ["input", "timer"])
async def test_standalone_read_skips_late_trigger(
    hass, monkeypatch, hass_admin_user, late
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        task = asyncio.create_task(read_selection(hass, session, hass_admin_user))
        take_lead = session._take_lead
        send = session._send_reserved

        def delayed(*args):
            with monkeypatch.context() as tick:
                tick.setattr(bde_session.time, "monotonic", lambda: args[-1] + 0.007)
                send(*args)

        def late_sample():
            empty = take_lead()
            return None if empty is None else empty - 0.002

        async with asyncio.timeout(4):
            with monkeypatch.context() as patch:
                if late == "input":
                    patch.setattr(session, "_take_lead", late_sample)
                else:
                    patch.setattr(session, "_send_reserved", delayed)
                at = await await_query(
                    session, writer, receive, task, COMFORT, 0x195, withheld=True
                )
            assert not task.done()
            for index, packet in enumerate(cycle(COMFORT)[1:], 1):
                await receive(at + (index // 2 * 100 + index % 2 * 80) / 1000, packet)
            await receive(at + 4.9, TRIGGER)
            writer.write.assert_called_once_with(query(0x195))
            await receive(at + 4.921, reply(0x195, 30))
            await receive(at + 4.980, NEXT)
            assert (await task)["preset_readback_minutes"] == 30


async def test_single_read_can_use_last_seconds_without_a_set_reserve(
    hass, monkeypatch, hass_admin_user
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        task = asyncio.create_task(read_selection(hass, session, hass_admin_user))
        async with asyncio.timeout(4):
            while session._action is None:
                if task.done():
                    await task
                    pytest.fail("No preset read started")
                await asyncio.sleep(0)
            session._action.deadline = 100 + 4 * 4.9 + 1
            at = await await_query(session, writer, receive, task, COMFORT, 0x195)
            await receive(at + 0.024, reply(0x195, 30))
            await receive(at + 0.081, NEXT)
            assert (await task)["preset_readback_minutes"] == 30


async def test_early_wakeup_waits_for_serial_turnaround(
    hass, monkeypatch, hass_admin_user
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        send = session._send_reserved

        def early_then_on_time(*args):
            with monkeypatch.context() as tick:
                tick.setattr(bde_session.time, "monotonic", lambda: args[-1] + 0.003)
                send(*args)
            writer.write.assert_not_called()
            session._turnaround.cancel()
            send(*args)

        monkeypatch.setattr(session, "_send_reserved", early_then_on_time)
        task = asyncio.create_task(read_selection(hass, session, hass_admin_user))
        async with asyncio.timeout(4):
            at = await await_query(session, writer, receive, task, COMFORT, 0x195)
            await receive(at + 0.024, reply(0x195, 30))
            await receive(at + 0.081, NEXT)
            assert (await task)["preset_readback_minutes"] == 30


async def test_read_turnaround_cancels_query_on_pending_input(
    hass, monkeypatch, hass_admin_user
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        original = session._send_reserved

        def intervene(*args):
            monkeypatch.setattr(session, "_unprocessed_input", lambda: True)
            original(*args)

        monkeypatch.setattr(session, "_send_reserved", intervene)
        task = asyncio.create_task(read_selection(hass, session, hass_admin_user))
        async with asyncio.timeout(4):
            await await_query(
                session, writer, receive, task, COMFORT, 0x195, withheld=True
            )
            with pytest.raises(HomeAssistantError):
                await task
        assert session.diagnostics()["handoff_rejections"]["query"] == {
            "pending_input": 1
        }
        assert session._turnaround is None
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    "code,mode,raw,direct",
    [
        (3, "comfort", 3, "comfort"),
        (2, "eco_winter", 2, "eco_winter"),
        (1, "eco_summer", 1, "eco_summer"),
        (4, "stove", 4, "stove"),
        (0, "off", 0, "off"),
        (3, "comfort", 2, "conflict"),
    ],
)
async def test_single_mode_read(
    hass, monkeypatch, hass_admin_user, code, mode, raw, direct
):
    state = replace(COMFORT, mode=code)
    async with replay(hass, monkeypatch, state, grant="mode") as (
        session,
        writer,
        receive,
    ):
        task = asyncio.create_task(
            read_selection(hass, session, hass_admin_user, "mode")
        )
        try:
            async with asyncio.timeout(4):
                at = await await_query(session, writer, receive, task, state, 0x191)
                await receive(at + 0.021, reply(0x191, raw))
                await receive(at + 0.080, NEXT)
                if direct == "conflict":
                    with pytest.raises(HomeAssistantError) as error:
                        await task
                    assert error.value.translation_key == "bde_control_aborted"
                else:
                    assert await task == {
                        "mode": mode,
                        "raw_0191": raw,
                        "readback_mode": direct,
                    }
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        writer.write.assert_called_once_with(query(0x191))
        assert session.journal.record is None
        assert session.attempted == session.confirmed == 0


@pytest.mark.parametrize(
    "state,raw,delay",
    [
        (COMFORT, 30, 0.021),
        (BOOST, 35, 0.021),
        (replace(COMFORT, rpm=3200.0, target=20.5), 35, 0.021),
        (COMFORT, 31, 0.021),
        (COMFORT, 30, 0.0),
        (COMFORT, 30, None),
    ],
    ids=("verified", "menu", "heating", "off-grid", "predates-send", "duplicate"),
)
async def test_single_boost_preset_read(
    hass, monkeypatch, hass_admin_user, state, raw, delay
):
    async with replay(hass, monkeypatch, state) as (session, writer, receive):
        # A previous valid observation cannot complete this query.
        await receive(100, reply(0x195, 30))
        task = asyncio.create_task(read_selection(hass, session, hass_admin_user))
        try:
            async with asyncio.timeout(4):
                at = await await_query(session, writer, receive, task, state, 0x195)
                packet = reply(0x195, raw)
                if delay is None:
                    await receive(at + 0.021, packet + packet)
                else:
                    await receive(at + delay, packet)
                await receive(at + 0.080, NEXT)
                if delay != 0.021 or raw == 31:
                    with pytest.raises(HomeAssistantError) as error:
                        await task
                    assert error.value.translation_key == "bde_control_aborted"
                else:
                    assert await task == {
                        "mode": "comfort",
                        "active": state.boost,
                        "raw_0195": raw,
                        "preset_readback_minutes": raw,
                        "unconfirmed_preset_code": None,
                    }
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        writer.write.assert_called_once_with(query(0x195))
        assert session.journal.record is None
        assert session.attempted == session.confirmed == 0
        assert session.runtime.boost_status()["remaining_minutes"] == (
            None if state.boost else 0
        )


async def test_preset_read_requires_switch_access_and_grant(
    hass, monkeypatch, hass_admin_user, hass_read_only_user
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        with pytest.raises(HomeAssistantError) as error:
            await read_selection(hass, session, hass_read_only_user)
        assert error.value.translation_key == "bde_control_unavailable"
        session.configure(frozenset())
        with pytest.raises(HomeAssistantError):
            await read_selection(hass, session, hass_admin_user)
        writer.write.assert_not_called()
        assert session.journal.record is None


@pytest.mark.parametrize("state", [COMFORT, BOOST], ids=("start", "stop"))
async def test_running_compressor_does_not_trigger_a_switch_command(
    hass, monkeypatch, tmp_path, state
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, replace(state, rpm=3200.0)) as (
        session,
        writer,
        _,
    ):
        assert hass.states.is_state(ids(hass)["boost"], "on" if state.boost else "off")
        await session.runtime.async_bde_control("boost", state.boost)
        assert not session.journal.record
        writer.write.assert_not_called()


async def test_unconfirmed_boost_resolves_to_new_panel_state_without_retries(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        entity = ids(hass)["boost"]
        task = asyncio.create_task(
            hass.services.async_call(
                "switch", "turn_on", {"entity_id": entity}, blocking=True
            )
        )
        async with asyncio.timeout(5):
            while session._action is None:
                if task.done():
                    await task
                    pytest.fail("No switch action")
                await asyncio.sleep(0)
            for turn in range(7):
                for index, raw in enumerate(cycle(COMFORT)):
                    at = 100 + turn * 4.9 + (index // 2 * 100 + index % 2 * 80) / 1000
                    await receive(at, raw)
                    if index == 0 and turn in (4, 5):
                        await receive(
                            at + 0.021,
                            reply(0x195, 30) if turn == 4 else reply(0x19A, False),
                        )
                    if (turn, index) == (6, 1):
                        break
            with pytest.raises(HomeAssistantError) as error:
                await task
        assert error.value.translation_key == "bde_control_unconfirmed"
        assert hass.states.is_state(entity, "off")
        assert hass.states.get(entity).attributes["write_blocked"]
        assert (
            session.blocked
            and session.diagnostics()["missing_confirmation"] == "acknowledgement"
        )
        # Current panel setting has priority even when opposite to the command.
        for idx, raw in enumerate(cycle(COMFORT) * 3 + [TRIGGER]):
            await receive(135 + idx * 0.05, raw)
        await hass.async_block_till_done()
        assert hass.states.is_state(entity, "off")
        assert session.diagnostics()["observed"] is False
        assert not session.blocked and session.status == "unconfirmed"
        assert session.attempted == 1 and session.confirmed == 0
        assert [c.args[0] for c in writer.write.call_args_list] == [
            query(0x195),
            query(0x19A),
            frame("314000", 0x19A, b"\x01"),
        ]
