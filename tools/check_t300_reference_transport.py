"""Exercise the read-only reference port against a bounded localhost RTU peer.

This is a synthetic transport proof, not a physical T300 test or authorization
for an installation. No socket outside the ephemeral loopback peer is allowed.
"""

import argparse
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from tools.check_t300_strict_port import (
    _POLICY,
    crc,
    install_audit,
    load_port,
)


class ReferencePeer:
    """Record real SDK requests and emit multi-register/fault responses."""

    def __init__(self, mode="normal"):
        self.mode = mode
        self.port = None
        self.requests = []
        self.responses = []
        self.faults = []
        self.connections = self.closed_connections = self.active_connections = 0
        self.peak_connections = 0
        self.seen = asyncio.Event()
        self.release = asyncio.Event()
        self.disconnected = asyncio.Event()
        self._writers = set()
        self._handlers = set()

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self._handlers.add(task)
        self._writers.add(writer)
        self.connections += 1
        self.active_connections += 1
        self.peak_connections = max(self.peak_connections, self.active_connections)
        self.disconnected.clear()
        try:
            while True:
                request = await reader.readexactly(8)
                assert len(self.requests) < 40, "bounded synthetic request count"
                assert crc(request[:6]) == request[6:], "request CRC"
                unit, function = request[:2]
                address = int.from_bytes(request[2:4], "big")
                count = int.from_bytes(request[4:6], "big")
                assert unit == 20 and function in (3, 4), "read-only unit/FC"
                assert 1 <= count <= 6, "bounded word count"
                self.requests.append(
                    {
                        "function": function,
                        "address": address,
                        "count": count,
                        "hex": request.hex(),
                    }
                )
                firmware = (function, address, count) == (4, 81, 1)
                words = (
                    [38]
                    if firmware
                    else [function * 1000 + address + i for i in range(count)]
                )
                mode = "normal" if firmware else self.mode
                self.seen.set()
                if mode == "hold":
                    await self.release.wait()
                if mode == "silent":
                    continue
                if mode == "short":
                    words = words[:-1]
                if mode == "long":
                    words = [*words, 9000]
                body = bytes((20, function, 2 * len(words))) + b"".join(
                    word.to_bytes(2, "big") for word in words
                )
                if mode == "bad_unit":
                    body = bytes((21,)) + body[1:]
                elif mode == "bad_fc":
                    body = bytes((20, 7 - function)) + body[2:]
                elif mode == "busy":
                    body = bytes((20, function | 0x80, 6))
                frame = body + crc(body)
                if mode == "bad_crc":
                    frame = frame[:-1] + bytes((frame[-1] ^ 1,))
                self.responses.append(frame.hex())
                if mode == "fragmented":
                    for part in (frame[:1], frame[1:3], frame[3:-1], frame[-1:]):
                        writer.write(part)
                        await writer.drain()
                        await asyncio.sleep(0.002)
                else:
                    writer.write(frame)
                    await writer.drain()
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


@asynccontextmanager
async def peer_scope(mode="normal"):
    install_audit()
    policy = {"port": None}
    token = _POLICY.set(policy)
    peer = ReferencePeer(mode)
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
    """Prove requests, response validation, no retry and one owner per case."""
    results = {}
    ranges = module.REFERENCE_RANGES
    for mode in (
        "normal",
        "fragmented",
        "short",
        "long",
        "bad_unit",
        "bad_fc",
        "bad_crc",
        "busy",
        "silent",
    ):
        async with peer_scope(mode) as peer:
            port = module.T300StrictPort(
                module.StrictPortConfig(
                    "127.0.0.1",
                    peer.port,
                    20,
                    timeout_seconds=0.25,
                    message_spacing_seconds=0,
                ),
                reference_read_only=True,
            )
            error = None
            try:
                await port.start()
                assert not port.single_frame_writes_verified
                assert await port.read_input_registers(81, 1) == [38]
                if mode in {"normal", "fragmented"}:
                    for _ in range(2):
                        for function, address, count in ranges:
                            read = (
                                port.read_input_registers
                                if function == 4
                                else port.read_holding_registers
                            )
                            assert await read(address, count) == [
                                function * 1000 + address + i for i in range(count)
                            ]
                    assert [
                        (r["function"], r["address"], r["count"]) for r in peer.requests
                    ] == [(4, 81, 1), *ranges, *ranges]
                else:
                    try:
                        await port.read_holding_registers(0, 4)
                    except (
                        module.StrictPortError,
                        module.StrictPortTimeoutError,
                    ) as failure:
                        error = failure.error_code
                    else:
                        raise AssertionError("invalid reference response was accepted")
                    assert port.state == "failed" and error is not None
                    before = len(peer.requests)
                    for operation in (
                        lambda port=port: port.read_holding_registers(0, 4),
                        port.reconnect,
                        port.reconnect_for_read,
                        lambda port=port: port.write_register_once(0, 450),
                    ):
                        try:
                            await operation()
                        except module.StrictPortError:
                            pass
                        else:
                            raise AssertionError(
                                "failed/reference owner accepted another operation"
                            )
                    assert len(peer.requests) == before == 2
                    await asyncio.wait_for(peer.disconnected.wait(), 2)
                assert peer.connections == 1 and peer.peak_connections == 1
                assert not peer.faults
                proof = port.runtime_proof
                assert proof["response_attempt_limit"] == 1
                assert proof["auto_reconnect"] is False
                results[mode] = {
                    "error_code": error,
                    "requests": peer.requests,
                    "responses": peer.responses,
                    "connections": peer.connections,
                    "peak_connections": peer.peak_connections,
                    "runtime_proof": proof,
                }
            finally:
                await port.close()
            await asyncio.wait_for(peer.disconnected.wait(), 2)
            assert peer.closed_connections == 1 and port.state == "closed"
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    module, source_hash = load_port()
    result = {
        "created_utc": datetime.now(UTC).isoformat(),
        "scope": "synthetic localhost only; no T300 device or HA access",
        "port_source_sha256": source_hash,
        "scenarios": asyncio.run(asyncio.wait_for(run_checks(module), 30)),
        "read_response_limit": (
            "RTU FC03/04 responses do not echo the register address; "
            "generated request addresses are verified instead"
        ),
    }
    if args.output is not None:
        with args.output.open("x") as output:
            json.dump(result, output, indent=2)
            output.write("\n")
    print(
        json.dumps(
            {
                "status": "passed",
                "scenarios": len(result["scenarios"]),
                "output": str(args.output) if args.output else None,
            }
        )
    )


if __name__ == "__main__":
    main()
