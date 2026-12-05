"""One real loopback SDK owner plus the durable controller, never a real T300."""

import asyncio
import hashlib
import json

import pytest

from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_strict_port import (
    StrictPortConfig,
    T300StrictPort,
)
from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard
from custom_components.proxon_hesp.t300_write_plan import propose_d04
from tools.check_t300_strict_port import peer_scope


@pytest.mark.parametrize("mode", ["normal", "lost_ack", "busy_late"])
async def test_real_transport_and_durable_controller_never_replay_an_fc06(
    mode, tmp_path, socket_enabled
):
    async with peer_scope(mode) as peer:
        # Invented words, in an isolated responder whose only permitted target
        # is its fresh ephemeral 127.0.0.1 socket. No HA gateway is consulted.
        peer.words.update({81: 38, 39: 1, 25: 0})
        config = StrictPortConfig(
            "127.0.0.1",
            peer.port,
            20,
            timeout_seconds=0.15,
            message_spacing_seconds=0,
        )
        port = T300StrictPort(config)
        path = tmp_path / "writes.jsonl"
        binding = {
            "profile": "t300_v38_modbus",
            "entry_unique_id": "synthetic-pipeline",
            "endpoint_sha256": hashlib.sha256(config.device.encode()).hexdigest(),
            "unit_id": 20,
        }
        guard = T300WriteGuard(path, "synthetic-entry", binding=binding)
        await guard.initialize()

        class ObservedRequests(list):
            def append(self, row):
                if row["function"] == 6:
                    # Check actual file contents at the peer's receive boundary,
                    # not only the controller's in-memory intent flag.
                    event = json.loads(path.read_bytes().splitlines()[-1])
                    assert event["kind"] == "pending"
                    assert event["operation_id"] == guard.pending["operation_id"]
                    assert event["intent"]["requested_raw"] == row["argument"]
                super().append(row)

        peer.requests = ObservedRequests()
        operation_lock = asyncio.Lock()
        command = T300Commands(
            port,
            operation_lock,
            WritePolicy(True, frozenset({"legionella_config"})),
            write_guard=guard,
        )
        await port.start()
        try:
            if mode == "normal":
                result = await command.apply(propose_d04(True), expected_before_raw=0)
                assert result.status == "readback_verified"
                assert result.acknowledged is True
                assert guard.pending is None
                assert peer.connections == 1
                assert [r["function"] for r in peer.requests] == [4, 3, 3, 6, 3]
            else:
                with pytest.raises(CommandUnconfirmed):
                    await command.apply(propose_d04(True), expected_before_raw=0)
                assert command.inhibited
                assert guard.pending is not None
                assert not port.connected
                assert command.last_result.error_code == (
                    "timeout" if mode == "lost_ack" else "device_busy"
                )
                pending = guard.pending
                before = list(peer.requests)
                with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
                    await command.apply(propose_d04(False))
                assert peer.requests == before
                if mode == "busy_late":
                    # Busy can still be followed by application in this invented
                    # adversarial peer. It must not be interpreted as no effect.
                    await asyncio.wait_for(peer.late_attempted.wait(), 1)
                peer.mode = "normal"
                await port.reconnect()  # An explicit new connection, no replay.
                reloaded = T300WriteGuard(
                    path, "synthetic-entry", binding=binding, require_existing=True
                )
                await reloaded.initialize()
                restarted = T300Commands(
                    port, operation_lock, command.policy, write_guard=reloaded
                )
                assert restarted.inhibited
                result = await restarted.reconcile(
                    expected_operation_id=pending["operation_id"], expected_raw=1
                )
                assert result.write_attempted is False
                assert reloaded.pending is None
                assert not restarted.inhibited
                assert peer.connections == 2
            assert len(peer.writes) == 1
            assert peer.writes[0]["address"] == 25
            assert peer.writes[0]["argument"] == 1
            assert peer.peak_connections == 1
        finally:
            await port.close()
        await asyncio.wait_for(peer.disconnected.wait(), 1)
        assert peer.closed_connections == peer.connections
        assert peer.faults == []
