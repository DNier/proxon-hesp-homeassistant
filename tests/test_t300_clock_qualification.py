"""Synthetic calendars, local durable files and local RTU peers only."""

import asyncio
import json
from uuid import uuid4

import pytest

from custom_components.proxon_hesp import t300_clock_qualification as clock
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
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

    def __init__(self):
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
        return [self.words[address]]

    async def write_register_once(self, address, value, *, before_dispatch=None):
        if before_dispatch:
            before_dispatch()
        self.calls.append((6, address, value))
        self.writes += 1
        pytest.fail("unexpected write")


async def setup(tmp_path, *, port=None, policy=None, **kwargs):
    path = tmp_path / "writes.jsonl"
    guard = T300WriteGuard(path, "synthetic-entry", binding=BINDING)
    await guard.initialize()
    commands = T300Commands(
        port or Port(),
        asyncio.Lock(),
        policy or WritePolicy(True, frozenset({"legionella_config"})),
        write_guard=guard,
        **kwargs,
    )
    return commands, guard, path


async def seed_clock(guard, words=WORDS, *, verified=False, overrides=None):
    """Append a synthetic v0.18.1 record without re-enabling a writer."""

    def append():
        path = guard._path
        previous = json.loads(path.read_bytes().splitlines()[-1])
        token = uuid4().hex
        event = {
            **previous,
            "sequence": previous["sequence"] + 1,
            "version": 2,
            "kind": "pending",
            "operation_id": token,
            "intent": {
                "capability": "clock_minute_qualification",
                "address": 201,
                "before_raw": words[1],
                "requested_raw": words[1] + 2,
                "source_id": (
                    "direct-H201-minute-qualification-v1;calendar-procedure-unverified"
                ),
                "expected_words": list(words),
                **(overrides or {}),
            },
            "result": None,
        }
        with path.open("a") as out:
            print(json.dumps(event), file=out)
            if verified:
                print(
                    json.dumps(
                        {
                            **event,
                            "kind": "verified",
                            "sequence": event["sequence"] + 1,
                            "intent": None,
                            "result": {
                                "after_words": [words[0], words[1] + 2, *words[2:]],
                                "acknowledged": True,
                                "error_code": None,
                            },
                        }
                    ),
                    file=out,
                )
        return token

    token = await asyncio.to_thread(append)
    await guard.reload()
    return token


async def test_no_new_clock_grant_intent_or_ack(tmp_path):
    cmd, guard, path = await setup(tmp_path)
    assert not hasattr(cmd, "qualify_clock_minute")
    for extra in (set(), {"legionella_config"}):
        with pytest.raises(ValueError, match="invalid_t300_write_policy"):
            WritePolicy(True, frozenset({clock.CAPABILITY, *extra}))
    header = path.read_bytes()
    with pytest.raises(WriteGuardError, match="guard_clock_write_retired"):
        await guard.arm(clock.minute_intent(WORDS, 32).guard_intent())
    assert path.read_bytes() == header
    token = await seed_clock(guard)
    assert guard.pending["intent"] == clock.minute_intent(WORDS, 32).guard_intent()
    pending = path.read_bytes()
    with pytest.raises(WriteGuardError, match="guard_clock_reconciliation_required"):
        await guard.resolve(
            token, {"after_words": TARGET, "acknowledged": True, "error_code": None}
        )
    with pytest.raises(CommandRejected):
        await cmd.apply(propose_d04(True))
    assert cmd.inhibited and not cmd.port.calls
    assert path.read_bytes() == pending


@pytest.mark.parametrize(
    "hour,minute", [(12, 0), (12, 32), (12, 59), (0, 30), (23, 59)]
)
async def test_manual_sync_requires_ack_and_exact_calendar(tmp_path, hour, minute):
    _, guard, path = await setup(tmp_path)
    await seed_clock(guard, verified=True)
    old = path.read_bytes()
    plan = clock.clock_time_intent(WORDS, hour, minute)
    assert plan.source_id != clock.SOURCE_ID
    target = [hour, minute, *WORDS[2:]]
    assert plan.target_words == tuple(target)
    token = await guard.arm(plan.guard_intent())
    pending = path.read_bytes()
    assert pending.startswith(old) and guard.pending["version"] == 2
    intent = guard.pending["intent"]
    if hour == WORDS[0]:
        assert plan == clock.clock_sync_intent(WORDS, minute)
        assert intent["address"] == 201 and "target_words" not in intent
    else:
        assert intent["address"] == 200 and intent["target_words"] == target
        assert intent["before_raw"] == 12 and intent["requested_raw"] == hour
        assert intent["source_id"] == (
            clock.HOUR_SYNC_SOURCE_ID if minute == 30 else clock.TIME_SYNC_SOURCE_ID
        )
    result = {"after_words": target, "acknowledged": True, "error_code": None}
    for fault in (
        {"acknowledged": False},
        {"error_code": "timeout"},
        {"after_words": WORDS},
        {"after_words": [hour, (minute + 1) % 60, *target[2:]]},
        {"after_words": [13, *target[1:]]},
        {"after_words": target[:6]},
        {"after_words": [2, minute, 7, 25, 10, 26, 1]},
    ):
        with pytest.raises(WriteGuardError, match="guard_clock_result"):
            await guard.resolve(token, result | fault)
        assert path.read_bytes() == pending and guard.pending["operation_id"] == token
    await guard.resolve(token, result)
    reloaded = T300WriteGuard(
        path, "synthetic-entry", binding=BINDING, require_existing=True
    )
    await reloaded.initialize()
    assert reloaded.ready and reloaded.pending is None
    event = json.loads(path.read_bytes().splitlines()[-1])
    assert event["kind"] == "verified" and event["result"] == result


async def test_manual_sync_revalidates_before_image_and_target(tmp_path):
    _, guard, path = await setup(tmp_path)
    header = path.read_bytes()
    intent = clock.clock_sync_intent(WORDS, 17).guard_intent()
    for minute in (30, True, 17.0, -1, 60):
        with pytest.raises(ValueError):
            clock.clock_sync_intent(WORDS, minute)
        with pytest.raises(WriteGuardError, match="invalid_guard_clock_intent"):
            await guard.arm(intent | {"requested_raw": minute})
    for change in (
        {"expected_words": [12, 30, 6, *WORDS[3:]]},
        {"expected_words": WORDS[:6]},
        {"before_raw": 29},
        {"address": 200},
        {"source_id": clock.SOURCE_ID},
        {"source_id": "unrecognized"},
    ):
        with pytest.raises(WriteGuardError, match="invalid_guard_clock_intent"):
            await guard.arm(intent | change)
    assert guard.pending is None and path.read_bytes() == header


async def test_hour_sync_rejects_changed_calendar_and_inconsistent_plan(tmp_path):
    _, guard, path = await setup(tmp_path)
    header = path.read_bytes()
    for hour, minute in ((12, 30), (12.0, 31), (True, 30), (24, 0), (23, 60)):
        with pytest.raises(ValueError):
            clock.clock_time_intent(WORDS, hour, minute)
    with pytest.raises(ValueError, match="ambiguous_local_minute"):
        clock.clock_time_intent([1, 30, 7, 25, 10, 26, 1], 2, 30)
    plan = clock.clock_time_intent(WORDS, 11, 45).guard_intent()
    for change in (
        {"target_words": [11, 45, 1, 7, 12, 26, 1]},
        {"target_words": [11, 45]},
        {"target_words": [12, 45, *WORDS[2:]]},
        {"source_id": clock.HOUR_SYNC_SOURCE_ID},
        {"source_id": clock.SYNC_SOURCE_ID},
        {"address": 201},
        {"requested_raw": 11.0},
    ):
        with pytest.raises(WriteGuardError, match="invalid_guard_clock_intent"):
            await guard.arm(plan | change)
    assert guard.pending is None and path.read_bytes() == header


async def test_expired_deadline_never_enters_a_non_yielding_dispatch_coroutine():
    calls = []

    async def immediate():
        calls.append("dispatch")
        return 1

    with pytest.raises(TimeoutError):
        await clock.before_deadline(immediate(), clock.time.monotonic() - 1)
    assert calls == []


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
    with pytest.raises(ValueError):
        clock.minute_intent(words, target)
    assert command.port.calls == [] and guard.pending is None


@pytest.mark.parametrize("fail_at", [1, 2, 8, 9, 15])
@pytest.mark.parametrize("failure", ["io", "cancel", "revoke", "reconnect", "firmware"])
async def test_interrupted_reconciliation_keeps_pending(tmp_path, fail_at, failure):
    results = []
    cmd, guard, path = await setup(tmp_path, on_result=results.append)
    token = await seed_clock(guard)
    original = path.read_bytes()
    cmd.port.generation = 1
    cmd.port.clock_firmware_epoch = object()

    def interrupt(_fc, _addr):
        if len(cmd.port.calls) != fail_at:
            return
        if failure == "io":
            raise OSError("private synthetic fault")
        if failure == "cancel":
            raise asyncio.CancelledError
        if failure == "reconnect":
            cmd.port.generation += 1
            return
        if failure == "firmware":
            cmd.port.clock_firmware_epoch = None
            return
        cmd.revoke_intents()

    cmd.port.hook = interrupt
    with pytest.raises(
        asyncio.CancelledError if failure == "cancel" else CommandRejected
    ):
        await cmd.reconcile_clock_minute(
            expected_words=WORDS, expected_operation_id=token
        )
    assert len(cmd.port.calls) == fail_at
    assert cmd.inhibited and not cmd.operation_lock.locked()
    assert cmd.port.writes == 0 and not results
    assert path.read_bytes() == original and guard.pending["operation_id"] == token


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_device",
        "invalid_date",
        "mismatch",
        "rollover",
        "stale_id",
        "missing_id",
        "display",
        "save",
    ],
)
async def test_reconciliation_failure_does_not_invent_clock_result(tmp_path, fault):
    cmd, guard, path = await setup(tmp_path)
    token = await seed_clock(guard)
    original = path.read_bytes()
    expected = WORDS
    if fault == "wrong_device":
        cmd.port.words[81] = 37
    if fault == "invalid_date":
        cmd.port.words[203] = 32
    if fault == "mismatch":
        cmd.port.words[201] = 33
    if fault == "rollover":

        def advance(fc, addr):
            if addr == 201 and cmd.port.calls.count((fc, addr)) == 2:
                cmd.port.words[201] += 1

        cmd.port.hook = advance
    if fault == "stale_id":
        token = "z" * 32
    if fault == "missing_id":
        token = None
    if fault == "display":
        expected = WORDS[:6]
    if fault == "save":

        async def fail(*args, **kwargs):
            raise OSError

        guard.resolve = fail
    with pytest.raises(CommandRejected):
        await cmd.reconcile_clock_minute(
            expected_words=expected, expected_operation_id=token
        )
    if fault in ("stale_id", "missing_id", "display"):
        assert not cmd.port.calls
    assert cmd.port.writes == 0 and cmd.last_result is None
    assert path.read_bytes() == original and guard.pending and cmd.inhibited


@pytest.mark.parametrize("manual", [False, True], ids=("legacy", "manual-sync"))
async def test_readonly_typed_reconcile_needs_neither_policy_f17_nor_writer(
    tmp_path, manual
):
    _, guard, path = await setup(tmp_path)
    if manual:
        token = await guard.arm(clock.clock_sync_intent(WORDS, 15).guard_intent())
    else:
        token = await seed_clock(guard)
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
    token = await seed_clock(guard)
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
    await seed_clock(guard, verified=True)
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
        ("before_raw", 30.0),
        ("source_id", "GLT2150"),
    ],
)
async def test_guard_does_not_accept_arbitrary_clock_writes(field, value, tmp_path):
    _, guard, _ = await setup(tmp_path)
    with pytest.raises(WriteGuardError, match="invalid_guard_clock_intent"):
        await seed_clock(guard, overrides={field: value})
    assert not guard.ready


async def test_replaced_clock_owner_does_not_publish_terminal_save(tmp_path):
    results = []
    cmd, guard, _ = await setup(tmp_path, on_result=results.append)
    original = guard.resolve

    async def resolve_and_revoke(*args, **kwargs):
        await original(*args, **kwargs)
        cmd.revoke_intents()

    guard.resolve = resolve_and_revoke
    token = await seed_clock(guard)
    with pytest.raises(CommandRejected, match="intent_revoked"):
        await cmd.reconcile_clock_minute(
            expected_words=WORDS, expected_operation_id=token
        )
    assert guard.pending is None
    assert not cmd.port.writes and not results
