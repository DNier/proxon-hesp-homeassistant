"""Exercise the strict owner against real local RTU sockets and failure gates."""

import asyncio
import socket
import threading
from dataclasses import FrozenInstanceError
from functools import wraps

import pytest
from modbus_connection import ModbusError, ModbusTimeoutError

from custom_components.proxon_hesp import t300_strict_port as strict
from tools.check_t300_strict_port import _audit, peer_scope, run_checks


def config(peer, **changes):
    return strict.StrictPortConfig(
        **{
            "host": "127.0.0.1",
            "port": peer.port,
            "unit_id": 20,
            "timeout_seconds": 0.25,
            "message_spacing_seconds": 0,
            **changes,
        }
    )


@pytest.mark.parametrize("reference", [False, True])
async def test_runtime_files_checked_off_loop_once_per_open(
    socket_enabled, monkeypatch, reference
):
    loop_thread = threading.get_ident()
    checked = []
    proof = strict._runtime_proof

    def observe():
        checked.append(threading.get_ident())
        return proof()

    monkeypatch.setattr(strict, "_runtime_proof", observe)
    async with peer_scope() as peer:
        port = strict.T300StrictPort(config(peer), reference_read_only=reference)
        try:
            assert not checked
            assert not port.single_frame_writes_verified
            assert "versions" not in port.runtime_proof
            await port.start()
            assert len(checked) == 1 and loop_thread not in checked
            assert port.runtime_proof["versions"] == strict.REQUIRED_VERSIONS
            assert port.single_frame_writes_verified is (not reference)
            assert not peer.requests
            if not reference:
                await port.reconnect()
                assert len(checked) == 2 and loop_thread not in checked
        finally:
            await port.close()


@pytest.mark.parametrize("reference", [False, True])
async def test_failed_runtime_check_blocks_client_creation(monkeypatch, reference):
    def reject():
        raise strict.StrictPortError("unsupported_runtime_version")

    def forbidden(*args, **kwargs):
        pytest.fail("unverified client created")

    monkeypatch.setattr(strict, "_runtime_proof", reject)
    monkeypatch.setattr(strict, "create_async_rtu_client", forbidden)
    port = strict.T300StrictPort(
        strict.StrictPortConfig("synthetic.invalid", 4196, 20),
        reference_read_only=reference,
    )
    with pytest.raises(strict.StrictPortError, match="unsupported_runtime_version"):
        await port.start()
    assert not port.single_frame_writes_verified
    assert "versions" not in port.runtime_proof
    assert not port.connected
    await port.close()


async def test_real_sdk_ack_busy_late_ack_loss_cancel_and_frame_validation(
    socket_enabled,
):
    result = await run_checks(strict)
    assert len(result) == 9
    assert all(row["write_frames"] == 1 for row in result.values())
    assert all(row["peak_connections"] == 1 for row in result.values())
    assert result["normal"]["connections"] == 1
    assert result["busy_late"]["error_code"] == "device_busy"
    assert result["busy_late"]["modbus_exception_code"] == 6
    assert result["lost_ack"]["error_code"] == "timeout"
    assert result["cancel"]["cancelled"] is True
    for name in ("bad_fc", "bad_crc", "bad_address", "bad_value"):
        assert result[name]["error_code"] == "invalid_response"
    assert result["bad_unit"]["error_code"] == "timeout"
    for row in result.values():
        proof = row["runtime_proof"]
        assert proof["versions"] == strict.REQUIRED_VERSIONS
        assert proof["response_attempt_limit"] == 1
        assert proof["retry_on_device_busy"] is False
        assert proof["retry_on_device_failure"] is False
        assert proof["auto_reconnect"] is False
        assert all(len(value) == 64 for value in proof["source_sha256"].values())


async def test_one_owner_connection_lifecycle_closed_refusal_and_immutable_config(
    socket_enabled,
):
    async with peer_scope() as peer:
        states = []
        port = strict.T300StrictPort(config(peer), on_state_change=states.append)
        other = strict.T300StrictPort(config(peer, unit_id=21))
        try:
            with pytest.raises(strict.StrictPortError, match="port_not_open"):
                await port.read_input_registers(4096, 1)
            assert peer.connections == 0
            await port.start()
            assert await asyncio.gather(
                port.read_holding_registers(4096, 1),
                port.read_input_registers(4097, 1),
            ) == [[100], [101]]
            assert [(r["function"], r["address"]) for r in peer.requests] == [
                (3, 4096),
                (4, 4097),
            ]
            assert peer.connections == peer.peak_connections == 1
            with pytest.raises(strict.StrictPortError, match="explicit_reconnect"):
                await port.start()
            with pytest.raises(strict.StrictPortError, match="already_owned"):
                await other.start()
            assert peer.connections == 1
            with pytest.raises(FrozenInstanceError):
                port.config.unit_id = 21
            with pytest.raises(AttributeError):
                port.config = config(peer, unit_id=21)
            proof = port.runtime_proof
            proof["versions"]["tmodbus"] = "other"
            assert port.runtime_proof["versions"]["tmodbus"] == "1.1.0"
            await port.close()
            await port.close()
            await asyncio.wait_for(peer.disconnected.wait(), 2)
            assert states == ["opening", "open", "closing", "closed"]
            assert peer.closed_connections == 1
            before = len(peer.requests)
            with pytest.raises(strict.StrictPortError):
                await port.write_register_once(4096, 230)
            assert len(peer.requests) == before
        finally:
            await other.close()
            await port.close()


async def test_queued_write_is_refused_when_close_begins_and_cancelled_close_settles(
    socket_enabled,
):
    async with peer_scope("hold") as peer:
        port = strict.T300StrictPort(config(peer))
        await port.start()
        reading = asyncio.create_task(port.read_holding_registers(4096, 1))
        await asyncio.wait_for(peer.seen.wait(), 2)
        queued = asyncio.create_task(port.write_register_once(4096, 230))
        await asyncio.sleep(0)
        closing = asyncio.create_task(port.close())
        await asyncio.sleep(0)
        closing.cancel()
        try:
            await asyncio.sleep(0)
            assert not closing.done()
            with pytest.raises(strict.StrictPortError):
                await port.write_register_once(4096, 230)
        finally:
            peer.release.set()
        assert await reading == [100]
        with pytest.raises(strict.StrictPortError):
            await queued
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(closing, 3)
        assert port.state == "closed"
        assert not peer.writes
        await port.close()


async def test_cancellation_during_real_start_closes_any_partial_connection(
    socket_enabled,
):
    async with peer_scope() as peer:

        def cancel_start(state):
            if state == "opening":
                asyncio.current_task().cancel()

        port = strict.T300StrictPort(config(peer), on_state_change=cancel_start)
        try:
            with pytest.raises(asyncio.CancelledError):
                await port.start()
            assert port.state == "failed"
            assert not port.connected
        finally:
            await port.close()
        assert port.state == "closed"
        assert not peer.requests
        assert peer.peak_connections <= 1


async def test_factory_failure_is_safe_and_releases_unopened_endpoint(
    socket_enabled,
    monkeypatch,
):
    async with peer_scope() as peer:
        states = []
        port = strict.T300StrictPort(config(peer), on_state_change=states.append)
        other = strict.T300StrictPort(config(peer))

        @wraps(strict.create_async_rtu_client)
        def failing_factory(*args, **kwargs):
            raise RuntimeError("private backend detail")

        try:
            with monkeypatch.context() as patch:
                patch.setattr(strict, "create_async_rtu_client", failing_factory)
                with pytest.raises(strict.StrictPortError) as caught:
                    await port.start()
            assert caught.value.error_code == "backend_error"
            assert str(caught.value) == "backend_error"
            assert states == ["opening", "failed"]
            assert not port.connected
            assert peer.connections == 0
            assert not peer.requests
            await other.start()
            assert await other.read_input_registers(4096, 1) == [100]
            assert peer.connections == 1
        finally:
            await other.close()
            await port.close()


@pytest.mark.parametrize(
    "versions",
    [
        {},
        {"tmodbus": "1.1.1", "modbus-connection": "4.12.8"},
        {"tmodbus": "1.1.0", "modbus-connection": "4.12.9"},
    ],
)
def test_wrong_versions_fail_in_the_pure_gate_before_client_creation(versions):
    with pytest.raises(strict.StrictPortError, match="unsupported_runtime_version"):
        strict._require_versions(versions)


@pytest.mark.parametrize(
    "changes",
    [
        {"host": "socket://127.0.0.1:1234"},
        {"host": "name/path"},
        {"host": "user@host"},
        {"host": ""},
        {"port": True},
        {"port": 0},
        {"unit_id": 0},
        {"unit_id": True},
        {"timeout_seconds": True},
        {"timeout_seconds": float("inf")},
        {"message_spacing_seconds": -1},
    ],
)
def test_invalid_config_never_reaches_a_client(changes):
    values = {"host": "127.0.0.1", "port": 1234, "unit_id": 20, **changes}
    with pytest.raises(ValueError):
        strict.StrictPortConfig(**values)


async def test_bad_arguments_are_refused_without_a_frame_and_socket_guard_is_active(
    socket_enabled,
):
    async with peer_scope() as peer:
        port = strict.T300StrictPort(config(peer))
        try:
            await port.start()
            with pytest.raises(ValueError):
                await port.read_holding_registers(4096, 2)
            with pytest.raises(ValueError):
                await port.write_register_once(4096, True)
            with socket.socket() as sock:
                with pytest.raises(AssertionError, match="non-proof connection"):
                    sock.connect(("127.0.0.1", 1))
            # Test the non-loopback policy as an audit event, without a network attempt.
            with pytest.raises(AssertionError, match="non-proof connection"):
                _audit("socket.connect", (None, ("192.0.2.1", 502)))
            assert not peer.requests
        finally:
            await port.close()


def test_public_errors_are_coordinator_compatible_and_do_not_include_raw_details():
    error = strict.StrictPortError("device_busy", 6)
    assert isinstance(error, ModbusError)
    assert str(error) == "device_busy"
    assert error.modbus_exception_code == 6
    timeout = strict.StrictPortTimeoutError()
    assert isinstance(timeout, ModbusError)
    assert isinstance(timeout, ModbusTimeoutError)
    assert isinstance(timeout, TimeoutError)
    assert timeout.error_code == "timeout"
