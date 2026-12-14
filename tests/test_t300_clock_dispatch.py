"""Validate the H201 pre-dispatch gate at a synthetic loopback endpoint."""

import asyncio
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import t300_clock_qualification as clock
from custom_components.proxon_hesp import t300_commands as commands
from custom_components.proxon_hesp.t300_strict_port import (
    StrictPortConfig,
    T300StrictPort,
)
from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard
from custom_components.proxon_hesp.t300_write_plan import propose_d04
from tests.test_t300_clock_qualification import BINDING, WORDS, run, setup
from tools.check_t300_strict_port import peer_scope


@pytest.mark.parametrize(
    "event",
    [
        "expired",
        "boundary",
        "revoked",
        "closed",
        "capture",
        "cancelled",
        "wall_deadline",
        "aborted_deadline",
        "ok",
    ],
)
async def test_last_gate_after_local_wait(tmp_path, monkeypatch, socket_enabled, event):
    # Synthetic time for the two modules only. Event loop and SDK keep their own clocks.
    now = SimpleNamespace(seconds=5.0, ns=5_000_000_000, ready=True)
    time = SimpleNamespace(monotonic_ns=lambda: now.ns, monotonic=lambda: now.seconds)
    monkeypatch.setattr(clock, "time", time)
    monkeypatch.setattr(commands, "time", time)
    async with peer_scope("normal") as peer:
        peer.words.update(dict(enumerate(WORDS, 200)) | {81: 38, 39: 1})
        port = T300StrictPort(
            StrictPortConfig(
                "127.0.0.1",
                peer.port,
                20,
                timeout_seconds=0.25,
                message_spacing_seconds=0,
            )
        )
        cmd, guard, path = await setup(tmp_path, port=port, can_write=lambda: now.ready)
        writer = port.write_register_once

        async def late(address, value, **kw):
            assert guard.pending and len(peer.requests) == 16
            if event == "expired":
                now.ns += 2_000_000_001
            if event == "boundary":
                now.ns += 2_000_000_000
            if event == "revoked":
                cmd.revoke_intents()
            if event == "closed":
                cmd.close()
            if event == "capture":
                now.ready = False
            if event == "wall_deadline":
                now.seconds += 30
            if event == "aborted_deadline":
                raise TimeoutError
            if event == "cancelled":
                raise asyncio.CancelledError
            await writer(address, value, **kw)

        port.write_register_once = late
        await port.start()
        try:
            if event in ("boundary", "ok"):
                result = await run(cmd)
                assert result.acknowledged and result.status == "readback_verified"
                assert not guard.pending
                assert len(peer.requests) == 31
                assert [r["address"] for r in peer.requests if r["function"] == 6] == [
                    201
                ]
                assert peer.words[201] == 32
                return
            reason = (
                asyncio.CancelledError
                if event == "cancelled"
                else commands.CommandRejected
            )
            with pytest.raises(reason):
                await run(cmd)
            assert port.connected and not cmd.operation_lock.locked()
            assert guard.pending and cmd.inhibited and cmd.last_result is None
            expected = [(4, 81), (3, 39)] + [(3, i) for i in range(200, 207)] * 2
            assert [(r["function"], r["address"]) for r in peer.requests] == expected
            assert peer.words[201] == 30
            restored = T300WriteGuard(
                path, "synthetic-entry", binding=BINDING, require_existing=True
            )
            await restored.reload()
            assert restored.pending == guard.pending
            pending = commands.T300Commands(
                port, asyncio.Lock(), cmd.policy, write_guard=restored
            )
            for act in (lambda: run(pending), lambda: pending.apply(propose_d04(True))):
                with pytest.raises(
                    commands.CommandRejected, match="outcome_unconfirmed"
                ):
                    await act()
            assert len(peer.requests) == 16
        finally:
            await port.close()
