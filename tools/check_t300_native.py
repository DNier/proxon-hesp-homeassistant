"""Smoke-test native HA Modbus against a synthetic loopback RTU responder.

Run with Home Assistant 2026.12.0, modbus-connection[tmodbus] 4.12.8,
tmodbus 1.1.0 and pymodbus 3.13.1. No pytest harness or library fakes are used.
All replies are synthetic; this does not validate physical T300 equipment.
"""

import argparse
import asyncio
import hashlib
import importlib.metadata
import importlib.resources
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
# Selected profile requires software 0038; all measurement/flag values below
# are invented examples, independent of recordings or installation diagnostics.
WORDS = {
    (4, 81): 38,
    (4, 13): 1440,
    (4, 14): 1460,
    (3, 0): 495,
    (4, 11): 1120,
    (4, 12): 1090,
    (4, 15): 1550,
    (4, 16): 1250,
    (4, 38): 42,
    (4, 24): 0,
    (4, 25): 1,
    (4, 26): 1,
    (4, 27): 0,
    (4, 28): 1,
    (3, 2): 0,
    (3, 1): 1,
    (3, 39): 0,
}
EXPECTED = {
    "software": "0038",
    "tank_bottom": 44.0,
    "tank_middle": 46.0,
    "target_temperature": 49.5,
    "temp_before_evaporator": 12.0,
    "temp_evaporator": 9.0,
    "temp_compressor": 55.0,
    "temp_suction": 25.0,
    "fan_percent": 42,
    "compressor_relay": False,
    "auxiliary_pump_relay": True,
    "heat_rod_relay": True,
    "fan_relay": False,
    "defrost_relay": True,
    "operation_enabled": False,
    "boost_configured": True,
    "modbus_write_enabled": False,
}


def crc(data):
    """Calculate the standard Modbus RTU CRC independently of the client."""
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value.to_bytes(2, "little")


def source_hashes(root):
    """Identify the integration sources actually exercised by this run."""
    base = root / "custom_components/proxon_hesp"
    return {
        name: hashlib.sha256((base / name).read_bytes()).hexdigest()
        for name in (
            "__init__.py",
            "const.py",
            "t300.py",
            "t300_connection.py",
            "t300_acquisition.py",
            "t300_evidence.py",
            "t300_clock.py",
        )
    }


async def exercise(root, result):
    """Run successful, unknown-value and interrupted polls through native HA."""
    allowed_port = None

    def network_guard(event, arguments):
        if event == "socket.connect":
            if arguments[1] != ("127.0.0.1", allowed_port):
                raise AssertionError("non-loopback connection blocked")
        if event == "socket.bind" and arguments[1] != ("127.0.0.1", 0):
            raise AssertionError("unexpected socket bind blocked")
        if event == "socket.getaddrinfo" and arguments[0] != "127.0.0.1":
            raise AssertionError("non-loopback name resolution blocked")

    sys.addaudithook(network_guard)

    from homeassistant import loader
    from homeassistant.components.modbus import async_get_temporary_unit
    from homeassistant.core import HomeAssistant

    sys.path.insert(0, str(root))
    from custom_components.proxon_hesp.t300 import READ_PLAN, T300Coordinator
    from custom_components.proxon_hesp.t300_connection import (
        configure_unit,
        connection_params,
    )

    requests, faults, connections, handlers = [], [], [], set()
    mode = "normal"

    async def responder(reader, writer):
        current = asyncio.current_task()
        handlers.add(current)
        connection = {"id": len(connections) + 1, "closed": asyncio.Event()}
        connections.append(connection)
        try:
            while True:
                frame = await reader.readexactly(8)
                assert len(requests) < 100, "request count bound"
                assert crc(frame[:6]) == frame[6:], "request CRC"
                unit, function = frame[:2]
                address = int.from_bytes(frame[2:4], "big")
                count = int.from_bytes(frame[4:6], "big")
                assert unit == 20 and function in (3, 4) and count == 1, (
                    "read-only allowlist"
                )
                assert (function, address) in WORDS, "register allowlist"
                requests.append(
                    {
                        "connection": connection["id"],
                        "function": function,
                        "address": address,
                        "count": count,
                        "request_hex": frame.hex(),
                        "mode": mode,
                    }
                )
                if mode == "disconnect" and (function, address) == (4, 12):
                    return
                word = WORDS[function, address]
                if mode == "unknown":
                    word = {(4, 13): 65535, (3, 39): 2}.get((function, address), word)
                reply = bytes((20, function, 2)) + word.to_bytes(2, "big")
                writer.write(reply + crc(reply))
                await writer.drain()
        except asyncio.IncompleteReadError as error:
            if error.partial:
                faults.append("partial_request")
        except Exception as error:
            faults.append(type(error).__name__)
        finally:
            writer.close()
            await writer.wait_closed()
            connection["closed"].set()
            handlers.discard(current)

    with tempfile.TemporaryDirectory(prefix="proxon-t300-native-") as config:
        hass = HomeAssistant(config)
        loader.async_setup(hass)
        server = await asyncio.start_server(responder, "127.0.0.1", 0)
        allowed_port = server.sockets[0].getsockname()[1]
        params = connection_params("127.0.0.1", allowed_port)
        assert (
            params.baudrate,
            params.bytesize,
            params.parity,
            params.stopbits,
        ) == (19200, 8, "E", 1), "serial parameter declaration"
        coordinator = None
        try:
            async with server:
                async with async_get_temporary_unit(hass, params, 20) as unit:
                    configure_unit(unit)
                    coordinator = T300Coordinator(hass, None, unit)
                    await coordinator.acquisition.start(60, [])
                    await coordinator.async_refresh()
                    assert coordinator.last_update_success, "baseline refresh"
                    assert coordinator.data == EXPECTED, "baseline values"
                    result["baseline"] = dict(coordinator.data)
                    expected_plan = [
                        (function, address) for function, address, _, _ in READ_PLAN
                    ]
                    assert [
                        (item["function"], item["address"]) for item in requests
                    ] == expected_plan, "baseline request order"
                    assert len(connections) == 1, "one shared connection across reads"
                    await coordinator.acquisition.stop()
                    receipts = coordinator.acquisition.recorder.export()["records"]
                    assert len(receipts) == len(expected_plan), "one receipt per read"
                    assert [
                        (row["function"], row["address"]) for row in receipts
                    ] == expected_plan, "native receipt order"
                    assert all(
                        row["words"] == [WORDS[row["function"], row["address"]]]
                        for row in receipts
                    ), "native backend words preserved"
                    journal = (
                        Path(config)
                        / "proxon_hesp"
                        / (coordinator.acquisition.summary()["journal_file"])
                    )
                    journal_rows = [
                        json.loads(row) for row in journal.read_text().splitlines()
                    ]
                    assert journal_rows[-1]["kind"] == "session_stop", "durable footer"
                    result["acquisition"] = {
                        "receipt_count": len(receipts),
                        "journal_footer_saved": True,
                        "wire_frames_available": False,
                    }
                    mode = "unknown"
                    await coordinator.async_refresh()
                    expected_unknown = {
                        **EXPECTED,
                        "tank_bottom": None,
                        "modbus_write_enabled": None,
                    }
                    assert coordinator.last_update_success, "unknown-value refresh"
                    assert coordinator.data == expected_unknown, "unknown values"
                    assert len(requests) == 34 and len(connections) == 1, (
                        "two polls on one connection"
                    )
                    result["unknown_values"] = dict(coordinator.data)
                    saved_data = dict(coordinator.data)
                await asyncio.wait_for(connections[0]["closed"].wait(), 3)
                result["temporary_context_closed_peer"] = True
                mode = "disconnect"
                async with async_get_temporary_unit(hass, params, 20) as unit:
                    configure_unit(unit)
                    coordinator.unit = unit
                    await coordinator.async_refresh()
                    assert not coordinator.last_update_success, (
                        "transport failure marks unavailable"
                    )
                    assert coordinator.data == saved_data, (
                        "failed partial poll is not committed"
                    )
                    result["transport_failure"] = {
                        "last_update_success": False,
                        "previous_data_preserved": True,
                    }
                assert not faults, "fake server validation"
        finally:
            server.close()
            await server.wait_closed()
            if coordinator is not None:
                await coordinator.async_shutdown()
            if handlers:
                await asyncio.wait_for(asyncio.gather(*handlers), 3)
            await hass.async_stop(force=True)
        assert all(item["closed"].is_set() for item in connections), (
            "all connections closed"
        )
        result.update(
            requests=requests,
            connection_count=len(connections),
            all_connections_closed=True,
            fake_server_faults=faults,
            request_count=len(requests),
            network_scope="127.0.0.1 ephemeral port only; enforced by audit hook",
            serial_parameters={
                "baudrate": 19200,
                "bytesize": 8,
                "parity": "E",
                "stopbits": 1,
            },
        )


def main():
    """Print a bounded summary; optionally preserve the complete synthetic run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions must be enabled; run Python without -O")
    result = {
        "status": "failed",
        "started_utc": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "platform": platform.system(),
        "versions": {name: importlib.metadata.version(name) for name in VERSIONS},
        "limitations": [
            "Synthetic responder; no physical T300 validation.",
            "Gateway UART settings are not changed or physically verified.",
            "No pytest HA fixture harness or entity/flow test is implied.",
        ],
    }
    before = source_hashes(args.project_root)
    start = time.perf_counter()
    try:
        assert result["versions"] == VERSIONS, "runtime version pins"
        # Verify the pins against the native component that actually owns
        # these dependencies, independently of the pytest HA environment.
        assets = importlib.resources.files("homeassistant.components.modbus")
        modbus = json.loads(assets.joinpath("manifest.json").read_text())
        assert set(modbus["requirements"]) == {
            f"modbus-connection[tmodbus]=={VERSIONS['modbus-connection']}",
            f"tmodbus=={VERSIONS['tmodbus']}",
            f"pymodbus=={VERSIONS['pymodbus']}",
        }, "native HA Modbus dependencies have changed"
        asyncio.run(asyncio.wait_for(exercise(args.project_root, result), 25))
        assert source_hashes(args.project_root) == before, "source changed during run"
        result["status"] = "passed"
    except Exception as error:
        result["error_type"] = type(error).__name__
        if isinstance(error, AssertionError):
            result["failed_check"] = str(error)
    result.update(
        source_sha256=before,
        source_sha256_after=source_hashes(args.project_root),
        runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        wall_seconds=time.perf_counter() - start,
        finished_utc=datetime.now(UTC).isoformat(),
    )
    if args.output is not None:
        with args.output.open("x") as output:
            json.dump(result, output, indent=2, sort_keys=True)
            output.write("\n")
    keys = (
        "status",
        "versions",
        "request_count",
        "connection_count",
        "all_connections_closed",
        "wall_seconds",
        "error_type",
        "failed_check",
    )
    print(json.dumps({key: result[key] for key in keys if key in result}))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
