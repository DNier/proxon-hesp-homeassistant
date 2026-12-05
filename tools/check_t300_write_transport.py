"""Audit native Modbus FC06 behavior against a synthetic loopback peer only.

Run in an isolated environment pinned to VERSIONS below. This is a transport
observation tool, not a production write API or a test of a production latch.
An observed automatic replay is reported as unsafe_for_strict_write_once while
a successfully completed audit still exits zero. No real device is contacted.
"""

import argparse
import asyncio
import hashlib
import importlib.metadata
import inspect
import json
import platform
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

VERSIONS = {
    "homeassistant": "2026.12.0",
    "modbus-connection": "4.12.8",
    "tmodbus": "1.1.0",
    "pymodbus": "3.13.1",
}
SCENARIOS = (
    "normal_success",
    "explicit_exception",
    "busy_then_success",
    "lost_ack_already_applied",
    "cancel_after_send",
)


def crc(data):
    """Independent standard RTU CRC, used only for synthetic loopback bytes."""
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value.to_bytes(2, "little")


def stamp():
    return {
        "at_utc": datetime.now(UTC).isoformat(),
        "monotonic_ns": time.monotonic_ns(),
    }


class LoopbackFence:
    """Permit only our ephemeral listener and connections to that exact port."""

    port = None

    def audit(self, event, arguments):
        if event == "socket.connect" and arguments[1] != ("127.0.0.1", self.port):
            raise AssertionError("non-audit connection blocked")
        if event == "socket.bind" and arguments[1] != ("127.0.0.1", 0):
            raise AssertionError("non-audit bind blocked")
        if event == "socket.getaddrinfo" and arguments[0] != "127.0.0.1":
            raise AssertionError("non-loopback name resolution blocked")


def source_facts():
    """Identify the installed implementation; source settings alone are no trace."""
    import homeassistant.components.modbus.connection as shared
    import modbus_connection._client as base
    import modbus_connection.tmodbus as backend
    from tmodbus import AsyncModbusClient

    strategy = backend._RESPONSE_RETRIES
    sources = {}
    for name, owner in (
        ("homeassistant.components.modbus.connection", shared),
        ("modbus_connection._client", base),
        ("modbus_connection.tmodbus", backend),
        ("tmodbus.AsyncModbusClient", AsyncModbusClient),
    ):
        sources[name] = hashlib.sha256(
            Path(inspect.getfile(owner)).read_bytes()
        ).hexdigest()
    return {
        "sha256": sources,
        "response_retry_strategy": {
            "retry_type": type(strategy.retry).__name__,
            "stop_type": type(strategy.stop).__name__,
            "stop_max_delay_seconds": getattr(strategy.stop, "max_delay", None),
            "wait_type": type(strategy.wait).__name__,
            "wait_min_seconds": getattr(strategy.wait, "min", None),
            "wait_max_seconds": getattr(strategy.wait, "max", None),
        },
    }


async def exercise(result, fence):
    """Use exactly one native HA unit context for every synthetic scenario."""
    from homeassistant import loader
    from homeassistant.components.modbus import async_get_temporary_unit
    from homeassistant.core import HomeAssistant
    from modbus_connection import ModbusSerialParams

    result["installed_source"] = source_facts()
    requests, responses, faults, connections, handlers = [], [], [], [], set()
    registers = {4096 + index: 0 for index in range(len(SCENARIOS))}
    cases = {}
    current_name = None
    active_connections = peak_connections = 0

    async def responder(reader, writer):
        nonlocal active_connections, peak_connections
        handler = asyncio.current_task()
        handlers.add(handler)
        connection = {"id": len(connections) + 1, "closed": asyncio.Event()}
        connections.append(connection)
        active_connections += 1
        peak_connections = max(peak_connections, active_connections)
        try:
            while True:
                frame = await reader.readexactly(8)
                assert len(requests) < 100, "bounded request count"
                assert crc(frame[:6]) == frame[6:], "client RTU CRC"
                unit, function = frame[:2]
                address = int.from_bytes(frame[2:4], "big")
                argument = int.from_bytes(frame[4:6], "big")
                assert unit == 20 and function in (3, 6), "synthetic FC allowlist"
                assert address in registers, "synthetic register allowlist"
                case = cases[current_name]
                assert address == case["address"], "request belongs to current scenario"
                requests.append(
                    {
                        **stamp(),
                        "connection": connection["id"],
                        "scenario": current_name,
                        "function": function,
                        "address": address,
                        "argument": argument,
                        "hex": frame.hex(),
                    }
                )
                if function == 3:
                    assert argument == 1, "single-register readback"
                    body = bytes((20, 3, 2)) + registers[address].to_bytes(2, "big")
                    reply = body + crc(body)
                else:
                    assert argument == case["target"], "synthetic target"
                    case["write_frames"] += 1
                    if current_name == "explicit_exception":
                        body = bytes((20, 0x86, 2))
                        reply = body + crc(body)
                    elif (
                        current_name == "busy_then_success"
                        and case["write_frames"] == 1
                    ):
                        body = bytes((20, 0x86, 6))
                        reply = body + crc(body)
                    else:
                        registers[address] = argument
                        case["write_received"].set()
                        if current_name in (
                            "lost_ack_already_applied",
                            "cancel_after_send",
                        ):
                            case["dropped_ack_frames"] += 1
                            continue
                        reply = frame
                responses.append(
                    {
                        **stamp(),
                        "connection": connection["id"],
                        "scenario": current_name,
                        "function": reply[1],
                        "hex": reply.hex(),
                    }
                )
                writer.write(reply)
                await writer.drain()
        except asyncio.IncompleteReadError as error:
            if error.partial:
                faults.append("partial_client_frame")
        except Exception as error:
            faults.append(type(error).__name__)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass
            active_connections -= 1
            connection["closed"].set()
            handlers.discard(handler)

    with tempfile.TemporaryDirectory(prefix="proxon-t300-write-audit-") as config:
        hass = HomeAssistant(config)
        loader.async_setup(hass)
        server = await asyncio.start_server(responder, "127.0.0.1", 0)
        fence.port = server.sockets[0].getsockname()[1]
        params = ModbusSerialParams(
            device=f"socket://127.0.0.1:{fence.port}",
            baudrate=19200,
            bytesize=8,
            parity="E",
            stopbits=1,
            framer="rtu",
        )
        result["scenarios"] = {}
        try:
            async with server:
                async with async_get_temporary_unit(hass, params, 20) as unit:
                    # The only consumer asks before the lazy connection opens.
                    # This is the public minimum requirement, not a retry override.
                    unit.require_timeout(2.0)
                    for index, name in enumerate(SCENARIOS):
                        current_name = name
                        case = {
                            "address": 4096 + index,
                            "target": 230 + index,
                            "write_frames": 0,
                            "dropped_ack_frames": 0,
                            "write_received": asyncio.Event(),
                        }
                        cases[name] = case
                        begin = time.monotonic_ns()
                        outcome, error_type = "acknowledged", None
                        writing = asyncio.create_task(
                            unit.write_register(case["address"], case["target"])
                        )
                        if name == "cancel_after_send":
                            await asyncio.wait_for(case["write_received"].wait(), 5)
                            writing.cancel()
                        try:
                            await asyncio.wait_for(writing, 10)
                        except asyncio.CancelledError:
                            assert name == "cancel_after_send", (
                                "unexpected cancellation"
                            )
                            outcome, error_type = "unknown_after_send", "CancelledError"
                        except Exception as error:
                            outcome, error_type = "exception", type(error).__name__
                        elapsed = (time.monotonic_ns() - begin) / 1_000_000_000
                        readback = await asyncio.wait_for(
                            unit.read_holding_registers(case["address"], 1), 5
                        )
                        observed = {
                            "function": 6,
                            "address": case["address"],
                            "target": case["target"],
                            "write_frames": case["write_frames"],
                            "dropped_ack_frames": case["dropped_ack_frames"],
                            "write_outcome": outcome,
                            "exception_type": error_type,
                            "write_elapsed_seconds": elapsed,
                            "fake_register_applied": registers[case["address"]]
                            == case["target"],
                            "readback_words": readback,
                            "readback_matches_target": readback == [case["target"]],
                            "same_native_unit_context": True,
                        }
                        result["scenarios"][name] = observed
                        assert case["write_frames"] >= 1, "scenario write reached peer"
                        if name == "normal_success":
                            assert outcome == "acknowledged" and readback == [
                                case["target"]
                            ], "normal write/readback"
                        elif name == "explicit_exception":
                            assert (
                                error_type == "IllegalDataAddressError"
                                and readback == [0]
                            ), "explicit exception surfaced"
                        elif name == "busy_then_success":
                            assert (
                                outcome == "acknowledged"
                                or error_type == "ServerDeviceBusyError"
                            ), "busy response surfaced or retried"
                        elif name == "lost_ack_already_applied":
                            assert error_type == "ModbusTimeoutError" and readback == [
                                case["target"]
                            ], "lost ACK remains timeout despite applied value"
                        else:
                            assert outcome == "unknown_after_send" and readback == [
                                case["target"]
                            ], "cancelled write remains unknown despite applied value"
                for connection in connections:
                    await asyncio.wait_for(connection["closed"].wait(), 3)
        finally:
            server.close()
            await server.wait_closed()
            if handlers:
                await asyncio.wait_for(asyncio.gather(*handlers), 3)
            await hass.async_stop(force=True)
        assert not faults, "synthetic responder validation"
        result.update(
            requests=requests,
            responses=responses,
            responder_faults=faults,
            connection_count=len(connections),
            maximum_simultaneous_connections=peak_connections,
            all_connections_closed=all(item["closed"].is_set() for item in connections),
            native_unit_context_count=1,
            public_timeout_requirement_seconds=2.0,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, help="Create a new private JSON report; never overwrite"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions must be enabled; run Python without -O")
    fence = LoopbackFence()
    sys.addaudithook(fence.audit)
    result = {
        "status": "audit_failed",
        "audit_completed": False,
        "started_utc": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "platform": platform.system(),
        "versions": {name: importlib.metadata.version(name) for name in VERSIONS},
        "source_kind": "synthetic_loopback_rtu_wire",
        "network_scope": "exact ephemeral 127.0.0.1 peer only; enforced by audit hook",
        "production_latch_tested": False,
        "limitations": [
            "No physical T300 or gateway behavior is established.",
            "A matching readback does not establish an acknowledged write.",
            "This audits the native transport, not production controls or their latch.",
        ],
    }
    begin = time.monotonic()
    try:
        assert result["versions"] == VERSIONS, "runtime version pins"
        asyncio.run(asyncio.wait_for(exercise(result, fence), 40))
        repeated = [
            name
            for name, case in result["scenarios"].items()
            if case["write_frames"] > 1
        ]
        result.update(
            audit_completed=True,
            repeated_write_scenarios=repeated,
            status="unsafe_for_strict_write_once"
            if repeated
            else "no_automatic_write_retry_observed",
        )
    except Exception as error:
        result["error_type"] = type(error).__name__
        if isinstance(error, AssertionError):
            result["failed_check"] = str(error)
    result.update(
        wall_seconds=time.monotonic() - begin,
        finished_utc=datetime.now(UTC).isoformat(),
        runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    )
    if args.output is not None:
        with args.output.open("x") as output:
            json.dump(result, output, indent=2, sort_keys=True)
            output.write("\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(not result["audit_completed"])


if __name__ == "__main__":
    raise SystemExit(main())
