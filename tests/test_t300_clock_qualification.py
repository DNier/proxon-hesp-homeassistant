"""Synthetic calendars, local durable files and local RTU peers only."""

import asyncio
import json
from copy import deepcopy

import pytest

from custom_components.proxon_hesp import t300_clock_qualification as clock
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_write_guard import (
    T300WriteGuard,
    WriteGuardError,
)
from custom_components.proxon_hesp.t300_write_plan import propose_d04

WORDS = [12, 30, 7, 6, 12, 26, 1]
TARGET = [12, 32, 7, 6, 12, 26, 1]
BINDING = {
    "profile": "t300_v38_modbus",
    "entry_unique_id": "synthetic-clock-qualification",
    "endpoint_sha256": "a" * 64,
    "unit_id": 20,
}


class Port:
    single_frame_writes_verified = True

    def __init__(self, mode="normal"):
        self.mode = mode
        self.words = dict(enumerate(WORDS, 200)) | {81: 38, 39: 1, 25: 0}
        self.calls = []
        self.writes = 0
        self.hook = None

    async def read_input_registers(self, address, count):
        return await self.read_holding_registers(address, count, function=4)

    async def read_holding_registers(self, address, count, function=3):
        assert count == 1
        self.calls.append((function, address))
        await asyncio.sleep(0)
        if self.hook:
            self.hook(function, address)
        if self.writes and self.mode == "readback_fail":
            raise OSError("private synthetic fault")
        return [self.words[address]]

    async def write_register_once(self, address, value, *, before_dispatch=None):
        if before_dispatch:
            before_dispatch()
        self.calls.append((6, address, value))
        self.writes += 1
        assert address == 201 and value == 32
        await asyncio.sleep(0)
        if self.mode == "cancel":
            raise asyncio.CancelledError
        if self.mode not in ("not_applied", "busy"):
            self.words[address] = value
        if self.mode == "preserved_changed":
            self.words[200] += 1
        if self.mode in ("lost_ack", "busy"):
            raise TimeoutError("synthetic unknown outcome")


async def setup(tmp_path, *, port=None, policy=None, **kwargs):
    path = tmp_path / "writes.jsonl"
    guard = T300WriteGuard(path, "synthetic-entry", binding=BINDING)
    await guard.initialize()
    commands = T300Commands(
        port or Port(),
        asyncio.Lock(),
        policy or WritePolicy(True, frozenset({clock.CAPABILITY, "legionella_config"})),
        write_guard=guard,
        **kwargs,
    )
    return commands, guard, path


async def run(commands, words=None, target=32):
    return await commands.qualify_clock_minute(
        expected_words=WORDS if words is None else words, target_minute=target
    )


async def test_fixed_minute_path_saves_intent_before_one_write(tmp_path):
    command, guard, path = await setup(tmp_path)
    original = path.read_bytes()
    writer = command.port.write_register_once

    async def observed(address, value, **kw):
        event = json.loads(path.read_bytes().splitlines()[-1])
        assert event["kind"] == "pending" and event["version"] == 2
        assert event["intent"] == clock.minute_intent(WORDS, 32).guard_intent()
        await writer(address, value, **kw)

    command.port.write_register_once = observed
    result = await run(command)
    assert result.status == "readback_verified" and result.acknowledged
    assert result.before_words == tuple(WORDS) and result.after_words == tuple(TARGET)
    assert len(result.before_observation.requests) == 14
    assert len(result.after_observations) == 1
    assert guard.pending is None and not command.inhibited
    assert path.read_bytes().startswith(original)
    assert [r["version"] for r in map(json.loads, path.read_bytes().splitlines())] == [
        1,
        2,
        2,
    ]
    assert [c for c in command.port.calls if c[0] == 6] == [(6, 201, 32)]
    assert command.port.words[206] == 1 and command.port.words[39] == 1


async def test_expired_deadline_never_enters_a_non_yielding_dispatch_coroutine():
    calls = []

    async def immediate():
        calls.append("dispatch")
        return 1

    with pytest.raises(TimeoutError):
        await clock.before_deadline(immediate(), clock.time.monotonic() - 1)
    assert calls == []


@pytest.mark.parametrize(
    "mode",
    ["lost_ack", "busy", "cancel", "readback_fail", "not_applied", "preserved_changed"],
)
async def test_unknown_outcome_blocks_all_capabilities_and_survives_reload(
    mode, tmp_path
):
    command, guard, path = await setup(tmp_path, port=Port(mode))
    with pytest.raises(
        asyncio.CancelledError if mode == "cancel" else CommandUnconfirmed
    ):
        await run(command)
    assert guard.pending is not None and command.inhibited
    assert command.port.writes == 1
    if mode == "preserved_changed":
        trace = command.last_clock_check.snapshot()
        assert trace["phase"] == "readback" and trace["copies_equal"] is True
        assert all(
            r["differences"]
            == {"H200": {"expected": WORDS[0], "observed": WORDS[0] + 1}}
            for r in trace["replies"]
        )
    assert (
        sum(c == (3, 206) for c in command.port.calls) <= 8
    )  # before + <=3double readbacks
    calls = list(command.port.calls)
    for action in (run(command), command.apply(propose_d04(True))):
        with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
            await action
    assert command.port.calls == calls
    reloaded = T300WriteGuard(
        path, "synthetic-entry", binding=BINDING, require_existing=True
    )
    await reloaded.initialize()
    assert reloaded.pending == guard.pending and reloaded.ready


@pytest.mark.parametrize(
    "words,target",
    [
        ([12, 9, 7, 6, 12, 26, 1], 11),
        ([12, 51, 7, 6, 12, 26, 1], 53),
        (WORDS, 31),
        (WORDS, True),
        (WORDS[:6], 32),
        ([True, 30, 7, 6, 12, 26, 1], 32),
        ([12, 30, 7, 6, 12, 26, 0], 32),
        ([12, 30, 6, 6, 12, 26, 1], 32),
        ([2, 30, 7, 25, 10, 26, 1], 32),  # Berlin fold
        ([2, 30, 7, 29, 3, 26, 1], 32),  # Berlin gap
        ([12, 30, 7, 31, 2, 26, 1], 32),
    ],
)
async def test_invalid_calendar_or_non_plus_two_rejects_before_any_io(
    words, target, tmp_path
):
    command, guard, _ = await setup(tmp_path)
    with pytest.raises(CommandRejected):
        await run(command, words, target)
    assert command.port.calls == [] and guard.pending is None


@pytest.mark.parametrize(
    "cause",
    [
        "disabled",
        "d04_only",
        "unverified",
        "no_writer",
        "firmware",
        "f17",
        "baseline",
        "capture",
        "owner",
    ],
)
async def test_preflight_or_permission_refusals_never_dispatch(cause, tmp_path):
    command, guard, _ = await setup(tmp_path)
    if cause == "disabled":
        command.policy = WritePolicy()
    elif cause == "d04_only":
        command.policy = WritePolicy(True, frozenset({"legionella_config"}))
    elif cause == "unverified":
        command.port.single_frame_writes_verified = False
    elif cause == "no_writer":
        command.port.write_register_once = None
    elif cause == "firmware":
        command.port.words[81] = 39
    elif cause == "f17":
        command.port.words[39] = 0
    elif cause == "baseline":
        command.port.words[201] = 31
    elif cause == "capture":
        command._can_write = lambda: False
    elif cause == "owner":
        command._is_current = lambda: False
    with pytest.raises(CommandRejected):
        await run(command)
    assert command.port.writes == 0 and guard.pending is None


async def test_two_calendar_copies_must_be_identical(tmp_path):
    command, guard, _ = await setup(tmp_path)
    seen = 0

    def change(_function, address):
        nonlocal seen
        if address == 201:
            seen += 1
            command.port.words[201] = 30 if seen == 1 else 31

    command.port.hook = change
    with pytest.raises(CommandRejected, match="preflight"):
        await run(command)
    assert not command.port.writes and guard.pending is None


@pytest.mark.parametrize("after_arm", [False, True])
async def test_old_h201_is_rejected_even_when_last_h206_is_fresh(
    after_arm, tmp_path, monkeypatch
):
    command, guard, _ = await setup(tmp_path)
    ticks = 1_000_000_000
    reads = 0
    monkeypatch.setattr(clock.time, "monotonic_ns", lambda: ticks)

    def advance_after_minute(_function, address):
        nonlocal ticks, reads
        if address == 201:
            reads += 1
            if reads == 2:
                ticks += 1_500_000_000 if after_arm else 2_100_000_000

    command.port.hook = advance_after_minute
    arm = guard.arm

    async def delayed_arm(intent):
        nonlocal ticks
        token = await arm(intent)
        ticks += 700_000_000
        return token

    if after_arm:
        guard.arm = delayed_arm
    with pytest.raises(CommandRejected):
        await run(command)
    assert command.port.writes == 0
    assert (guard.pending is not None) is after_arm
    assert command.port.calls[-1] == (3, 206)


@pytest.mark.parametrize("cause", ["disable", "close", "capture", "expiry"])
async def test_revalidate_after_durable_arm_no_late_frame(cause, tmp_path, monkeypatch):
    ready = True
    command, guard, _ = await setup(tmp_path, can_write=lambda: ready)
    arm = guard.arm

    async def slow_arm(intent):
        nonlocal ready
        token = await arm(intent)
        if cause == "disable":
            command.policy = WritePolicy()
        elif cause == "close":
            command.close()
        elif cause == "capture":
            ready = False
        else:
            original = clock.time.monotonic_ns
            monkeypatch.setattr(
                clock.time, "monotonic_ns", lambda: original() + 3_000_000_000
            )
        return token

    guard.arm = slow_arm
    with pytest.raises(CommandRejected):
        await run(command)
    assert command.port.writes == 0 and guard.pending is not None


@pytest.mark.parametrize("cause", ["disable_reenable", "close", "expired"])
async def test_waiting_intents_are_revoked_or_expire_before_io(
    cause, tmp_path, monkeypatch
):
    command, guard, _ = await setup(tmp_path)
    if cause == "expired":
        monkeypatch.setattr(
            "custom_components.proxon_hesp.t300_commands.MAX_SECONDS", 0.01
        )
    await command.operation_lock.acquire()
    task = asyncio.create_task(run(command))
    await asyncio.sleep(0)
    if cause == "disable_reenable":
        prior = command.policy
        command.policy = WritePolicy()
        command.policy = prior
    elif cause == "close":
        command.close()
    else:
        with pytest.raises(CommandRejected, match="expired"):
            await task
    command.operation_lock.release()
    if cause != "expired":
        with pytest.raises(CommandRejected):
            await task
    assert command.port.calls == [] and guard.pending is None


async def test_cancellation_during_durable_arm_keeps_global_pending_without_frame(
    tmp_path,
):
    command, guard, _ = await setup(tmp_path)
    arm = guard.arm

    async def cancel_arm(intent):
        await arm(intent)
        raise asyncio.CancelledError

    guard.arm = cancel_arm
    with pytest.raises(asyncio.CancelledError):
        await run(command)
    assert command.port.writes == 0 and guard.pending and command.inhibited


async def test_transaction_deadline_during_send_retains_one_attempt_and_pending(
    tmp_path, monkeypatch
):
    command, guard, _ = await setup(tmp_path)
    monkeypatch.setattr("custom_components.proxon_hesp.t300_commands.MAX_SECONDS", 0.1)
    writer = command.port.write_register_once

    async def hold(address, value, **kw):
        await writer(address, value, **kw)
        await asyncio.Event().wait()

    command.port.write_register_once = hold
    with pytest.raises(CommandUnconfirmed):
        await run(command)
    assert command.port.writes == 1 and guard.pending and command.inhibited
    assert not command.operation_lock.locked()


async def test_readonly_typed_reconcile_needs_neither_policy_f17_nor_writer(tmp_path):
    command, guard, path = await setup(tmp_path, port=Port("lost_ack"))
    with pytest.raises(CommandUnconfirmed):
        await run(command)
    token = guard.pending["operation_id"]
    port = Port()
    port.words.update(dict(enumerate(TARGET, 200)))
    port.words[39] = 0
    port.single_frame_writes_verified = False
    port.write_register_once = None
    reloaded = T300WriteGuard(
        path, "synthetic-entry", binding=BINDING, require_existing=True
    )
    await reloaded.initialize()
    restarted = T300Commands(port, asyncio.Lock(), WritePolicy(), write_guard=reloaded)
    with pytest.raises(CommandRejected, match="typed_clock"):
        await restarted.reconcile(expected_raw=32, expected_operation_id=token)
    result = await restarted.reconcile_clock_minute(
        expected_words=TARGET, expected_operation_id=token
    )
    assert result.status == "explicitly_reconciled" and not result.acknowledged
    assert result.write_attempted is False and reloaded.pending is None
    assert len(port.calls) == 15 and (3, 39) not in port.calls
    assert all(c[0] in (3, 4) for c in port.calls)
    assert (
        json.loads(path.read_bytes().splitlines()[-1])["result"]["acknowledged"]
        is False
    )


async def test_clock_reconcile_cannot_resolve_a_d04_pending(tmp_path):
    command, guard, _ = await setup(tmp_path)
    token = await guard.arm(
        {
            "capability": "legionella_config",
            "address": 25,
            "requested_raw": 1,
            "before_raw": 0,
            "source_id": "synthetic-D04",
        }
    )
    with pytest.raises(CommandRejected, match="operation_changed"):
        await command.reconcile_clock_minute(
            expected_words=WORDS, expected_operation_id=token
        )
    assert guard.pending and not command.port.calls


async def test_readonly_resolution_cannot_invent_a_missing_ack(tmp_path):
    _, guard, path = await setup(tmp_path)
    token = await guard.arm(clock.minute_intent(WORDS, 32).guard_intent())
    original = path.read_bytes()
    with pytest.raises(WriteGuardError, match="clock_reconciliation"):
        await guard.resolve(
            token,
            {
                "after_words": TARGET,
                "acknowledged": True,
                "error_code": "explicit_read_reconciliation",
            },
            kind="reconciled",
        )
    assert guard.pending and path.read_bytes() == original


async def test_old_d04_v1_history_remains_byte_prefix_and_replays(tmp_path):
    command, guard, path = await setup(tmp_path)
    intent = {
        "capability": "legionella_config",
        "address": 25,
        "requested_raw": 1,
        "before_raw": 0,
        "source_id": "synthetic-D04",
    }
    for requested in (1, 0):
        token = await guard.arm(
            intent | {"requested_raw": requested, "before_raw": 1 - requested}
        )
        await guard.resolve(
            token, {"after_raw": requested, "acknowledged": True, "error_code": None}
        )
    old = path.read_bytes()
    assert len(old.splitlines()) == 5
    assert all(json.loads(r)["version"] == 1 for r in old.splitlines())
    await run(command)
    assert path.read_bytes().startswith(old)
    reloaded = T300WriteGuard(
        path, "synthetic-entry", binding=BINDING, require_existing=True
    )
    await reloaded.initialize()
    assert reloaded.ready and reloaded.pending is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("address", 206),
        ("requested_raw", 33),
        ("before_raw", 31),
        ("source_id", "GLT2150"),
    ],
)
async def test_guard_does_not_accept_arbitrary_clock_writes(field, value, tmp_path):
    _, guard, _ = await setup(tmp_path)
    intent = deepcopy(clock.minute_intent(WORDS, 32).guard_intent())
    intent[field] = value
    with pytest.raises(WriteGuardError):
        await guard.arm(intent)
    assert guard.pending is None


@pytest.mark.parametrize("mode", ["normal", "lost_ack", "busy_late"])
async def test_real_strict_loopback_h201_is_one_fc06_with_global_durable_intent(
    mode, tmp_path, socket_enabled
):
    from custom_components.proxon_hesp.t300_strict_port import (
        StrictPortConfig,
        T300StrictPort,
    )
    from tools.check_t300_strict_port import peer_scope

    async with peer_scope(mode) as peer:
        peer.words.update(dict(enumerate(WORDS, 200)) | {81: 38, 39: 1})
        port = T300StrictPort(
            StrictPortConfig(
                "127.0.0.1",
                peer.port,
                20,
                timeout_seconds=0.15,
                message_spacing_seconds=0,
            )
        )
        command, guard, path = await setup(tmp_path, port=port)

        class Observed(list):
            def append(self, row):
                if row["function"] == 6:
                    event = json.loads(path.read_bytes().splitlines()[-1])
                    assert (
                        event["kind"] == "pending" and event["intent"]["address"] == 201
                    )
                    assert event["operation_id"] == guard.pending["operation_id"]
                super().append(row)

        peer.requests = Observed()
        await port.start()
        try:
            if mode == "normal":
                result = await run(command)
                assert result.acknowledged and guard.pending is None
            else:
                with pytest.raises(CommandUnconfirmed):
                    await run(command)
                assert guard.pending and not port.connected
                assert command.last_result.error_code == (
                    "timeout" if mode == "lost_ack" else "device_busy"
                )
            assert [(r["address"], r["argument"]) for r in peer.writes] == [(201, 32)]
            assert peer.connections == peer.peak_connections == 1
        finally:
            await port.close()


@pytest.mark.parametrize("at", [1, 2, 5, 16, 17, 18, 30])
async def test_clock_owner_revocation_stops_following_requests(tmp_path, at):
    results = []
    cmd, guard, _ = await setup(tmp_path, on_result=results.append)

    def revoke(_fc, _addr):
        if len(cmd.port.calls) == at:
            cmd.revoke_intents()

    write = cmd.port.write_register_once

    async def write_and_check_owner(address, value, **kwargs):
        await write(address, value, **kwargs)
        revoke(6, address)

    cmd.port.hook = revoke
    cmd.port.write_register_once = write_and_check_owner
    with pytest.raises(CommandRejected if at <= 16 else CommandUnconfirmed):
        await run(cmd)
    assert len(cmd.port.calls) == at
    assert (guard.pending is not None) == (at > 16)
    assert cmd.port.writes == int(at > 16)
    assert results == []


@pytest.mark.parametrize("reconcile", [True, False])
async def test_replaced_clock_owner_does_not_publish_terminal_save(tmp_path, reconcile):
    results = []
    cmd, guard, _ = await setup(tmp_path, on_result=results.append)
    original = guard.resolve

    async def resolve_and_revoke(*args, **kwargs):
        await original(*args, **kwargs)
        cmd.revoke_intents()

    guard.resolve = resolve_and_revoke
    if reconcile:
        token = await guard.arm(clock.minute_intent(WORDS, 32).guard_intent())
        action = cmd.reconcile_clock_minute(
            expected_words=WORDS, expected_operation_id=token
        )
    else:
        action = run(cmd)
    with pytest.raises(CommandRejected, match="intent_revoked"):
        await action
    assert guard.pending is None
    assert cmd.port.writes == int(not reconcile)
    assert results == []
