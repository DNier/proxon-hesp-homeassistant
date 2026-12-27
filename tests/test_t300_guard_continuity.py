"""A reconciliation must not forget a previously loaded write intent."""

import asyncio
import json

import pytest

from custom_components.proxon_hesp.t300_clock_qualification import minute_intent
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_write_guard import (
    T300WriteGuard,
    WriteGuardError,
)
from tests.test_t300_clock_qualification import seed_clock

BINDING = {
    "profile": "t300_v38_modbus",
    "entry_unique_id": "synthetic-entry",
    "endpoint_sha256": "a" * 64,
    "unit_id": 20,
}
WORDS = [12, 30, 7, 6, 12, 26, 1]
CLOCK = minute_intent(WORDS, 32).guard_intent()
D04 = {
    "capability": "legionella_config",
    "address": 25,
    "requested_raw": 1,
    "before_raw": 0,
    "source_id": "synthetic-D04",
}


class Reader:
    def __init__(self):
        self.calls = []

    async def read_input_registers(self, address, count):
        assert (address, count) == (81, 1)
        self.calls.append(address)
        return [38]

    async def read_holding_registers(self, address, count):
        assert count == 1
        self.calls.append(address)
        return [0 if address == 25 else WORDS[address - 200]]


def guard(path, **kwargs):
    return T300WriteGuard(path, "entry-a", binding=BINDING, **kwargs)


async def reconcile(commands, token, *, typed):
    if typed:
        return await commands.reconcile_clock_minute(
            expected_words=WORDS, expected_operation_id=token
        )
    return await commands.reconcile(expected_raw=0, expected_operation_id=token)


def rewrite_prefix(path):
    # A different valid initialization of the same length and binding.
    head, tail = path.read_bytes().split(b"\n", 1)
    stamp = str(json.loads(head)["recorded_monotonic_ns"]).encode()
    changed = (b"2" if stamp[:1] == b"1" else b"1") + stamp[1:]
    key = b'"recorded_monotonic_ns":'
    new = head.replace(key + stamp, key + changed, 1)
    assert new != head and len(new) == len(head)
    path.write_bytes(new + b"\n" + tail)


@pytest.mark.parametrize("intent", [CLOCK, D04], ids=["clock", "d04"])
@pytest.mark.parametrize("typed", [True, False], ids=["clock_action", "generic_action"])
@pytest.mark.parametrize("fault", ["shorter", "replaced", "prefix", "marker"])
async def test_bad_reload_never_discards_a_known_pending(
    tmp_path, intent, typed, fault
):
    path = tmp_path / "writes.jsonl"
    initial = guard(path)
    await initial.initialize()
    header = path.read_bytes()
    token = await seed_clock(initial) if intent is CLOCK else await initial.arm(intent)
    marker_ok = True
    loaded = guard(path, require_existing=True, marker_valid=lambda: marker_ok)
    await loaded.initialize()
    # Simulate fresh HA runtime, with only the durable pending and no RAM latch.
    commands = T300Commands(Reader(), asyncio.Lock(), WritePolicy(), write_guard=loaded)
    assert commands.inhibited
    if fault == "shorter":
        path.write_bytes(header)
    elif fault == "replaced":
        copy = path.with_suffix(".copy")
        copy.write_bytes(path.read_bytes())
        copy.chmod(0o600)
        copy.replace(path)
    elif fault == "prefix":
        rewrite_prefix(path)
    else:
        marker_ok = False
    snapshot = path.read_bytes()

    with pytest.raises(CommandRejected, match="write_guard_recovery_failed"):
        await reconcile(commands, token, typed=typed)

    assert not loaded.ready and commands.inhibited
    assert loaded.pending == initial.pending
    assert loaded.error_code == (
        "guard_marker_missing" if fault == "marker" else "guard_snapshot_changed"
    )
    assert commands.port.calls == [] and path.read_bytes() == snapshot
    with pytest.raises(WriteGuardError, match="guard_not_ready"):
        await loaded.arm(D04)
    with pytest.raises(WriteGuardError):
        await loaded.reload()
    assert not loaded.ready and loaded.pending == initial.pending


@pytest.mark.parametrize("rewrite", [True, False])
async def test_reload_can_adopt_a_complete_append_only_over_the_same_prefix(
    tmp_path, rewrite
):
    path = tmp_path / "writes.jsonl"
    previous = guard(path)
    await previous.initialize()
    token = await seed_clock(previous)
    other = guard(path, require_existing=True)
    await other.initialize()
    await other.resolve(
        token,
        {
            "after_words": WORDS,
            "acknowledged": False,
            "error_code": "explicit_read_reconciliation",
        },
        kind="reconciled",
    )
    if rewrite:
        rewrite_prefix(path)
        with pytest.raises(WriteGuardError, match="guard_snapshot_changed"):
            await previous.reload()
        assert not previous.ready and previous.pending["operation_id"] == token
    else:
        await previous.reload()
        assert previous.ready and previous.pending is None


@pytest.mark.parametrize("intent", [CLOCK, D04], ids=["clock", "d04"])
async def test_marker_recovery_readopts_identical_ledger_only_explicitly(
    tmp_path, intent
):
    path = tmp_path / "writes.jsonl"
    marker_ok = True
    owner = guard(path, marker_valid=lambda: marker_ok)
    await owner.initialize()
    token = await seed_clock(owner) if intent is CLOCK else await owner.arm(intent)
    commands = T300Commands(Reader(), asyncio.Lock(), WritePolicy(), write_guard=owner)
    marker_ok = False
    with pytest.raises(WriteGuardError, match="guard_marker_missing"):
        await owner.reload()
    marker_ok = True
    assert commands.inhibited and not owner.ready
    result = await reconcile(commands, token, typed=intent is CLOCK)
    assert result.status == "explicitly_reconciled" and not result.acknowledged
    assert owner.ready and owner.pending is None
    assert len(commands.port.calls) == (15 if intent is CLOCK else 2)
