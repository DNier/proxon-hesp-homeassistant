"""Synthetic socket-audited proof of the prepared T300 strict owner port.

Uses installed, unmodified tmodbus 1.1.0 and modbus-connection 4.12.8. The port
module is loaded directly, without HA setup or a second production connection.
Only an ephemeral 127.0.0.1 responder is permitted. No production authorization,
hardware behavior or release readiness is inferred from this report.
"""

import argparse
import asyncio
import hashlib
import importlib.util
import json
import sys
import time
import types
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

_POLICY = ContextVar("strict_port_socket_policy", default=None)
_HOOK_INSTALLED = False


def crc(data):
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value.to_bytes(2, "little")


def _audit(event, args):
    policy = _POLICY.get()
    if policy is None:
        return
    if event == "socket.connect" and args[1] != ("127.0.0.1", policy["port"]):
        raise AssertionError("non-proof connection blocked")
    if event == "socket.bind" and args[1] != ("127.0.0.1", 0):
        raise AssertionError("non-proof bind blocked")
    if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
        raise AssertionError("non-loopback name resolution blocked")


def install_audit():
    global _HOOK_INSTALLED
    if not _HOOK_INSTALLED:
        sys.addaudithook(_audit)
        _HOOK_INSTALLED = True


class SyntheticPeer:
    """Record actual RTU requests; the client/backend is never replaced."""

    def __init__(self, mode="normal"):
        self.mode = mode
        self.port = None
        self.requests = []
        self.responses = []
        self.faults = []
        self.connections = self.closed_connections = self.active_connections = 0
        self.peak_connections = 0
        self.words = {4096: 100, 4097: 101}
        # Optional fixed blocks for full entry tests. Holding and input words
        # at the same numeric address belong to different register tables.
        self.read_blocks = set()
        self.input_words = {}
        self.seen = asyncio.Event()
        self.release = asyncio.Event()
        self.late_attempted = asyncio.Event()
        self.disconnected = asyncio.Event()
        self._writers = set()
        self._handlers = set()

    async def _reply(self, writer, body):
        frame = body + crc(body)
        self.responses.append(frame.hex())
        writer.write(frame)
        await writer.drain()

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self._handlers.add(task)
        self._writers.add(writer)
        self.connections += 1
        self.active_connections += 1
        self.disconnected.clear()
        self.peak_connections = max(self.peak_connections, self.active_connections)
        try:
            while True:
                frame = await reader.readexactly(8)
                assert len(self.requests) < 100, "bounded synthetic request count"
                assert crc(frame[:6]) == frame[6:], "request CRC"
                unit, function = frame[:2]
                address = int.from_bytes(frame[2:4], "big")
                argument = int.from_bytes(frame[4:6], "big")
                assert unit == 20 and function in (3, 4, 6), "FC/Unit allowlist"
                block = (
                    function in (3, 4)
                    and (function, address, argument) in self.read_blocks
                )
                assert address in self.words or block, "synthetic address allowlist"
                self.requests.append(
                    {
                        "function": function,
                        "address": address,
                        "argument": argument,
                        "hex": frame.hex(),
                        "monotonic_ns": time.monotonic_ns(),
                    }
                )
                self.seen.set()
                if self.mode == "hold":
                    await self.release.wait()
                if function in (3, 4):
                    if block:
                        assert 1 <= argument <= 6
                        table = self.words if function == 3 else self.input_words
                        await self._reply(
                            writer,
                            bytes((20, function, 2 * argument))
                            + b"".join(
                                table[address + i].to_bytes(2, "big")
                                for i in range(argument)
                            ),
                        )
                        continue
                    assert argument == 1, "single-register read"
                    await self._reply(
                        writer,
                        bytes((20, function, 2))
                        + self.words[address].to_bytes(2, "big"),
                    )
                    continue
                if self.mode == "busy_late":
                    await self._reply(writer, bytes((20, 0x86, 6)))
                    await asyncio.sleep(0.05)
                    self.words[address] = argument
                    self.late_attempted.set()
                    await self._reply(writer, frame[:-2])
                    continue
                self.words[address] = argument
                if self.mode in {"lost_ack", "cancel"}:
                    continue
                body = frame[:-2]
                if self.mode == "bad_unit":
                    body = bytes((21,)) + body[1:]
                elif self.mode == "bad_fc":
                    body = bytes((20, 3, 2)) + argument.to_bytes(2, "big")
                elif self.mode == "bad_address":
                    body = body[:2] + (address + 1).to_bytes(2, "big") + body[4:]
                elif self.mode == "bad_value":
                    body = body[:4] + (argument + 1).to_bytes(2, "big")
                if self.mode == "bad_crc":
                    reply = body + bytes((crc(body)[0] ^ 1, crc(body)[1]))
                    self.responses.append(reply.hex())
                    writer.write(reply)
                    await writer.drain()
                else:
                    await self._reply(writer, body)
        except asyncio.IncompleteReadError as error:
            if error.partial:
                self.faults.append("partial_request")
        except ConnectionError:
            pass
        except Exception as error:
            self.faults.append(type(error).__name__)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass
            self._writers.discard(writer)
            self._handlers.discard(task)
            self.active_connections -= 1
            self.closed_connections += 1
            if not self.active_connections:
                self.disconnected.set()

    @property
    def writes(self):
        return [row for row in self.requests if row["function"] == 6]


@asynccontextmanager
async def peer_scope(mode="normal"):
    install_audit()
    policy = {"port": None}
    token = _POLICY.set(policy)
    peer = SyntheticPeer(mode)
    server = None
    try:
        server = await asyncio.start_server(peer.handle, "127.0.0.1", 0)
        peer.port = policy["port"] = server.sockets[0].getsockname()[1]
        yield peer
    finally:
        peer.release.set()
        try:
            if server is not None:
                server.close()
                await server.wait_closed()
            for writer in tuple(peer._writers):
                writer.close()
            if peer._handlers:
                await asyncio.wait_for(asyncio.gather(*peer._handlers), 3)
        finally:
            _POLICY.reset(token)


async def run_checks(module):
    results = {}
    for mode in (
        "normal",
        "busy_late",
        "lost_ack",
        "cancel",
        "bad_fc",
        "bad_unit",
        "bad_crc",
        "bad_address",
        "bad_value",
    ):
        async with peer_scope(mode) as peer:
            states = []
            port = module.T300StrictPort(
                module.StrictPortConfig(
                    "127.0.0.1",
                    peer.port,
                    20,
                    timeout_seconds=0.25,
                    message_spacing_seconds=0,
                ),
                on_state_change=states.append,
            )
            error, exception_code, cancelled = None, None, False
            try:
                await port.start()
                assert port.single_frame_writes_verified and port.connected
                assert await port.read_input_registers(4096, 1) == [100]
                writing = asyncio.create_task(port.write_register_once(4096, 230))
                if mode == "cancel":
                    # The prior read set this event too, so count actual writes.
                    while not peer.writes:
                        peer.seen.clear()
                        await asyncio.wait_for(peer.seen.wait(), 2)
                    writing.cancel()
                try:
                    await asyncio.wait_for(writing, 3)
                except asyncio.CancelledError:
                    assert mode == "cancel"
                    cancelled, error = True, "cancelled"
                except (
                    module.StrictPortError,
                    module.StrictPortTimeoutError,
                ) as failure:
                    error = failure.error_code
                    exception_code = failure.modbus_exception_code
                if mode == "normal":
                    assert error is None
                    assert await port.read_holding_registers(4096, 1) == [230]
                    assert peer.connections == 1
                else:
                    assert error is not None and port.state == "failed"
                    if mode == "busy_late":
                        await asyncio.wait_for(peer.late_attempted.wait(), 2)
                        assert error == "device_busy" and exception_code == 6
                    if mode == "lost_ack":
                        assert error == "timeout"
                    before = len(peer.requests)
                    try:
                        await port.write_register_once(4096, 230)
                    except module.StrictPortError:
                        pass
                    else:
                        raise AssertionError("failed port accepted another write")
                    assert len(peer.requests) == before
                    assert peer.connections == 1, "no automatic reconnect"
                    await asyncio.wait_for(peer.disconnected.wait(), 2)
                    await port.reconnect()
                    assert await port.read_holding_registers(4096, 1) == [230]
                    assert port.generation == 2
                assert len(peer.writes) == 1, (
                    "exactly one FC06 across explicit reconnect"
                )
                proof = port.runtime_proof
            finally:
                await port.close()
            await asyncio.wait_for(peer.disconnected.wait(), 2)
            assert port.state == "closed" and peer.peak_connections == 1
            assert not peer.faults
            results[mode] = {
                "error_code": error,
                "modbus_exception_code": exception_code,
                "cancelled": cancelled,
                "write_frames": len(peer.writes),
                "requests": peer.requests,
                "responses": peer.responses,
                "connections": peer.connections,
                "peak_connections": peer.peak_connections,
                "states": states,
                "runtime_proof": proof,
            }
    return results


def load_port():
    path = (
        Path(__file__).resolve().parents[1]
        / "custom_components/proxon_hesp/t300_strict_port.py"
    )
    # Give the standalone port its own package for pure sibling diagnostics;
    # importing the integration package would initialize HA dependencies.
    package_name = "proxon_strict_port_offline"
    package = types.ModuleType(package_name)
    package.__path__ = [str(path.parent)]
    sys.modules[package_name] = package
    spec = importlib.util.spec_from_file_location(package_name + ".port", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module, hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    install_audit()
    _POLICY.set({"port": None})
    result = {
        "status": "failed",
        "context": "offline_preparation_not_deployed",
        "started_utc": datetime.now(UTC).isoformat(),
    }
    begin = time.monotonic()
    try:
        if not __debug__:
            raise AssertionError("assertions must be enabled")
        module, source_hash = load_port()
        result["port_source_sha256"] = source_hash
        result["scenarios"] = asyncio.run(asyncio.wait_for(run_checks(module), 30))
        result["status"] = "passed"
    except Exception as error:
        result["error_type"] = type(error).__name__
        if isinstance(error, AssertionError):
            result["failed_check"] = str(error)
    result.update(
        wall_seconds=time.monotonic() - begin,
        runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    )
    if args.output is not None:
        with args.output.open("x") as output:
            json.dump(result, output, indent=2, sort_keys=True)
            output.write("\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
