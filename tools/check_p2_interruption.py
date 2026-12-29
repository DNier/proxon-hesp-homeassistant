"""Interrupt a disposable HA process at the first P2 boost change, on loopback.

Supply a local HA diagnostic export only to recover the reference sequence of
headers and request sizes. Rebuild all observations with synthetic values.
No device address, HA directory or output path is accepted.
"""

import argparse
import asyncio
import json
import shutil
import struct
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve()
LOCAL = "127.0.0.1"
DOMAIN = "proxon_hesp"


def sequence(path):
    """Select an uninterrupted reference rotation, without recorded values."""
    from custom_components.proxon_hesp.hesp.bde_window import (
        CYCLE_START,
        BdeWindow,
        P2Sequence,
    )

    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024**2:
        raise ValueError("Expected a regular local HA export")
    chunks = json.loads(path.read_bytes())["data"]["event_capture"]["passive_capture"][
        "chunks"
    ]
    rotation = []
    for chunk in chunks:
        frames = P2Sequence.complete_frames(bytes.fromhex(chunk["hex"]))
        if not frames:
            rotation.clear()
        for packet in frames:
            if packet.startswith(CYCLE_START):
                rotation.clear()
            elif not rotation:
                continue
            rotation.append(packet)
            if len(rotation) == 98:
                try:
                    BdeWindow().feed(b"".join(rotation), 0.0)
                except ValueError:
                    rotation.clear()
                else:
                    return [p[:-2] if p[0] == 0x10 else p[:8] for p in rotation]
    raise ValueError("No complete P2 rotation")


def synthetic(headers, active):
    from check_p2_native import frame

    speed = 10000 if active else 5200
    values = {
        ("224000", 0x006C): bytes.fromhex("25000000"),
        ("224000", 0x051C): bytes(4),
        ("118000", 0x0227): struct.pack("<f", 21.0),
        ("118000", 0x020A): bytes([3, 0]),
        ("224000", 0x0208): bytes.fromhex("22100080" if active else "1a100080"),
        ("118000", 0x01F8): bytes([64 if active else 0, 0, 0, 0]),
        ("118000", 0x00E1): bytes([4 if active else 3, 0]),
        ("224000", 0x00D7): struct.pack("<ff", speed, speed),
    }
    packets = []
    for header in headers:
        route = header[:3].hex()
        dp = int.from_bytes(header[3:7], "little")
        payload = (
            header[8:]
            if header[0] == 0x10
            else values.pop((route, dp), bytes(header[7] // 2))
        )
        assert len(payload) * 2 == header[7]
        packets.append(frame(route, dp, payload))
    assert not values
    return packets


async def revoke_boost(hass, entry, c):
    """Withdraw only the switch right through the normal HA options flow."""
    options = hass.config_entries.options
    binding = entry.options[c.CONF_P2_BINDING]
    flow = (await options.async_init(entry.entry_id))["flow_id"]
    form = await options.async_configure(
        flow, {c.CONF_P2_REFERENCE_DISPLAY: True, "configure_bde_controls": True}
    )
    assert form["step_id"] == "bde_controls"
    result = await options.async_configure(
        flow, {c.BDE_CONTROL_OPTIONS["boost"]: False}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options[c.CONF_P2_BINDING] == binding
    assert entry.options[c.CONF_P2_REFERENCE_DISPLAY] is True
    assert not entry.options.get(c.BDE_CONTROL_OPTIONS["boost"])


def phase():
    """Child process. Load the same stored HA entry, including its registry."""
    from check_control_upgrade import _entry, exercise
    from homeassistant.core import callback
    from homeassistant.helpers import issue_registry
    from homeassistant.helpers.event import async_track_state_change_event

    root = Path.cwd()
    stage, address, flag, permission = sys.argv[1:]
    revoked = permission == "revoked"
    port = int(address)
    active = flag == "on"

    async def scenario(hass, registry, ce, c):
        entries = hass.config_entries
        if stage == "create":
            assert not entries.async_entries(DOMAIN)
            await entries.async_add(
                _entry(
                    ce,
                    "panel",
                    {"host": LOCAL, "port": port, "profile": c.PROFILE},
                    {
                        c.CONF_P2_REFERENCE_DISPLAY: True,
                        c.BDE_CONTROL_OPTIONS["boost"]: True,
                    },
                )
            )
        (entry,) = entries.async_entries(DOMAIN)
        if entry.state is ce.ConfigEntryState.NOT_LOADED:
            assert await entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ce.ConfigEntryState.LOADED
        rt = entry.runtime_data
        session = rt._bde_session
        assert session.permissions == (set() if revoked else {"boost"})
        issues = issue_registry.async_get(hass)
        indicator = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )
        switch = registry.async_get_entity_id(
            "switch", DOMAIN, "panel_bde_control_boost"
        )
        status = registry.async_get_entity_id(
            "sensor", DOMAIN, "panel_bde_command_status"
        )
        assert switch and status and indicator
        assert hass.states.is_state(indicator, flag)
        identity = root / "expected.json"
        current = json.dumps([entry.entry_id, switch, status, indicator])
        if stage == "create":
            await hass.async_add_executor_job(identity.write_text, current)
        else:
            assert current == await hass.async_add_executor_job(identity.read_text)
        print("ready", flush=True)
        if stage in ("create", "interrupt"):
            assert hass.states.is_state(switch, flag)
            assert hass.states.is_state(status, "idle")
            if stage == "interrupt":
                try:
                    await hass.services.async_call(
                        "switch",
                        "turn_off" if active else "turn_on",
                        {"entity_id": switch},
                        blocking=True,
                    )
                finally:
                    # The expected process kill never returns here. Report an
                    # early refusal before the parent sees a closed socket.
                    state = session.diagnostics()
                    print(
                        json.dumps(
                            {
                                key: state.get(key)
                                for key in ("status", "abort_step", "abort_reason")
                            }
                        ),
                        file=sys.stderr,
                        flush=True,
                    )
                raise AssertionError("The test process should have stopped before ACK")
            return
        # Replay both possible panel reports. Neither may replace the intent
        # saved before the worker was interrupted.
        requested = session.journal.record.requested
        direction = "on" if requested else "off"
        issue_key = (
            "bde_control_waiting" if requested else "bde_control_boost_stop_waiting"
        )
        if stage in ("revoke", "settle"):
            assert session.blocked and hass.states.is_state(status, "unconfirmed")
            assert hass.states.get(status).attributes["boost_request"] == direction
            assert (
                issues.async_get_issue(DOMAIN, session._issue_id).translation_key
                == issue_key
            )
            assert (
                revoked and hass.states.get(switch) is None
            ) or hass.states.is_state(switch, "unavailable")
            assert (
                hass.states.get(status).attributes["missing_confirmation"] == "unknown"
            )
            if stage == "revoke":
                record = session.journal.record
                await revoke_boost(hass, entry, c)
                assert entry.runtime_data is rt and not session.permissions
                assert session.blocked and session.journal.record == record
                assert hass.states.is_state(status, "unconfirmed")
                assert hass.states.is_state(switch, "unavailable")
                assert hass.states.get(status).attributes["boost_request"] == direction
                assert (
                    issues.async_get_issue(DOMAIN, session._issue_id).translation_key
                    == issue_key
                )
                assert not rt.application_bytes_sent
                return
            settled = asyncio.Event()

            @callback
            def changed(event):
                if hass.states.is_state(status, "reconciled"):
                    settled.set()

            remove = async_track_state_change_event(hass, [status], changed)
            try:
                await asyncio.wait_for(settled.wait(), 25)
            finally:
                remove()
        assert not session.blocked and not rt.application_bytes_sent
        assert issues.async_get_issue(DOMAIN, session._issue_id) is None
        assert hass.states.is_state(status, "reconciled")
        assert hass.states.get(status).attributes["boost_request"] == direction
        assert hass.states.get(status).attributes["resolution"] == "passive"
        assert hass.states.is_state(indicator, flag)
        if revoked:
            assert not session.permissions and not entry.options.get(
                c.BDE_CONTROL_OPTIONS["boost"]
            )
            assert hass.states.get(switch) is None or hass.states.is_state(
                switch, "unavailable"
            )
        else:
            assert hass.states.is_state(switch, flag)
        assert rt.boost_status() == {
            "status": "active_unknown" if active else "off",
            "remaining_minutes": None if active else 0,
        }
        record = session.journal.record
        assert record.status == "unconfirmed" and record.observed is active
        assert record.missing_confirmation == "unknown"

    asyncio.run(exercise(root, "restart", [port], False, scenario=scenario))


async def interrupt(proc, reader, writer, packets, active, *, before_set):
    """Stop only this child after the last pre-read or after SET, before ACK."""
    from check_p2_native import frame

    expected = [
        (frame("104000", 0x195, b"\x01\0"), frame("124000", 0x195, b"\x1e")),
        (frame("104000", 0x19A, b"\x01\0"), frame("124000", 0x19A, bytes([active]))),
        (frame("314000", 0x19A, bytes([not active])), None),
    ]
    loop = asyncio.get_running_loop()
    origin = loop.time() + 0.15
    step = 0
    while True:
        for i, packet in enumerate(packets):
            target = origin + (i // 2 * 100 + i % 2 * 80) / 1000
            await asyncio.sleep(max(0, target - loop.time()))
            writer.write(packet)
            await writer.drain()
            if i:
                continue
            request, reply = expected[step]
            try:
                async with asyncio.timeout_at(target + 0.045):
                    data = await reader.readexactly(len(request))
            except TimeoutError:
                assert not step, "Missed a required follow-up"
                continue
            assert data == request
            if reply is None or (before_set and step == 1):
                # Withhold the baseline response in the earlier case. The
                # pending journal already exists but no SET can be eligible.
                proc.kill()
                assert await proc.wait() < 0
                return int(reply is None)
            await asyncio.sleep(max(0, target + 0.025 - loop.time()))
            writer.write(reply)
            await writer.drain()
            step += 1
        origin += 4.9


async def launch(
    root, port, connections, stage, packets, flag, *, before_set=False, revoked=False
):
    assert connections.empty()
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        "-c",
        "import runpy,sys; runpy.run_path(sys.argv.pop(1))['phase']()",
        str(SCRIPT),
        stage,
        str(port),
        flag,
        "revoked" if revoked else "granted",
        cwd=root,
        stdout=asyncio.subprocess.PIPE,
    )
    writer = None
    commands = 0
    try:
        async with asyncio.timeout(105 if stage == "interrupt" else 45):
            reader, writer = await asyncio.wait_for(connections.get(), 15)
            writer.write(b"".join(packets))
            await writer.drain()
            assert await proc.stdout.readline() == b"ready\n"
            if stage == "interrupt":
                commands = await interrupt(
                    proc, reader, writer, packets, flag == "on", before_set=before_set
                )
            else:
                if stage == "settle":
                    # Send in batches. Passive observation may use them, a
                    # command cannot. The fourth trigger closes three cycles.
                    loop = asyncio.get_running_loop()
                    start = loop.time()
                    for i in range(31):
                        await asyncio.sleep(max(0, start + 0.49 * i - loop.time()))
                        offset = i % 10 * 10
                        writer.write(b"".join(packets[offset : offset + 10]))
                        await writer.drain()
                assert await proc.wait() == 0
            assert await reader.read() == b"" and connections.empty()
            return commands
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        if writer is not None:
            writer.close()
            await writer.wait_closed()


async def run(root, headers, start_active, *, before_set=False, revoke=False):
    from check_control_upgrade import _copy_sources, recorder_updates
    from verify_p2_continuity import verify

    original = root / "initial"
    _copy_sources(original, None)
    initial = synthetic(headers, start_active)
    previous = "on" if start_active else "off"
    connections = asyncio.Queue()
    async with await asyncio.start_server(
        lambda reader, writer: connections.put_nowait((reader, writer)), LOCAL, 0
    ) as server:
        port = server.sockets[0].getsockname()[1]
        await launch(original, port, connections, "create", initial, previous)
        _, switch, status, indicator = json.loads(
            (original / "expected.json").read_bytes()
        )
        ids = {"boost": switch, "command": status, "indicator": indicator}
        baseline = {}
        first = recorder_updates(original, ids, baseline)
        assert "idle" in first["command"] and previous in first["boost"]
        assert previous in first["indicator"]
        commands = await launch(
            original,
            port,
            connections,
            "interrupt",
            initial,
            previous,
            before_set=before_set,
        )
        assert commands == int(not before_set)
        reference = original / DOMAIN
        (path,) = reference.glob("bde-*/latest.json")
        pending = json.loads(path.read_bytes())
        assert pending["status"] == "unconfirmed" and pending["resolution"] is None
        assert pending["missing_confirmation"] == "unknown"
        assert pending["requested"] is (not start_active)
        assert pending["previous"] is start_active
        if revoke:
            # Separate the Recorder rows from the interrupted process before
            # asserting that no new active switch state appears after revocation.
            await launch(original, port, connections, "revoke", initial, previous)
            added = recorder_updates(original, ids, baseline)
            assert (
                "unconfirmed" in added["command"]
                and "confirmed" not in added["command"]
            )
            assert "unavailable" in added["boost"]
            assert json.loads(path.read_bytes()) == pending
        for flag in ("on", "off"):
            # A local user could have changed the setting in either case.
            # Even a matching report never proves this command succeeded.
            branch = root / flag
            shutil.copytree(original, branch)
            folder = branch / DOMAIN
            assert verify(reference, folder)["reasons"] == ["pending"]
            packets = synthetic(headers, flag == "on")
            history = baseline.copy()
            for stage in ("settle", "reload"):
                await launch(
                    branch, port, connections, stage, packets, flag, revoked=revoke
                )
                added = recorder_updates(
                    branch, ids, history, retired={"boost"} if revoke else set()
                )
                states = added["command"]
                assert "confirmed" not in states and "reconciled" in states, states
                if stage == "settle":
                    assert states.index("unconfirmed") < states.index("reconciled")
                else:
                    assert "unconfirmed" not in states
                assert flag in added["indicator"]
                if not revoke:
                    assert flag in added["boost"]
                result = verify(reference, folder)
                settled = json.loads((branch / path.relative_to(original)).read_bytes())
                assert settled == {
                    **pending,
                    "observed": flag == "on",
                    "resolution": "passive",
                }
                assert result["reasons"] == ["pending_reconciled"]
                assert result["resolved"] == 1 and not result["pending_after"]
                assert verify(folder, reference)["status"] == "invalid"
            print("observed", flag, "reconciled without retry", flush=True)
        assert json.loads(path.read_bytes()) == pending
    print(
        json.dumps(
            {
                "starts": 7 if revoke else 6,
                "boost_revoked": revoke,
                "initial": previous,
                "commands": commands,
                "interrupted": "before_set" if before_set else "before_ack",
                "post_restart_bytes": 0,
                "history_preserved": True,
                "local": True,
            }
        )
    )


if not __debug__:
    raise SystemExit("Assertions required")
sys.path.insert(0, str(SCRIPT.parent))
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument(
        "--revoke-boost",
        action="store_true",
        help="Revoke the switch in HA after interruption, before passive recovery.",
    )
    parser.add_argument(
        "--before-set",
        action="store_true",
        help="Stop after the second pre-read, before replying to it.",
    )
    parser.add_argument(
        "--start-active",
        action="store_true",
        help="Simulate an interrupted stop instead of an interrupted start.",
    )
    args = parser.parse_args()
    sys.path.insert(0, str(SCRIPT.parents[1]))
    try:
        headers = sequence(args.export)
    except OSError, ValueError, KeyError, TypeError, RecursionError:
        parser.error(
            "Expected a readable local HA export with a full reference rotation."
        )
    with tempfile.TemporaryDirectory(prefix="proxon-panel-") as directory:
        asyncio.run(
            run(
                Path(directory),
                headers,
                args.start_active,
                before_set=args.before_set,
                revoke=args.revoke_boost,
            )
        )
