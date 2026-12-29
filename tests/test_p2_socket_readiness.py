"""A short, admin-only look at readiness, never another socket reader."""

import asyncio
import socket
import struct
from dataclasses import replace
from select import select
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import voluptuous as vol
from homeassistant.core import Context
from homeassistant.exceptions import ServiceValidationError, Unauthorized

from custom_components.proxon_hesp import bde_session
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp import readiness, transport
from custom_components.proxon_hesp.hesp.readiness import ReadinessProbe
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import BOOST, COMFORT, frame
from tests.test_bde_window import REQUEST, TRIGGER, _time
from tools.verify_p2_reception import review

ONE = frame("118000", 0x020A, b"\x03\0")
TWO = frame("118000", 0x00E1, b"\x03\0")


def clock(monkeypatch, times):
    monkeypatch.setattr(
        readiness, "time", SimpleNamespace(monotonic=iter(times).__next__)
    )


def test_unstarted_or_stopped_observation_cannot_report_15_seconds(monkeypatch):
    clock(monkeypatch, [100, 116, 117, 117])
    query = Mock()
    monkeypatch.setattr(readiness, "select", query)
    probe = ReadinessProbe()
    probe.delivered(100.5)
    probe.record(100.5, bundle=True)
    assert not probe.watch(object())
    assert probe.report()["all"]["blocks"] == 0
    probe = ReadinessProbe()
    probe.stop()
    assert not probe.watch(object())
    assert probe.report() is None
    query.assert_not_called()


def test_stale_select_cannot_precede_the_following_delivery(monkeypatch):
    clock(monkeypatch, [100, 100, 100, 100.1, 115])
    probe = ReadinessProbe()
    sock = object()

    def race(r, w, x, timeout):
        assert (r, w, x) == ([sock], [], [])
        assert 0 < timeout <= 0.1
        probe.delivered(100.05)
        probe.record(100.05, bundle=True)
        return r, [], []

    monkeypatch.setattr(readiness, "select", race)
    assert probe.watch(sock)
    probe.delivered(101)
    probe.record(101, bundle=True)
    assert probe.report()["bundles"] == {
        "blocks": 2,
        "one_callback": 2,
        "ready_first": 0,
        "max_wait_ms": None,
        "at_least_14ms": 0,
    }


@pytest.mark.parametrize(
    ("offset", "count"), [(0, 0), (0.013999999, 0), (0.014, 1), (0.014000001, 1)]
)
def test_comparison_uses_original_endpoints_before_rounding(monkeypatch, offset, count):
    clock(monkeypatch, [115, 115, 115, 116, 130])
    probe = ReadinessProbe()
    monkeypatch.setattr(readiness, "select", lambda r, *args: (r, [], []))

    def resume(predicate, timeout):
        assert not predicate()
        probe.delivered(116 + offset)
        assert predicate()
        probe.record(116 + offset, bundle=True)

    monkeypatch.setattr(probe._changed, "wait_for", resume)
    assert probe.watch(object())
    summary = probe.report()
    assert summary["all"] == summary["bundles"]
    assert summary["all"]["ready_first"] == int(offset > 0)
    assert summary["all"]["at_least_14ms"] == count
    assert summary["all"]["max_wait_ms"] == (14 if offset else None)


@pytest.fixture
async def observation(hass, monkeypatch, tmp_path, hass_admin_user):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        rt = session.runtime
        rt.capture.start()

        async def call(user=hass_admin_user, **kwargs):
            return await hass.services.async_call(
                DOMAIN,
                "get_p2_receive_timing",
                {"config_entry_id": session.entry.entry_id, **kwargs},
                blocking=True,
                return_response=True,
                context=Context(user_id=user.id if user else None),
            )

        yield session, call, feed
        assert session._probe is None
        assert rt.application_bytes_sent == 0 and session.journal.record is None
        writer.write.assert_not_called()


async def test_plain_snapshot_no_poll_and_explicit_admin_only(
    monkeypatch, observation, hass_read_only_user
):
    session, call, _ = observation
    watch = Mock(side_effect=AssertionError)
    monkeypatch.setattr(ReadinessProbe, "watch", watch)
    assert "readiness" not in await call()
    assert "readiness" not in await call(observe_readiness=False)
    assert "readiness" not in await call(observe_boost_sequence=False)
    for user in [None, hass_read_only_user]:
        with pytest.raises(Unauthorized):
            await call(user, observe_readiness=True)
        with pytest.raises(Unauthorized):
            await call(user, observe_boost_sequence=True)
    with pytest.raises(vol.Invalid):
        await call(observe_readiness="yes")
    with pytest.raises(vol.Invalid):
        await call(observe_boost_sequence=1)
    watch.assert_not_called()
    assert session.runtime._reader.on_delivery is None


@pytest.mark.parametrize("event", ["bytes", "eof", "partial"])
async def test_pending_input_withdraws_recent_and_prevents_observation(
    monkeypatch, observation, event
):
    session, call, feed = observation
    local, peer = socket.socketpair(socket.AF_UNIX)
    with local, peer:
        local.setblocking(False)
        session.runtime.writer.get_extra_info.return_value = local
        monkeypatch.setattr(transport, "select", select)
        monkeypatch.setattr(ReadinessProbe, "watch", Mock(side_effect=AssertionError))
        assert (await call())["recent"] is not None
        if event == "bytes":
            peer.sendall(ONE)
        elif event == "eof":
            peer.shutdown(socket.SHUT_WR)
        else:
            await feed(100.1, ONE[:9])
        assert not session.runtime.pending_input
        assert (await call())["recent"] is None
        with pytest.raises(ServiceValidationError):
            await call(observe_readiness=True)
        if event != "eof":
            remaining = local.recv(64) if event == "bytes" else ONE[9:]
            assert remaining == (ONE if event == "bytes" else ONE[9:])
            await feed(100.2, remaining)
            assert (await call())["recent"] is not None


def _sample_empty_input(session, monkeypatch, index, *, missing=False, late=False):
    """Control the last empty-buffer observation before the next trigger."""
    lead = session._probe_lead
    lead.timer.cancel()
    if missing:
        return
    age = 0.002 if late else 0.0007
    with monkeypatch.context() as patch:
        patch.setattr(
            bde_session.time, "monotonic", lambda: _time(index + 1) + 0.1 - age
        )
        lead.sample()
    lead.timer.cancel()


@pytest.mark.parametrize(
    ("state", "event", "delivery", "empty"),
    [
        (COMFORT, "normal", 5, 5),
        (BOOST, "normal", 5, 5),
        (COMFORT, "late", 5, 2),
        (COMFORT, "before_deadline", 5, 2),
        (COMFORT, "at_deadline", 2, 2),
        (BOOST, "after_deadline", 2, 2),
        (BOOST, "missing", 5, 2),
        (COMFORT, "incomplete", 4, 4),
        (COMFORT, "warm_start", 1, 1),
        (BOOST, "expired_close", 4, 4),
        (COMFORT, "bundle", 2, 2),
        (COMFORT, "override", 2, 2),
        (replace(COMFORT, rpm=2800), "normal", 0, 0),
    ],
)
async def test_boost_sequence_requires_adjacent_closed_windows_in_this_observation(
    observation, monkeypatch, state, event, delivery, empty
):
    session, call, feed = observation
    frames = cycle(state)
    expected = []
    elapsed = {
        "before_deadline": 0.001499999,
        "at_deadline": 0.0015,
        "after_deadline": 0.002,
    }.get(event)
    if elapsed is not None:
        # A pause after the inner window check must count toward both
        # budgets, even though the earlier candidate itself was fast.
        original = session._record_probe

        def delayed(data, received_at, started, checked, **kwargs):
            if received_at == _time(6 * 98) + 0.1:
                assert kwargs["fast"]
                checked = received_at + elapsed
            original(data, received_at, started, checked, **kwargs)

        monkeypatch.setattr(session, "_record_probe", delayed)
    start = 4 * len(frames) if event == "warm_start" else 0
    for i in range(start):
        expected.append(frames[i % 98])
        await feed(_time(i) + 0.1, expected[-1])

    async def worker(watch, sock):
        probe = watch.__self__
        assert probe.duration == 45
        probe._started = _time(start)
        end = 8 * 98 + (1 if event == "incomplete" else 2)
        if event == "expired_close":
            # The last trigger falls inside the observation, its close does not.
            probe._started = _time(end - 1) + 0.1 - probe.duration
        for i in range(start, end):
            turn, index = divmod(i, 98)
            data = frames[index]
            if event == "bundle" and turn == 6 and index in (0, 1):
                if index:
                    continue
                data += frames[1]
            if event == "override" and turn == 5 and index == 67:
                data = cycle(BOOST)[index]
            expected.append(data)
            await feed(_time(i) + 0.1, data)
            if index == 97:
                _sample_empty_input(
                    session,
                    monkeypatch,
                    i,
                    missing=turn == 5 and event == "missing",
                    late=turn == 5 and event == "late",
                )
        return True

    monkeypatch.setattr(session.runtime.hass, "async_add_executor_job", worker)
    result = await call(observe_boost_sequence=True, observe_readiness=bool(start))
    if elapsed is not None:
        assert result["readiness"]["lead"]["late_at_check"] == 1
    forward = "turn_off" if state.boost else "turn_on"
    other = "turn_on" if state.boost else "turn_off"
    sequence = result["readiness"]["boost_sequence"].copy()
    # Most short replays leave the receiver silent until the 45 s deadline.
    # Historical peaks do not substitute for the final state.
    at_end = sequence.pop("at_end")
    assert at_end["four_closed_for"] is None
    assert review(result)["observation"] == "no_closed_sequence_at_end"
    assert sequence == {
        "seconds": 45,
        "from_delivery": {forward: delivery, other: 0},
        "from_empty": {forward: empty, other: 0},
    }
    assert session.reservations_started == 0
    assert session._probe_lead is None and session._lead is None
    assert b"".join(
        bytes.fromhex(c["hex"]) for c in session.runtime.capture.chunks
    ) == b"".join(expected)
    assert "readiness" not in await call()


@pytest.mark.parametrize("state", [COMFORT, BOOST], ids=["on", "off"])
@pytest.mark.parametrize(
    ("event", "peak", "status", "count", "four"),
    [
        ("four", 4, "matched", 4, True),
        ("three", 3, "matched", 3, False),
        ("at_gap", 5, "matched", 5, True),
        ("silence", 5, "stale", 0, False),
        ("compressor", 5, "mismatch", 0, False),
        ("compressor_silence", 5, "stale", 0, False),
        ("slow_check", 5, "local_delay", 0, False),
        ("early_request", 5, "timing", 0, False),
        ("bundle", 5, "sequence_reset", 0, False),
        ("late_empty", 5, "local_delay", 0, False),
        ("missing_empty", 5, "local_delay", 0, False),
        ("split_run", 3, "matched", 1, False),
        ("open", 5, "awaiting_close", 5, False),
        ("past_end", 5, "matched", 5, True),
        ("merged_after", 5, "matched", 5, True),
        ("merged_at", 5, "matched", 5, True),
        ("straddling", 5, "sequence_reset", 0, False),
        ("supply_stopped", 5, "mismatch", 0, False),
        ("extract_invalid", 5, "mismatch", 0, False),
        ("fan_recovered", 4, "matched", 4, True),
    ],
)
async def test_last_boost_sequence_is_not_a_past_peak(
    observation, monkeypatch, state, event, peak, status, count, four
):
    session, call, feed = observation
    frames = cycle(state)
    last = 8 * 98 + 1
    if event in ("three", "four"):
        last -= 98 * (2 if event == "three" else 1)
    if event in ("compressor", "compressor_silence"):
        last = 8 * 98 + 34
    if event in ("supply_stopped", "extract_invalid"):
        last = 8 * 98 + 74
    if event == "bundle":
        last += 1
    if event in ("open", "late_empty", "missing_empty", "slow_check", "early_request"):
        last = 9 * 98
    tail = {
        "at_gap": 0.35,
        "compressor": 0.35,
        "silence": 0.350000001,
        "compressor_silence": 0.350000001,
    }.get(event, 0.01)
    if event == "slow_check":
        original = session._record_probe

        def delayed(data, received_at, started, checked, **kwargs):
            if received_at == _time(last) + 0.1:
                assert kwargs["fast"]
                checked = received_at + 0.0015
            original(data, received_at, started, checked, **kwargs)

        monkeypatch.setattr(session, "_record_probe", delayed)

    async def worker(watch, sock):
        probe = watch.__self__
        probe._started = _time(last) + 0.1 + tail - probe.duration
        for i in range(last + 1):
            turn, index = divmod(i, 98)
            data = frames[index]
            if i == last and event in ("compressor", "compressor_silence"):
                data = cycle(replace(state, rpm=2800))[index]
            if i == last and event == "supply_stopped":
                data = frame("224000", 0xC9, struct.pack("<ff", 0, 1740))
            if i == last and event == "extract_invalid":
                data = frame("224000", 0xC9, struct.pack("<ff", 1740, float("nan")))
            if event == "fan_recovered" and turn == 0 and index == 74:
                data = frame("224000", 0xC9, struct.pack("<ff", 1740, 0))
            if i == last and event == "bundle":
                data += frames[index + 1]
            # A 27 ms lead misses the bus window even with a prompt reader.
            shift = 0.007 if event == "early_request" and i == last - 1 else 0
            await feed(_time(i) + 0.1 - shift, data)
            if index == 97:
                _sample_empty_input(
                    session,
                    monkeypatch,
                    i,
                    missing=(turn == 8 and event == "missing_empty")
                    or (turn == 6 and event == "split_run"),
                    late=turn == 8 and event == "late_empty",
                )
        if event == "past_end":
            # A callback after the cutoff can run before the worker returns.
            await feed(_time(last + 1) + 0.1, frames[2] + frames[3])
        if event in ("merged_after", "merged_at", "straddling"):
            end = probe._started + probe.duration
            offset = {"merged_after": 0.001, "merged_at": 0, "straddling": -0.001}
            reader = session.runtime._reader
            deliver = reader.feed_data

            def deliver_twice(raw):
                with monkeypatch.context() as first:
                    first.setattr(
                        transport,
                        "time",
                        SimpleNamespace(monotonic=lambda: end + offset[event]),
                    )
                    deliver(raw[: len(frames[2])])
                deliver(raw[len(frames[2]) :])

            with monkeypatch.context() as patch:
                patch.setattr(reader, "feed_data", deliver_twice)
                await feed(end + 0.002, frames[2] + frames[3])
            assert reader.batch.callbacks == 2
        return True

    monkeypatch.setattr(session.runtime.hass, "async_add_executor_job", worker)
    result = await call(observe_boost_sequence=True)
    sequence = result["readiness"]["boost_sequence"]
    action = "turn_off" if state.boost else "turn_on"
    assert sequence["from_empty"][action] == peak
    if event == "slow_check":
        assert result["readiness"]["lead"]["late_at_check"] == 1
    if event == "early_request":
        assert result["recent"]["boost"]["status"] == "timing"
    end = sequence["at_end"]
    assert end["four_closed_for"] == (action if four else None)
    if not four:
        expected = "no_closed_sequence_at_end"
    elif event in ("past_end", "merged_after", "merged_at"):
        expected = "recent_does_not_confirm"
    else:
        expected = (
            "switch_off_baseline_only" if state.boost else "switch_on_baseline_observed"
        )
    assert review(result)["observation"] == expected
    assert end["from_empty"] == {
        "status": status,
        "mismatch_field": {
            "compressor": "rpm",
            "supply_stopped": "fan_supply_rpm",
            "extract_invalid": "fan_extract_rpm",
        }.get(event),
        "action": action if count else None,
        "consecutive_closed_slots": count,
    }
    if event in ("late_empty", "missing_empty", "split_run"):
        assert end["from_delivery"]["consecutive_closed_slots"] == 5
    else:
        assert end["from_delivery"] == end["from_empty"]
    assert session.reservations_started == 0


@pytest.mark.parametrize(
    ("times", "reason"),
    [
        ((None, 0.0001, 0.0002, 0.0003), "no_empty_sample"),
        ((0.0002, 0.0001, 0.0002, 0.0003), "invalid_order"),
        ((0.0, 0.0002, 0.0001, 0.0003), "invalid_order"),
        ((0.0, 0.0001, 0.0003, 0.0002), "invalid_order"),
        ((0.0, 0.0015, 0.0016, 0.0017), "late_at_delivery"),
        ((0.0, 0.001499999, 0.0015, 0.0018), "late_at_dispatch"),
        ((0.0, 0.0001, 0.001499999, 0.0015), "late_at_check"),
        ((0.0, 0.0001, 0.0002, 0.001499999), "within_budget"),
    ],
)
def test_lead_locates_first_exhausted_budget(times, reason):
    probe = ReadinessProbe()
    probe.lead.observe(*times, fast=True)
    stats = probe.report()["lead"]
    assert stats["pairs"] == stats["fast_candidates"] == stats[reason] == 1
    assert stats["fast_within_budget"] == int(reason == "within_budget")
    assert (stats["slowest_us"] is None) == (
        reason in {"no_empty_sample", "invalid_order"}
    )
    assert (
        sum(
            v
            for k, v in stats.items()
            if k
            not in {
                "pairs",
                "requests",
                "fast_candidates",
                "fast_within_budget",
                "slowest_us",
            }
        )
        == 1
    )


def test_slowest_pair_preserves_one_sequence_instead_of_adding_maxima():
    probe = ReadinessProbe()
    probe.lead.observe(53, 53.001, 53.0012, 53.00171, fast=True)
    probe.lead.observe(57, 57.00001, 57.0013, 57.0014, fast=False)
    stats = probe.report()["lead"]
    assert stats["slowest_us"] == {
        "before_delivery": 1000,
        "queue": 200,
        "check": 510,
        "total": 1710,
    }
    assert stats["pairs"] == 2 and stats["within_budget"] == 1
    assert stats["fast_candidates"] == 1 and stats["fast_within_budget"] == 0


async def test_fast_dispatch_can_still_be_late_before_the_callback(
    monkeypatch, observation
):
    session, call, feed = observation
    frames = cycle(COMFORT)
    start = 5 * len(frames) - 1
    for i in range(start):
        await feed(_time(i) + 0.1, frames[i % 98])
    assert session._probe_lead is None

    async def worker(watch, sock):
        watch.__self__._started = _time(start) + 0.099
        # Four otherwise timely rotations: one early enough, one stalled
        # before TCP, one without an observation, then one early enough.
        ages = iter([0.0009, 0.003, None, 0.0005])
        for i in range(start, start + 3 * len(frames) + 2):
            await feed(_time(i) + 0.1, frames[i % 98])
            assert session._lead is None
            if i % 98 == 97:
                lead = session._probe_lead
                lead.timer.cancel()
                if (age := next(ages)) is not None:
                    with monkeypatch.context() as patch:
                        patch.setattr(
                            bde_session.time,
                            "monotonic",
                            Mock(return_value=_time(i + 1) + 0.1 - age),
                        )
                        lead.sample()
                    lead.timer.cancel()
        return True

    monkeypatch.setattr(session.runtime.hass, "async_add_executor_job", worker)
    result = await call(observe_readiness=True)
    stats = result["readiness"]["lead"]
    assert stats["requests"] == stats["pairs"] == stats["fast_candidates"] == 4
    assert stats["fast_within_budget"] == stats["within_budget"] == 2
    assert stats["no_empty_sample"] == stats["late_at_delivery"] == 1
    assert stats["slowest_us"]["before_delivery"] == 3000
    assert session._probe_lead is None and session._lead is None
    assert session.runtime.capture.reason == "recording"
    assert "readiness" not in await call()


@pytest.mark.parametrize(
    "event", ["bad_request", "bad_reply", "split", "bundle", "other", "expired"]
)
async def test_only_adjacent_isolated_in_range_pairs_are_counted(
    monkeypatch, observation, event
):
    session, call, feed = observation

    async def worker(watch, sock):
        watch.__self__._started = 85.025 if event == "expired" else 100
        await feed(
            100.01,
            REQUEST[:-1] + bytes([REQUEST[-1] ^ 1])
            if event == "bad_request"
            else REQUEST,
        )
        lead = session._probe_lead
        if lead is not None:
            lead.timer.cancel()
        if event == "other":
            await feed(100.02, ONE)
        if event == "split":
            await feed(100.03, TRIGGER[:7])
            await feed(100.031, TRIGGER[7:])
        elif event == "bad_reply":
            await feed(100.03, TRIGGER[:-1] + bytes([TRIGGER[-1] ^ 1]))
        elif event == "bundle":
            await feed(100.03, TRIGGER + ONE)
        else:
            await feed(100.03, TRIGGER)
        assert session._probe_lead is None
        return True

    monkeypatch.setattr(session.runtime.hass, "async_add_executor_job", worker)
    summary = (await call(observe_readiness=True))["readiness"]["lead"]
    assert summary["requests"] == int(event != "bad_request")
    assert summary["pairs"] == 0 and summary["slowest_us"] is None


async def test_probe_end_cancels_the_sample_before_a_late_callback(
    monkeypatch, observation
):
    session, call, feed = observation
    seen = []

    async def worker(watch, sock):
        watch.__self__._started = 100
        await feed(100.01, REQUEST)
        seen.append(session._probe_lead)
        return True

    monkeypatch.setattr(session.runtime.hass, "async_add_executor_job", worker)
    assert (await call(observe_readiness=True))["readiness"]["lead"]["requests"] == 1
    assert session._probe_lead is session._lead is None
    (old,) = seen
    timer = old.timer
    old.sample()
    assert old.timer is timer and timer.cancelled() and old.empty_at is None
    await feed(100.03, TRIGGER)
    assert session._lead is session._probe_lead is None


async def test_observation_does_not_consume_or_retime_data(monkeypatch, observation):
    session, call, feed = observation
    rt = session.runtime
    reader = rt._reader

    async def worker(watch, sock):
        probe = watch.__self__
        probe._started = 100
        assert sock is rt.writer.get_extra_info("socket")
        probe._ready = 100.010
        await feed(100.030, ONE + TWO)
        assert reader.received_at == 100.030
        probe._ready = 100.070
        # Both deliveries precede the same read. No duration applies.
        reader.feed_data(ONE)
        expected = rt.decoder.stats.bytes_received + len(ONE + TWO)
        reader.feed_data(TWO)
        await asyncio.sleep(0)
        assert rt.decoder.stats.bytes_received == expected
        assert reader.received_at is None
        await feed(100.110, ONE)
        return True

    monkeypatch.setattr(rt.hass, "async_add_executor_job", worker)
    result = await call(observe_readiness=True)
    assert reader.on_delivery is None and rt.capture.reason == "recording"
    assert result["readiness"]["bundles"] == {
        "blocks": 2,
        "one_callback": 1,
        "ready_first": 1,
        "at_least_14ms": 1,
        "max_wait_ms": 20,
    }
    assert result["readiness"]["all"] == {
        "blocks": 3,
        "one_callback": 2,
        "ready_first": 1,
        "at_least_14ms": 1,
        "max_wait_ms": 20,
    }
    assert (
        b"".join(bytes.fromhex(c["hex"]) for c in rt.capture.chunks)
        == (ONE + TWO) * 2 + ONE
    )
    assert "readiness" not in await call()


@pytest.mark.parametrize(
    "reason", ["interrupt", "disconnect", "cancel", "clock_jump", "timeout"]
)
@pytest.mark.parametrize("extended", [False, True])
async def test_abort_detaches_callback_and_rejects_late_reports(
    monkeypatch, observation, reason, extended
):
    session, call, feed = observation
    rt = session.runtime
    reader = rt._reader
    entered = asyncio.Event()
    release = asyncio.Event()

    async def worker(watch, sock):
        entered.set()
        await release.wait()
        return True

    monkeypatch.setattr(rt.hass, "async_add_executor_job", worker)
    if reason == "timeout":
        name = "BOOST_OBSERVE_SECONDS" if extended else "OBSERVE_SECONDS"
        monkeypatch.setattr(bde_session, name, -1.9)
    task = asyncio.create_task(
        call(observe_readiness=not extended, observe_boost_sequence=extended)
    )
    async with asyncio.timeout(2):
        await entered.wait()
        assert reader.on_delivery is not None
        with pytest.raises(ServiceValidationError):
            await call(observe_readiness=True)
        if reason == "cancel":
            task.cancel()
        elif reason == "disconnect":
            await feed(101, None)
            assert reader.on_delivery is None
        elif reason == "interrupt":
            session.interrupt_timing()
            assert reader.on_delivery is None
        elif reason == "clock_jump":
            monkeypatch.setattr(bde_session, "wall_time", lambda: 1_900_000_000)
            await feed(101, ONE)
        if reason != "timeout":
            release.set()
        with pytest.raises(
            asyncio.CancelledError if reason == "cancel" else ServiceValidationError
        ):
            await task
    assert reader.on_delivery is None


async def test_unsupported_descriptor_does_not_interrupt_reception(
    observation, monkeypatch
):
    session, call, feed = observation
    monkeypatch.setattr(readiness, "select", Mock(side_effect=OSError))
    with pytest.raises(ServiceValidationError) as err:
        await call(observe_readiness=True)
    assert err.value.translation_key == "p2_observation_failed"
    assert session.runtime._reader.on_delivery is None
    await feed(101, ONE)
    assert (await call())["connected"]


def test_gap_requires_two_callbacks_inside_observation():
    probe = ReadinessProbe()
    probe.delivered(98)
    probe._started = 100
    probe.delivered(99.9)
    probe.delivered(100.5)
    probe.delivered(100.85)
    probe.delivered(115)
    assert probe.report()["delivery_gaps"]["over_350ms"] == 0


@pytest.mark.parametrize(
    ("edge", "bucket"),
    [
        (None, "unobserved"),
        (-0.1, "unobserved"),
        (0, "unobserved"),
        (0.350, "ready_by_350ms"),
        (0.350000001, "ready_later"),
        (0.4, "unobserved"),
        (0.5, "unobserved"),
    ],
)
def test_readability_must_belong_to_that_gap(edge, bucket):
    probe = ReadinessProbe()
    probe._started = 100
    probe.delivered(100)
    probe._ready = None if edge is None else 100 + edge
    probe.delivered(100.4)
    probe.record(None, bundle=True)  # Two deliveries, one read.
    gaps = probe.report()["delivery_gaps"]
    assert gaps["over_350ms"] == gaps[bucket] == 1
    assert (
        sum(gaps[key] for key in ("unobserved", "ready_later", "ready_by_350ms")) == 1
    )
    assert (gaps["longest_ms"]["ready_after"] is None) == (bucket == "unobserved")
    assert probe.report()["bundles"]["ready_first"] == 0


async def test_callback_gaps_match_their_own_readiness_samples(
    monkeypatch, observation
):
    session, call, feed = observation
    rt = session.runtime

    async def worker(watch, sock):
        probe = watch.__self__
        probe._started = 100
        await feed(100.01, ONE)
        probe._ready = 100.130
        await feed(100.430, ONE + TWO)
        probe._ready = 100.825
        await feed(100.850000001, ONE)
        await feed(101.250, TWO)
        return True

    monkeypatch.setattr(rt.hass, "async_add_executor_job", worker)
    stats = (await call(observe_readiness=True))["readiness"]
    assert stats["delivery_gaps"] == {
        "over_350ms": 3,
        "ready_by_350ms": 1,
        "ready_later": 1,
        "unobserved": 1,
        "longest_ms": {
            "total": 420.000001,
            "ready_after": 395,
            "until_delivery": 25.000001,
        },
    }
    assert stats["all"]["max_wait_ms"] == 300
    assert stats["bundles"]["blocks"] == 1
    assert (
        b"".join(bytes.fromhex(c["hex"]) for c in rt.capture.chunks)
        == ONE + (ONE + TWO) * 2
    )
