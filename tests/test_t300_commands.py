"""Offline command transactions: faults must never cause another write."""

import asyncio
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.proxon_hesp import t300_commands as commands
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_strict_port import StrictPortError
from custom_components.proxon_hesp.t300_write_plan import (
    WriteRange,
    propose_clock,
    propose_d04,
    propose_target_temperature,
)


class Port:
    """Synthetic, explicitly single-attempt port. No sockets or real unit."""

    single_frame_writes_verified = True

    def __init__(self, mode="normal"):
        self.mode = mode
        self.words = {(4, 81): 38, (3, 39): 1, (3, 25): 0, (3, 0): 495}
        self.calls = []
        self.writes = 0
        self.last_address = None

    async def _read(self, function, address, count):
        assert count == 1
        self.calls.append((function, address))
        await asyncio.sleep(0)
        if self.writes and address == self.last_address:
            if self.mode == "readback_failure":
                raise OSError("synthetic readback fault")
            if self.mode == "cancel_readback":
                raise asyncio.CancelledError
        word = self.words[function, address]
        if isinstance(word, BaseException):
            raise word
        return [word]

    async def read_input_registers(self, address, count):
        return await self._read(4, address, count)

    async def read_holding_registers(self, address, count):
        return await self._read(3, address, count)

    async def write_register_once(self, address, value, *, before_dispatch=None):
        if before_dispatch is not None:
            before_dispatch()
        self.calls.append((6, address, value))
        self.writes += 1
        self.last_address = address
        await asyncio.sleep(0)
        if self.mode == "not_applied":
            return
        self.words[3, address] = value
        if self.mode == "lost_ack":
            raise TimeoutError("synthetic response lost after application")
        if self.mode == "cancel_write":
            raise asyncio.CancelledError


class MemoryGuard:
    """Explicit in-memory test double; production requires the durable ledger."""

    ready = True

    def __init__(self):
        self.pending = None

    async def arm(self, intent):
        assert self.pending is None
        operation_id = uuid.uuid4().hex
        self.pending = {"operation_id": operation_id, "intent": dict(intent)}
        return operation_id

    async def resolve(self, operation_id, result, *, kind):
        assert self.pending["operation_id"] == operation_id
        assert kind in ("verified", "reconciled")
        self.pending = None

    async def reload(self):
        pass


def controller(port=None, *, capabilities=None, limits=None, enabled=True):
    return T300Commands(
        port or Port(),
        asyncio.Lock(),
        WritePolicy(
            enabled,
            frozenset({"legionella_config"} if capabilities is None else capabilities),
            limits,
        ),
        write_guard=MemoryGuard(),
    )


@pytest.mark.parametrize("cause", ["disabled", "capability", "unverified", "missing"])
async def test_denied_commands_do_no_io(cause):
    port = Port()
    command = controller(port)
    if cause == "disabled":
        command = controller(port, enabled=False)
    elif cause == "capability":
        command = controller(port, capabilities=set())
    elif cause == "unverified":
        port.single_frame_writes_verified = False
    else:
        port.write_register_once = None
    with pytest.raises(CommandRejected):
        await command.apply(propose_d04(True))
    assert port.calls == []


async def test_native_unit_without_a_verified_adapter_is_refused_before_io():
    # A ModbusUnit has write_register(), not a single-frame proof or adapter.
    native_unit = type(
        "NativeUnitShape",
        (),
        {"write_register": AsyncMock(), "read_input_registers": AsyncMock()},
    )()
    command = controller(native_unit)
    with pytest.raises(CommandRejected, match="transport_unverified"):
        await command.apply(propose_d04(True))
    native_unit.write_register.assert_not_awaited()
    native_unit.read_input_registers.assert_not_awaited()


@pytest.mark.parametrize(
    "identity,word,code",
    [
        ((4, 81), 39, "unsupported_t300_firmware"),
        ((3, 39), 0, "modbus_write_not_enabled"),
        ((3, 39), 2, "modbus_write_not_enabled"),
        ((3, 25), 2, "preflight_read_failed"),
        ((3, 25), 65535, "preflight_read_failed"),
        ((3, 25), True, "preflight_read_failed"),
        ((4, 81), OSError("synthetic failure"), "preflight_read_failed"),
    ],
)
async def test_fresh_preflight_failures_cannot_write(identity, word, code):
    port = Port()
    port.words[identity] = word
    with pytest.raises(CommandRejected, match=code):
        await controller(port).apply(propose_d04(True))
    assert port.writes == 0
    assert not any(call[0] == 6 for call in port.calls)


async def test_d04_success_has_fresh_preflight_one_write_and_readback():
    port = Port()
    result = await controller(port).apply(propose_d04(True), expected_before_raw=0)
    assert port.calls == [(4, 81), (3, 39), (3, 25), (6, 25, 1), (3, 25)]
    assert result.status == "readback_verified"
    assert result.acknowledged and result.write_attempted
    assert (result.before_raw, result.after_raw) == (0, 1)
    assert port.words[3, 39] == 1  # Permission was only read.


async def test_already_desired_state_does_not_send_a_write():
    port = Port()
    result = await controller(port).apply(propose_d04(False))
    assert result.status == "unchanged"
    assert not result.write_attempted and not result.acknowledged
    assert port.writes == 0


async def test_changed_expected_before_value_aborts_the_concrete_intent():
    port = Port()
    with pytest.raises(CommandRejected, match="before_value_changed"):
        await controller(port).apply(propose_d04(True), expected_before_raw=1)
    assert port.writes == 0


@pytest.mark.parametrize("failure", ["closed", "cancelled", "timeout"])
async def test_port_failure_before_admission_never_attempts_readback(failure):
    port = Port()
    command = controller(port)
    callbacks = []

    async def stop_early(address, value, *, before_dispatch):
        callbacks.append(before_dispatch)
        if failure == "cancelled":
            raise asyncio.CancelledError
        if failure == "closed":
            raise StrictPortError("port_not_open")
        raise TimeoutError

    port.write_register_once = stop_early
    expected = asyncio.CancelledError if failure == "cancelled" else CommandRejected
    with pytest.raises(expected):
        await command.apply(propose_d04(True))
    assert command.inhibited and command.write_guard.pending
    assert command.last_result is None
    assert port.writes == 0 and port.calls == [(4, 81), (3, 39), (3, 25)]
    with pytest.raises(CommandRejected, match="invalid_dispatch"):
        callbacks[0]()


@pytest.mark.parametrize("fault", ["missing", "ignored_refusal", "duplicate"])
async def test_adapter_return_requires_exactly_one_successful_admission(fault):
    port = Port()
    command = controller(port)
    callbacks = []

    async def broken(address, value, *, before_dispatch):
        callbacks.append(before_dispatch)
        if fault == "ignored_refusal":
            command.revoke_intents()
            with pytest.raises(CommandRejected, match="intent_revoked"):
                before_dispatch()
        if fault == "duplicate":
            before_dispatch()
            with pytest.raises(CommandRejected, match="invalid_dispatch"):
                before_dispatch()
        # A concurrent display edit would match even without a single write.
        port.words[3, address] = value

    port.write_register_once = broken
    with pytest.raises(CommandUnconfirmed) as error:
        await command.apply(propose_d04(True))
    result = error.value.result
    assert result.write_attempted is (True if fault == "duplicate" else None)
    assert not result.acknowledged and result.after_raw is None
    assert result.error_code == "t300_invalid_dispatch"
    assert command.inhibited
    token = command.write_guard.pending["operation_id"]
    assert result.operation_id == token
    with pytest.raises(CommandRejected, match="invalid_dispatch"):
        callbacks[0]()
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await command.apply(propose_d04(True))
    assert port.calls == [(4, 81), (3, 39), (3, 25)]
    observed = await command.reconcile(expected_raw=1, expected_operation_id=token)
    assert not observed.acknowledged and not observed.write_attempted
    assert not command.inhibited and port.writes == 0
    assert port.calls[3:] == [(4, 81), (3, 25)]


async def test_lost_ack_reads_actual_state_without_repeating_the_write():
    port = Port("lost_ack")
    command = controller(port)
    with pytest.raises(CommandUnconfirmed) as error:
        await command.apply(propose_d04(True))
    result = error.value.result
    assert result.status == "outcome_unconfirmed"
    assert not result.acknowledged
    assert result.after_raw == 1
    assert port.writes == 1
    assert command.inhibited
    calls = list(port.calls)
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await command.apply(propose_d04(True))
    assert port.calls == calls
    await command.reconcile(
        expected_raw=1,
        expected_operation_id=command.write_guard.pending["operation_id"],
    )
    second = await command.apply(propose_d04(True))
    assert second.status == "unchanged"
    assert port.writes == 1


@pytest.mark.parametrize("mode", ["not_applied", "readback_failure"])
async def test_unconfirmed_outcome_latches_all_later_writes(mode):
    port = Port(mode)
    command = controller(port)
    with pytest.raises(CommandUnconfirmed) as error:
        await command.apply(propose_d04(True))
    assert error.value.result.write_attempted
    assert command.inhibited and port.writes == 1
    prior_calls = list(port.calls)
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await command.apply(propose_d04(False))
    assert port.calls == prior_calls


@pytest.mark.parametrize("mode", ["cancel_write", "cancel_readback"])
async def test_cancellation_after_write_does_not_retry_or_claim_success(mode):
    port = Port(mode)
    command = controller(port)
    with pytest.raises(asyncio.CancelledError):
        await command.apply(propose_d04(True))
    assert port.writes == 1
    assert command.inhibited
    assert command.last_result.status == "outcome_unconfirmed"
    assert not command.operation_lock.locked()


async def test_explicit_reconciliation_is_read_only_and_requires_current_value():
    port = Port("not_applied")
    command = controller(port)
    with pytest.raises(CommandUnconfirmed):
        await command.apply(propose_d04(True))
    with pytest.raises(CommandRejected, match="reconciliation_value_changed"):
        await command.reconcile(
            expected_raw=1,
            expected_operation_id=command.write_guard.pending["operation_id"],
        )
    assert command.inhibited
    result = await command.reconcile(
        expected_raw=0,
        expected_operation_id=command.write_guard.pending["operation_id"],
    )
    assert result.status == "explicitly_reconciled"
    assert not result.write_attempted
    assert not command.inhibited
    assert port.writes == 1


@pytest.mark.parametrize("profile", [None, "target_temperature"])
async def test_legacy_temperature_requires_a_fresh_target_at_dispatch(
    profile, monkeypatch
):
    port = Port()
    port.config = SimpleNamespace(reference_control=profile)
    limits = WriteRange(20, 55, 0.1, "synthetic-device-acceptance")
    owner = controller(port, capabilities={"target_temperature"}, limits=limits)
    write = port.write_register_once
    now = 0

    async def stalled(*args, **kwargs):
        nonlocal now
        now += 200_000_000
        await write(*args, **kwargs)

    monkeypatch.setattr(commands, "time", SimpleNamespace(monotonic_ns=lambda: now))
    monkeypatch.setattr(port, "write_register_once", stalled)
    with pytest.raises(CommandRejected, match="h0_preflight_expired"):
        await owner.apply(
            propose_target_temperature(49, write_range=limits), expected_before_raw=495
        )
    assert port.calls == [(4, 81), (3, 39), (3, 0)]
    assert not port.writes and owner.inhibited and owner.write_guard.pending


async def test_temperature_uses_only_the_explicit_policy_range():
    port = Port()
    limits = WriteRange(20, 55, 1, "synthetic-device-acceptance")
    command = controller(port, capabilities={"target_temperature"}, limits=limits)
    result = await command.apply(
        propose_target_temperature(49, write_range=limits), expected_before_raw=495
    )
    assert result.after_raw == 490
    assert (6, 0, 490) in port.calls
    different = WriteRange(10, 65, 1, "different-unapproved-source")
    with pytest.raises(CommandRejected, match="unapproved_temperature_write_range"):
        await command.apply(propose_target_temperature(60, write_range=different))
    assert port.writes == 1


async def test_clock_proposal_cannot_be_executed_as_single_register_command():
    port = Port()
    target = propose_clock(
        datetime(2027, 1, 1, 16, 20, tzinfo=UTC),
        timezone=ZoneInfo("Europe/Berlin"),
        before_format=1,
    )
    with pytest.raises(CommandRejected, match="unsupported_t300_write_intent"):
        await controller(port).apply(target)
    assert port.calls == []


async def test_complete_commands_and_owner_poll_share_one_lock():
    port = Port()
    command = controller(port)
    timeline = []

    async def owner_poll():
        async with command.operation_lock:
            timeline.append("poll_start")
            await port.read_input_registers(81, 1)
            await asyncio.sleep(0)
            assert port.writes == 0
            timeline.append("poll_end")

    async def write():
        await command.apply(propose_d04(True))
        timeline.append("command_end")

    await asyncio.gather(owner_poll(), write())
    assert timeline == ["poll_start", "poll_end", "command_end"]
    assert port.writes == 1


async def test_a_queued_command_rechecks_the_current_policy_under_the_lock():
    port = Port()
    command = controller(port)
    await command.operation_lock.acquire()
    task = asyncio.create_task(command.apply(propose_d04(True)))
    await asyncio.sleep(0)
    command.policy = WritePolicy()
    command.operation_lock.release()
    with pytest.raises(CommandRejected, match="writes_disabled"):
        await task
    assert port.calls == []


async def test_a_queued_temperature_uses_the_latest_approved_range():
    port = Port()
    old_limits = WriteRange(20, 70, 1, "synthetic-old-range")
    new_limits = WriteRange(20, 55, 1, "synthetic-new-range")
    command = controller(port, capabilities={"target_temperature"}, limits=old_limits)
    await command.operation_lock.acquire()
    task = asyncio.create_task(
        command.apply(propose_target_temperature(60, write_range=old_limits))
    )
    await asyncio.sleep(0)
    command.policy = WritePolicy(True, frozenset({"target_temperature"}), new_limits)
    command.operation_lock.release()
    with pytest.raises(CommandRejected, match="unapproved_temperature_write_range"):
        await task
    assert port.calls == []


async def test_policy_revocation_during_preflight_prevents_the_write():
    port = Port()
    command = controller(port)
    original = port.read_holding_registers

    async def read(address, count):
        words = await original(address, count)
        if address == 25:
            command.policy = WritePolicy()
        return words

    port.read_holding_registers = read
    with pytest.raises(CommandRejected, match="writes_disabled"):
        await command.apply(propose_d04(True))
    assert port.writes == 0


async def test_targets_outside_the_readback_model_never_reach_the_writer():
    port = Port()
    limits = WriteRange(20, 100, 1, "synthetic-expanded-policy")
    command = controller(port, capabilities={"target_temperature"}, limits=limits)
    with pytest.raises(CommandRejected, match="target_outside_readback_model"):
        await command.apply(propose_target_temperature(90, write_range=limits))
    assert port.calls == []


async def test_an_initialized_guard_is_required_before_any_preflight_io():
    port = Port()
    command = T300Commands(
        port, asyncio.Lock(), WritePolicy(True, frozenset({"legionella_config"}))
    )
    with pytest.raises(CommandRejected, match="durable_write_guard_unavailable"):
        await command.apply(propose_d04(True))
    assert port.calls == []


async def test_close_revokes_a_queued_command_before_the_owner_lock_is_available():
    port = Port()
    command = controller(port)
    async with command.operation_lock:
        pending = asyncio.create_task(command.apply(propose_d04(True)))
        await asyncio.sleep(0)
        command.close()
    with pytest.raises(CommandRejected, match="owner_unavailable"):
        await pending
    assert port.calls == []


async def test_disable_then_enable_cannot_resurrect_a_queued_intent():
    port = Port()
    command = controller(port)
    original_policy = command.policy
    async with command.operation_lock:
        pending = asyncio.create_task(command.apply(propose_d04(True)))
        await asyncio.sleep(0)
        command.policy = WritePolicy()
        command.policy = original_policy
    with pytest.raises(CommandRejected, match="intent_revoked"):
        await pending
    assert port.calls == []


async def test_revocation_while_persisting_leaves_pending_but_sends_no_write():
    port = Port()
    command = controller(port)
    arm = command.write_guard.arm

    async def persist_then_revoke(intent):
        token = await arm(intent)
        command.policy = WritePolicy()
        return token

    command.write_guard.arm = persist_then_revoke
    with pytest.raises(CommandRejected, match="writes_disabled"):
        await command.apply(propose_d04(True))
    assert port.writes == 0
    assert command.write_guard.pending is not None
    assert command.inhibited


async def test_lost_owner_identity_during_preflight_cannot_write():
    port = Port()
    command = controller(port)
    current = True
    command._is_current = lambda: current
    read = port.read_holding_registers

    async def lose_owner(address, count):
        nonlocal current
        words = await read(address, count)
        if address == 25:
            current = False
        return words

    port.read_holding_registers = lose_owner
    with pytest.raises(CommandRejected, match="owner_unavailable"):
        await command.apply(propose_d04(True))
    assert port.writes == 0


async def test_confirmation_save_failure_keeps_successful_device_write_inhibited():
    port = Port()
    command = controller(port)

    async def fail_confirmation(*_args, **_kwargs):
        raise OSError("private storage failure must not be surfaced")

    command.write_guard.resolve = fail_confirmation
    with pytest.raises(CommandUnconfirmed) as error:
        await command.apply(propose_d04(True))
    assert error.value.result.error_code == "confirmation_save_failed"
    assert error.value.result.after_raw == 1
    assert command.inhibited
    assert port.writes == 1
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await command.apply(propose_d04(False))
    assert port.writes == 1


async def test_reconciliation_requires_the_concrete_pending_operation():
    port = Port("lost_ack")
    command = controller(port)
    with pytest.raises(CommandUnconfirmed):
        await command.apply(propose_d04(True))
    calls = list(port.calls)
    with pytest.raises(CommandRejected, match="operation_changed"):
        await command.reconcile(expected_raw=1, expected_operation_id="stale-operation")
    assert port.calls == calls
    assert command.inhibited


@pytest.mark.parametrize("where", ["reload", "firmware", "readback", "unchanged"])
async def test_generic_reconciliation_does_not_outlive_owner(where):
    port = Port("lost_ack")
    cmd = controller(port)
    with pytest.raises(CommandUnconfirmed):
        await cmd.apply(propose_d04(True))
    before = cmd.write_guard.pending
    previous = port.writes
    port.calls.clear()
    reload_guard = cmd.write_guard.reload
    read = port._read

    async def reload_with_revocation():
        await reload_guard()
        if where == "reload":
            cmd.revoke_intents()

    async def read_then_revoke(function, address, count):
        word = await read(function, address, count)
        if (where, address) in (("firmware", 81), ("readback", 25)):
            cmd.revoke_intents()
        return word

    cmd.write_guard.reload = reload_with_revocation
    port._read = read_then_revoke
    action = cmd.reconcile(expected_raw=1, expected_operation_id=before["operation_id"])
    if where == "unchanged":
        result = await action
        assert result.status == "explicitly_reconciled" and not result.acknowledged
        assert not cmd.inhibited and cmd.write_guard.pending is None
    else:
        with pytest.raises(CommandRejected, match="intent_revoked"):
            await action
        assert cmd.inhibited and cmd.write_guard.pending == before
    length = {"reload": 0, "firmware": 1, "readback": 2, "unchanged": 2}[where]
    assert port.calls == [(4, 81), (3, 25)][:length]
    assert port.writes == previous == 1 and not cmd.operation_lock.locked()
