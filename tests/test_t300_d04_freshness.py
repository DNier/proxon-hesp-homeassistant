"""Exercise D04 expiry at the owner and at the strict SDK handoff without I/O."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.proxon_hesp import t300_commands as commands
from custom_components.proxon_hesp import t300_strict_port as strict
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_write_plan import propose_d04
from tests.test_t300_write_guard import make_guard

SECOND = 1_000_000_000
READS = [(4, 81), (3, 39), (3, 25)]
POLICY = WritePolicy(True, frozenset({"legionella_config"}))


@pytest.fixture
async def stack(tmp_path, monkeypatch):
    # Synthetic SDK. Never call start(), never create a connection.
    port = strict.T300StrictPort(strict.StrictPortConfig("127.0.0.1", 4196, 20))
    port._state = "open"
    port._proof = {"synthetic": True}
    path = tmp_path / "proxon_hesp" / "guard.jsonl"
    guard = make_guard(path)
    await guard.initialize()
    log = []
    owner = asyncio.Lock()
    state = SimpleNamespace(
        ns=5 * SECOND,
        log=log,
        port=port,
        path=path,
        guard=guard,
        word=0,
        wait=None,
        after_read=None,
        ready=True,
        after_send=None,
    )
    monkeypatch.setattr(
        commands, "time", SimpleNamespace(monotonic_ns=lambda: state.ns)
    )

    async def read(address, count):
        assert port._lock.locked() and owner.locked() and count == 1
        log.append((4 if address == 81 else 3, address))
        if state.after_read:
            state.after_read(address)
        return [{81: 38, 39: 1, 25: state.word}[address]]

    async def write(address, value):
        assert port._lock.locked() and owner.locked() and guard.pending
        log.append((6, address, value))
        state.word = value
        if state.after_send:
            state.after_send()
        return value

    async def wait(seconds):
        assert owner.locked() and port._lock.locked() and guard.pending
        assert seconds == 0.1
        if state.wait:
            await state.wait()

    port._client = SimpleNamespace(
        connected=True,
        read_input_registers=read,
        read_holding_registers=read,
        write_single_register=write,
        disconnect=AsyncMock(),
    )
    state.writer = port._client
    state.cmd = T300Commands(
        port, owner, POLICY, write_guard=guard, can_write=lambda: state.ready
    )
    state.owner = owner
    monkeypatch.setattr(
        strict,
        "asyncio",
        SimpleNamespace(
            sleep=wait,
            CancelledError=asyncio.CancelledError,
            create_task=asyncio.create_task,
            shield=asyncio.shield,
        ),
    )
    return state


async def apply(stack):
    return await stack.cmd.apply(propose_d04(True), expected_before_raw=0)


async def verify_pending(stack):
    assert stack.log == READS
    assert stack.cmd.inhibited and stack.guard.pending
    persisted = make_guard(stack.path, require_existing=True)
    await persisted.reload()
    assert persisted.pending == stack.guard.pending
    stack.cmd = T300Commands(stack.port, stack.owner, POLICY, write_guard=persisted)
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await apply(stack)
    assert stack.log == READS
    assert not stack.port._lock.locked() and not stack.owner.locked()
    stack.writer.disconnect.assert_not_awaited()


@pytest.mark.parametrize("word", [81, 39, 25])
async def test_old_preflight_rejects_before_more_reads_or_arming(stack, word):
    def late(addr):
        if addr == word:
            stack.ns += 2 * SECOND

    stack.after_read = late
    with pytest.raises(CommandRejected, match="d04_preflight_expired"):
        await apply(stack)
    assert stack.log == READS[: [81, 39, 25].index(word) + 1]
    assert not stack.guard.pending and stack.port.connected


async def test_expired_request_never_starts_preflight(stack):
    async with stack.owner:
        task = asyncio.create_task(apply(stack))
        await asyncio.sleep(0)
        assert not task.done()
        stack.ns += 30 * SECOND
    with pytest.raises(CommandRejected, match="d04_request_expired"):
        await task
    assert not stack.log and not stack.guard.pending


async def test_slow_save_keeps_intent_and_refuses_before_dispatch(stack):
    save = stack.guard.arm

    async def late(intent):
        op = await save(intent)
        stack.ns += 2 * SECOND
        return op

    stack.guard.arm = late
    with pytest.raises(CommandRejected, match="d04_preflight_expired"):
        await apply(stack)
    await verify_pending(stack)


async def test_expired_under_port_lock(stack):
    save = stack.guard.arm
    entered = asyncio.Event()

    async def pause(intent):
        token = await save(intent)
        await stack.port._lock.acquire()
        entered.set()
        return token

    stack.guard.arm = pause
    async with asyncio.timeout(5):
        task = asyncio.create_task(apply(stack))
        await entered.wait()
        stack.ns += 3 * SECOND
        stack.port._lock.release()
        with pytest.raises(CommandRejected, match="d04_preflight_expired"):
            await task
    await verify_pending(stack)


@pytest.mark.parametrize(
    "reason,code",
    [
        ("age", "d04_preflight_expired"),
        ("backwards", "d04_preflight_expired"),
        ("revoke", "intent_revoked"),
        ("closed", "owner_unavailable"),
        ("unready", "readiness_unavailable"),
    ],
)
async def test_revalidate_after_spacing(stack, reason, code):
    async def changed():
        if reason == "age":
            stack.ns += 2 * SECOND
        elif reason == "backwards":
            stack.ns -= 1
        elif reason == "revoke":
            stack.cmd.revoke_intents()
        elif reason == "unready":
            stack.ready = False
        else:
            stack.cmd.close()

    stack.wait = changed
    with pytest.raises(CommandRejected, match=code):
        await apply(stack)
    await verify_pending(stack)


@pytest.mark.parametrize(
    "preflight_ns, handoff_ns",
    [(1_899_999_999, 100_000_000), (0, 199_999_999)],
)
async def test_fresh_handoff_ack_and_readback(stack, preflight_ns, handoff_ns):
    def before(addr):
        if addr == 25 and stack.word == 0:
            stack.ns += preflight_ns

    async def fresh():
        stack.ns += handoff_ns

    stack.after_read = before
    stack.wait = fresh
    result = await apply(stack)
    assert result.status == "readback_verified" and result.acknowledged
    assert stack.log == READS + [(6, 25, 1), (3, 25)]
    assert not stack.guard.pending


@pytest.mark.parametrize("handoff_ns", [200_000_000, 900_000_000, -1])
async def test_stale_target_at_dispatch_keeps_the_reservation(stack, handoff_ns):
    def before(addr):
        if addr == 25:
            stack.ns += 300_000_000

    async def delayed():
        # All three cases would still pass the two-second overall limit.
        stack.ns += handoff_ns

    stack.after_read = before
    stack.wait = delayed
    with pytest.raises(CommandRejected, match="d04_preflight_expired"):
        await apply(stack)
    assert stack.cmd.last_result is None
    await verify_pending(stack)


async def test_error_after_dispatch_never_treated_as_local_expiry(stack):
    def error():
        raise CommandRejected("t300_d04_preflight_expired")

    stack.after_send = error
    with pytest.raises(CommandUnconfirmed):
        await apply(stack)
    assert stack.log == READS + [(6, 25, 1)]
    assert stack.guard.pending and stack.cmd.inhibited
    stack.writer.disconnect.assert_awaited_once()


@pytest.mark.parametrize("word", [81, 39, 25])
async def test_revocation_stops_preflight_even_when_already_at_target(stack, word):
    stack.word = 1

    def revoked(addr):
        if word == addr:
            stack.cmd.revoke_intents()

    stack.after_read = revoked
    with pytest.raises(CommandRejected, match="intent_revoked"):
        await stack.cmd.apply(propose_d04(True), expected_before_raw=1)
    assert stack.log == READS[: [81, 39, 25].index(word) + 1]
    assert not stack.guard.pending


async def test_expired_after_arm_needs_deliberate_matching_read_only_reconciliation(
    stack,
):
    async def late():
        stack.ns += 2 * SECOND

    stack.wait = late
    with pytest.raises(CommandRejected, match="d04_preflight_expired"):
        await apply(stack)
    await verify_pending(stack)
    pending = stack.cmd.write_guard.pending
    op = pending["operation_id"]
    with pytest.raises(CommandRejected, match="operation_changed"):
        await stack.cmd.reconcile(expected_raw=0, expected_operation_id="wrong")
    assert stack.log == READS
    with pytest.raises(CommandRejected, match="value_changed"):
        await stack.cmd.reconcile(expected_raw=1, expected_operation_id=op)
    assert stack.cmd.inhibited and stack.cmd.write_guard.pending == pending
    report = await stack.cmd.reconcile(expected_raw=0, expected_operation_id=op)
    assert report.status == "explicitly_reconciled"
    assert not report.write_attempted and not report.acknowledged
    assert stack.log == READS + [(4, 81), (3, 25)] * 2
    assert not stack.cmd.inhibited
    reopened = make_guard(stack.path, require_existing=True)
    await reopened.reload()
    assert reopened.ready and reopened.pending is None


async def test_cancel_during_spacing_does_not_claim_a_write(stack):
    entered = asyncio.Event()

    async def waiting():
        entered.set()
        await asyncio.Event().wait()

    stack.wait = waiting
    async with asyncio.timeout(5):
        task = asyncio.create_task(apply(stack))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert stack.cmd.last_result is None
    await verify_pending(stack)


async def test_elapsed_begins_at_firmware_request_not_last_response(stack):
    def elapsed(_):
        stack.ns += 650_000_000

    async def remainder():
        stack.ns += 50_000_000

    stack.after_read = elapsed
    stack.wait = remainder
    with pytest.raises(CommandRejected, match="d04_preflight_expired"):
        await apply(stack)
    await verify_pending(stack)


async def test_freshness_does_not_retry_or_undo_slow_valid_response(stack):
    async def fresh():
        stack.ns += 199_999_999

    def late_response():
        stack.ns += 3 * SECOND

    stack.wait = fresh
    stack.after_send = late_response
    response = await apply(stack)
    assert response.status == "readback_verified"
    assert response.acknowledged and not stack.guard.pending
    assert stack.log == READS + [(6, 25, 1), (3, 25)]


@pytest.mark.parametrize("at", ["echo", "readback"])
async def test_owner_revocation_after_dispatch_leaves_d04_unconfirmed(stack, at):
    published = []
    stack.cmd._on_result = published.append
    if at == "echo":
        stack.after_send = stack.cmd.revoke_intents
    else:

        def after_read(address):
            if address == 25 and stack.word == 1:
                stack.cmd.revoke_intents()

        stack.after_read = after_read

    with pytest.raises(CommandUnconfirmed) as caught:
        await apply(stack)
    assert caught.value.result.acknowledged
    assert caught.value.result.error_code == "t300_command_intent_revoked"
    assert stack.log == READS + [(6, 25, 1)] + ([(3, 25)] if at == "readback" else [])
    assert stack.guard.pending and stack.cmd.inhibited and not published
