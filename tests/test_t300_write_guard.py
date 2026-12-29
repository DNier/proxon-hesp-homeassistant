"""Synthetic private ledgers and local disk faults; no device or gateway I/O."""

import asyncio
import json
import os
import stat
import threading
from copy import deepcopy

import pytest

from custom_components.proxon_hesp import t300_write_guard as module
from custom_components.proxon_hesp.t300_write_guard import (
    T300WriteGuard,
    WriteGuardError,
)

BINDING = {
    "profile": "t300_v38_modbus",
    "entry_unique_id": "synthetic-entry-uuid",
    "endpoint_sha256": "a" * 64,
    "unit_id": 20,
}
INTENT = {
    "capability": "legionella_config",
    "address": 25,
    "requested_raw": 1,
    "before_raw": 0,
    "source_id": "synthetic-test-source",
}
VERIFIED = {"after_raw": 1, "acknowledged": True, "error_code": None}
RECONCILED = {
    "after_raw": 0,
    "acknowledged": False,
    "error_code": "explicit_read_reconciliation",
}


def make_guard(path, **kwargs):
    return T300WriteGuard(path, "entry-a", binding=BINDING, **kwargs)


@pytest.fixture
async def guard(tmp_path):
    path = tmp_path / "proxon_hesp" / "t300-writes-entry-a.jsonl"
    result = make_guard(path)
    await result.initialize()
    return result, path


def rows(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


async def test_initialization_and_resolution_only_append_private_bound_events(guard):
    owner, path = guard
    assert owner.ready and owner.pending is None
    header = path.read_bytes()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    token = await owner.arm(INTENT)
    armed = path.read_bytes()
    assert armed.startswith(header)
    assert owner.pending["operation_id"] == token
    assert owner.pending["intent"] == INTENT
    assert owner.pending["binding"] == BINDING
    await owner.resolve(token, VERIFIED)
    assert owner.ready and owner.pending is None
    assert path.read_bytes().startswith(armed)
    assert [row["sequence"] for row in rows(path)] == [1, 2, 3]
    assert [row["kind"] for row in rows(path)] == ["initialized", "pending", "verified"]
    assert all(row["entry_id"] == "entry-a" for row in rows(path))
    assert all(row["binding"] == BINDING for row in rows(path))
    assert all("endpoint" not in row for row in rows(path))


async def test_restart_retains_pending_without_replaying_or_resolving_it(guard):
    owner, path = guard
    token = await owner.arm(INTENT)
    original = path.read_bytes()
    restarted = make_guard(path, require_existing=True)
    await restarted.initialize()
    assert restarted.ready and restarted.pending["operation_id"] == token
    assert path.read_bytes() == original
    with pytest.raises(WriteGuardError, match="guard_write_pending"):
        await restarted.arm(INTENT)
    await restarted.resolve(token, RECONCILED, kind="reconciled")
    assert restarted.pending is None
    assert rows(path)[-1]["result"] == RECONCILED


@pytest.mark.parametrize(
    ("ack", "reason"),
    [
        (False, None),
        (False, "LostACK"),
        (True, None),
        (True, "explicit_read_reconciliation"),
        (True, "not_sent_preflight"),
    ],
)
async def test_invalid_reconciliation_cannot_close_a_reservation(guard, ack, reason):
    owner, path = guard
    token = await owner.arm(INTENT)
    original = path.read_bytes()
    result = {**RECONCILED, "acknowledged": ack, "error_code": reason}
    with pytest.raises(WriteGuardError, match="invalid_guard_reconciliation"):
        await owner.resolve(token, result, kind="reconciled")
    assert owner.pending["operation_id"] == token
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "reason", ["explicit_read_reconciliation", "not_sent_preflight"]
)
@pytest.mark.parametrize("after", [0, 1])
async def test_reconciled_result_preserves_actual_observation(guard, reason, after):
    owner, path = guard
    token = await owner.arm(INTENT)
    result = {**RECONCILED, "after_raw": after, "error_code": reason}
    await owner.resolve(token, result, kind="reconciled")
    original = path.read_bytes()
    restarted = make_guard(path, require_existing=True)
    await restarted.initialize()
    assert restarted.ready and restarted.pending is None
    assert rows(path)[-1]["kind"] == "reconciled"
    assert rows(path)[-1]["result"] == result
    assert path.read_bytes() == original


async def test_pending_and_input_binding_are_defensive_copies(guard):
    owner, path = guard
    assert owner.entry_id == "entry-a"
    with pytest.raises(AttributeError):
        owner.entry_id = "entry-b"
    binding_copy = owner.binding
    binding_copy["unit_id"] = 21
    assert owner.binding["unit_id"] == 20
    intent = deepcopy(INTENT)
    await owner.arm(intent)
    intent["requested_raw"] = 0
    copy = owner.pending
    copy["intent"]["requested_raw"] = 0
    copy["binding"]["unit_id"] = 21
    assert owner.pending["intent"]["requested_raw"] == 1
    assert owner.pending["binding"]["unit_id"] == 20
    original_binding = deepcopy(BINDING)
    other = T300WriteGuard(path, "entry-a", binding=original_binding)
    original_binding["unit_id"] = 21
    await other.initialize()
    assert other.pending["binding"]["unit_id"] == 20


async def test_missing_ledger_requires_first_use_and_is_never_recreated_by_reload(
    guard,
):
    owner, path = guard
    path.unlink()
    with pytest.raises(WriteGuardError, match="guard_file_missing"):
        await owner.reload()
    assert not owner.ready and not path.exists()
    with pytest.raises(WriteGuardError, match="guard_not_ready"):
        await owner.initialize()
    with pytest.raises(WriteGuardError, match="guard_not_ready"):
        await owner.arm(INTENT)
    existing_required = make_guard(path, require_existing=True)
    with pytest.raises(WriteGuardError, match="guard_file_missing"):
        await existing_required.initialize()
    assert not path.exists()


async def test_missing_file_during_arm_does_not_create_an_empty_replacement(guard):
    owner, path = guard
    path.unlink()
    with pytest.raises(WriteGuardError, match="guard_file_missing"):
        await owner.arm(INTENT)
    assert not owner.ready and not path.exists()


@pytest.mark.parametrize(
    "field", ["profile", "entry_unique_id", "endpoint_sha256", "unit_id"]
)
async def test_reconfigured_binding_cannot_resolve_an_old_endpoint(guard, field):
    owner, path = guard
    await owner.arm(INTENT)
    changed = deepcopy(BINDING)
    changed[field] = {
        "profile": "other",
        "entry_unique_id": "other",
        "endpoint_sha256": "b" * 64,
        "unit_id": 21,
    }[field]
    if field == "profile":
        with pytest.raises(WriteGuardError, match="invalid_guard_binding"):
            T300WriteGuard(path, "entry-a", binding=changed)
    else:
        other = T300WriteGuard(path, "entry-a", binding=changed)
        with pytest.raises(
            WriteGuardError, match="guard_identity_or_sequence_mismatch"
        ):
            await other.initialize()
        assert not other.ready


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("address", 39),
        ("address", True),
        ("capability", "clock"),
        ("requested_raw", True),
        ("requested_raw", 2),
        ("before_raw", 65535),
        ("source_id", ""),
        ("source_id", "private\nmessage"),
    ],
)
async def test_arm_rejects_non_allowlisted_intents_without_appending(
    guard, field, value
):
    owner, path = guard
    before = path.read_bytes()
    intent = {**INTENT, field: value}
    with pytest.raises(WriteGuardError):
        await owner.arm(intent)
    assert owner.ready and path.read_bytes() == before


async def test_target_temperature_is_the_only_other_single_word_capability(guard):
    owner, _ = guard
    intent = {
        **INTENT,
        "capability": "target_temperature",
        "address": 0,
        "requested_raw": 490,
        "before_raw": 480,
    }
    token = await owner.arm(intent)
    await owner.resolve(token, {**VERIFIED, "after_raw": 490})
    assert owner.pending is None


async def test_wrong_token_or_unverified_result_never_clears_the_latch(guard):
    owner, path = guard
    token = await owner.arm(INTENT)
    before = path.read_bytes()
    with pytest.raises(WriteGuardError, match="guard_resolution_token_mismatch"):
        await owner.resolve("00000000000040008000000000000000", VERIFIED)
    for result in [
        {**VERIFIED, "acknowledged": False},
        {**VERIFIED, "after_raw": 0},
        {**VERIFIED, "error_code": "LostACK"},
    ]:
        with pytest.raises(WriteGuardError, match="unverified_guard_result"):
            await owner.resolve(token, result)
    assert owner.pending["operation_id"] == token
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "fault",
    [
        "torn",
        "duplicate_key",
        "duplicate_sequence",
        "mixed_entry",
        "wrong_token",
        "second_header",
    ],
)
async def test_corrupt_or_contradictory_history_is_never_repaired(guard, fault):
    owner, path = guard
    token = await owner.arm(INTENT)
    await owner.resolve(token, VERIFIED)
    content = rows(path)
    if fault == "torn":
        raw = path.read_bytes()[:-2]
    elif fault == "duplicate_key":
        raw = path.read_bytes().replace(b'"version":1', b'"version":1,"version":1', 1)
    else:
        if fault == "duplicate_sequence":
            content[2]["sequence"] = 2
        elif fault == "mixed_entry":
            content[1]["entry_id"] = "entry-b"
        elif fault == "wrong_token":
            content[2]["operation_id"] = "b" * 32
        else:
            content[2]["kind"] = "initialized"
        raw = b"".join(json.dumps(row).encode() + b"\n" for row in content)
    path.write_bytes(raw)
    restarted = make_guard(path)
    with pytest.raises(WriteGuardError):
        await restarted.initialize()
    assert not restarted.ready
    assert path.read_bytes() == raw


async def test_symlink_fifo_and_broad_permissions_are_rejected(guard, tmp_path):
    _, path = guard
    link = tmp_path / "link.jsonl"
    link.symlink_to(path)
    with pytest.raises(WriteGuardError):
        await make_guard(link).initialize()
    pipe = tmp_path / "pipe.jsonl"
    os.mkfifo(pipe, mode=0o600)
    with pytest.raises(WriteGuardError, match="unsafe_guard_file"):
        await make_guard(pipe).initialize()
    path.chmod(0o644)
    with pytest.raises(WriteGuardError, match="unsafe_guard_file"):
        await make_guard(path).initialize()


async def test_a_second_loaded_owner_cannot_append_over_another_pending(guard):
    owner, path = guard
    other = make_guard(path)
    await other.initialize()
    await owner.arm(INTENT)
    before = path.read_bytes()
    with pytest.raises(WriteGuardError, match="guard_snapshot_changed"):
        await other.arm(INTENT)
    assert not other.ready and path.read_bytes() == before
    await other.reload()
    assert other.ready and other.pending is not None


@pytest.mark.parametrize("limit", ["events", "bytes"])
async def test_arm_reserves_capacity_for_its_resolution(guard, monkeypatch, limit):
    owner, path = guard
    before = path.read_bytes()
    monkeypatch.setattr(
        module,
        "MAX_EVENTS" if limit == "events" else "MAX_BYTES",
        2 if limit == "events" else len(before) + module.MAX_LINE_BYTES,
    )
    with pytest.raises(WriteGuardError, match="guard_limit_reached"):
        await owner.arm(INTENT)
    assert not owner.ready and path.read_bytes() == before


async def test_resolve_fsync_failure_leaves_ram_latched_and_requires_explicit_reload(
    guard, monkeypatch
):
    owner, path = guard
    token = await owner.arm(INTENT)

    def fail(_fd):
        raise OSError("private disk error must not escape")

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "fsync", fail)
        with pytest.raises(WriteGuardError, match="^guard_io_failed$"):
            await owner.resolve(token, VERIFIED)
    assert not owner.ready and owner.pending["operation_id"] == token
    with pytest.raises(WriteGuardError, match="guard_not_ready"):
        await owner.arm(INTENT)
    # The complete resolution happened to reach this filesystem, despite the
    # failed durability call. Only explicit reload may adopt those disk bytes.
    await owner.reload()
    assert owner.ready and owner.pending is None


@pytest.mark.parametrize("phase", ["before", "after"])
@pytest.mark.parametrize("operation", ["arm", "resolve"])
async def test_cancellation_settles_owned_fsync_and_adopts_its_durable_state(
    guard, monkeypatch, phase, operation
):
    owner, path = guard
    token = await owner.arm(INTENT) if operation == "resolve" else None
    entered, release = threading.Event(), threading.Event()
    real_fsync = module.os.fsync

    def delayed_fsync(fd):
        if phase == "after":
            real_fsync(fd)
        entered.set()
        assert release.wait(5)
        if phase == "before":
            real_fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "fsync", delayed_fsync)
        task = asyncio.create_task(
            owner.arm(INTENT) if operation == "arm" else owner.resolve(token, VERIFIED)
        )
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert owner.ready
    assert (owner.pending is not None) == (operation == "arm")
    restarted = make_guard(path, require_existing=True)
    await restarted.initialize()
    assert restarted.pending == owner.pending


async def test_cancel_while_waiting_for_the_guard_does_not_append(guard):
    owner, path = guard
    before = path.read_bytes()
    await owner._lock.acquire()
    task = asyncio.create_task(owner.arm(INTENT))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    owner._lock.release()
    assert owner.ready and owner.pending is None and path.read_bytes() == before


async def test_partial_append_preserves_prefix_and_is_not_silently_repaired(
    guard, monkeypatch
):
    owner, path = guard
    original = path.read_bytes()
    real_write = module.os.write
    calls = 0

    def partial_write(fd, raw):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_write(fd, raw[:20])
        raise OSError("private partial append failure")

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "write", partial_write)
        with pytest.raises(WriteGuardError, match="guard_io_failed"):
            await owner.arm(INTENT)
    broken = path.read_bytes()
    assert broken.startswith(original) and len(broken) == len(original) + 20
    assert not owner.ready
    with pytest.raises(WriteGuardError, match="invalid_guard_file_size_or_tail"):
        await owner.reload()
    assert path.read_bytes() == broken


async def test_creation_requires_file_and_directory_durability(tmp_path, monkeypatch):
    path = tmp_path / "new-parent" / "t300-writes-entry-a.jsonl"
    synced = []
    real_fsync = module.os.fsync

    def observe(fd):
        synced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real_fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "fsync", observe)
        owner = make_guard(path)
        await owner.initialize()
    assert owner.ready
    assert synced == [False, True, True]


async def test_directory_fsync_failure_does_not_claim_initialized(
    tmp_path, monkeypatch
):
    path = tmp_path / "t300-writes-entry-a.jsonl"
    real_fsync = module.os.fsync

    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("private directory sync failure")
        real_fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "fsync", fail_directory)
        owner = make_guard(path)
        with pytest.raises(WriteGuardError, match="guard_io_failed"):
            await owner.initialize()
    assert not owner.ready
    with pytest.raises(WriteGuardError, match="guard_not_ready"):
        await owner.arm(INTENT)


async def test_arm_cannot_bypass_an_uncommitted_parent_after_explicit_reload(
    guard, monkeypatch
):
    owner, path = guard
    before = path.read_bytes()
    real_fsync = module.os.fsync

    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("private directory sync failure")
        real_fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "fsync", fail_directory)
        with pytest.raises(WriteGuardError, match="guard_io_failed"):
            await owner.arm(INTENT)
    assert not owner.ready and path.read_bytes().startswith(before)
    await owner.reload()
    assert owner.pending is not None


async def test_cancelled_executor_job_never_leaves_a_ready_guard(guard):
    owner, _ = guard

    async def cancelled_executor(_function, *_args):
        raise asyncio.CancelledError

    owner._executor = cancelled_executor
    with pytest.raises(asyncio.CancelledError):
        await owner.arm(INTENT)
    assert not owner.ready and owner.error_code == "guard_io_cancelled"
