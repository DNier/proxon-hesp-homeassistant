"""Restart native HA with each T300 grant and check the actual local RTU traffic.

The only peer is a new loopback server. No existing configuration, host,
credentials or port are accepted. Each child uses the same temporary HA store.
"""

import asyncio
import json
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

SCRIPT = Path(__file__).resolve()
DOMAIN = "proxon_hesp"

# Independent expectations for the panel's initial and changed words. Menu B,
# D01 and D03 take numeric HA inputs. Other controls use the switch services.
MENU = {
    "operation_enabled": (2, 1, 0),
    "target_temperature": (0, 500, 501),
    "boost_configured": (1, 0, 1),
    "heat_rod_target": (3, 430, 431),
    "display_standby": (9, 10, 11),
    "legionella_config": (25, 0, 1),
    "pv_priority_configured": (10, 0, 1),
}
ALL = frozenset(MENU)
STEPS = [
    frozenset(),
    ALL,
    *(group for key in MENU for group in (frozenset({key}), ALL - {key})),
    frozenset(),
]
# The two provisional intervals are application bounds, not manufacturer data.
# Only exercise the endpoints when that single right survived a restart.
BOUNDS = {
    "target_temperature": (20.0, 55.0, 50.01),
    "heat_rod_target": (20.0, 70.0, 43.01),
    "display_standby": (1, 300, 10.5),
}


def changes(rights):
    """Replay the b16 menu sequence before the separate rc1 tenths check."""
    for key, (address, initial, changed) in MENU.items():
        if key not in rights:
            continue
        yield key, 440 if rights == ALL and key == "heat_rod_target" else changed
        if len(rights) == 1 and key in BOUNDS:
            for value in BOUNDS[key][:2]:
                yield key, int(value if address == 9 else value * 10)
        yield key, initial
    if rights == ALL:
        _, initial, changed = MENU["heat_rod_target"]
        yield "heat_rod_target", changed
        yield "heat_rod_target", initial


def entity(key):
    address = MENU[key][0]
    return (
        "number" if address in {0, 3, 9} else "switch",
        key if address in {0, 25} else key + "_control",
    )


def display(key, word):
    if entity(key)[0] == "switch":
        return bool(word)
    return word if MENU[key][0] == 9 else word / 10


def check_settings(hass, registry, entry, controls, expected):
    """Check all seven reading entities and every granted control from HA."""
    for key, word in expected.items():
        value = display(key, word)
        domain = "binary_sensor" if type(value) is bool else "sensor"
        suffix = "legionella_configured" if key == "legionella_config" else key
        sensor = registry.async_get_entity_id(
            domain, DOMAIN, f"{entry.unique_id}_{suffix}"
        )
        assert sensor and registry.async_get(sensor).config_entry_id == entry.entry_id
        for eid in (sensor, controls[key][2]) if key in controls else (sensor,):
            actual = hass.states.get(eid).state
            if type(value) is bool:
                assert actual == ("on" if value else "off"), (eid, actual)
            else:
                assert float(actual) == value, (eid, actual)


async def select(hass, entry, c, rights, *, grant_all=False):
    """Reviewing a proposed selection alone must never change existing grants."""
    flow = hass.config_entries.options
    previous = entry.runtime_data
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    menu = await flow.async_configure(
        fid, {c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE}
    )
    assert menu["step_id"] == "t300_read"
    selection = (
        {"t300_select_all": True}
        if grant_all
        else {c.CONF_T300_CONTROL_SETTINGS: sorted(rights)}
    )
    review = await flow.async_configure(fid, selection)
    assert review["step_id"] == "t300_controls"
    assert entry.runtime_data is previous
    saved = await flow.async_configure(fid, {"confirm": True})
    assert saved["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.runtime_data is not previous
    assert entry.options[c.CONF_T300_CONTROL_SETTINGS] == sorted(rights)
    assert entry.runtime_data.control_capabilities == rights


async def check_controls(hass, registry, entry, rights):
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.proxon_hesp.t300_commands import CommandRejected

    runtime = entry.runtime_data
    assert runtime.control_capabilities == rights
    if rights:
        assert runtime.unit.runtime_proof["write_registers"] == sorted(
            MENU[k][0] for k in rights
        )
    else:
        assert runtime.control_owner is None
    ids = {}
    for key, (_, _, changed) in MENU.items():
        domain, suffix = entity(key)
        uid = f"{entry.unique_id}_{suffix}"
        eid = registry.async_get_entity_id(domain, DOMAIN, uid)
        state = hass.states.get(eid) if eid else None
        if key not in rights:
            assert not state or state.state == "unavailable", key
            try:
                value = display(key, changed)
                if key == "target_temperature":
                    await runtime.async_set_target_temperature(value)
                elif key == "legionella_config":
                    await runtime.async_set_legionella(value)
                else:
                    await runtime.async_set_setting(key, value)
            except CommandRejected:
                continue
            raise AssertionError(f"Revoked control accepted: {key}")
        row = registry.async_get(eid)
        assert row.config_entry_id == entry.entry_id and row.device_id
        ids[key] = [row.id, row.device_id, eid]
        if key in BOUNDS and len(rights) == 1:
            low, high, off_grid = BOUNDS[key]
            for invalid in (low - 1, high + 1, off_grid):
                try:
                    await hass.services.async_call(
                        domain,
                        "set_value",
                        {"entity_id": eid, "value": invalid},
                        blocking=True,
                    )
                except HomeAssistantError:
                    continue
                raise AssertionError(f"Invalid value accepted: {key}")
    expected = {key: initial for key, (_, initial, _) in MENU.items()}
    if runtime.uses_reference_blocks:
        check_settings(hass, registry, entry, ids, expected)
    for key, word in changes(rights):
        domain, _ = entity(key)
        value = display(key, word)
        data = {"entity_id": ids[key][2]}
        if domain == "number":
            service = "set_value"
            data["value"] = value
        else:
            service = "turn_on" if value else "turn_off"
        await hass.services.async_call(domain, service, data, blocking=True)
        assert runtime.reference_guard.pending is None
        result = runtime.commands.last_result
        assert result.status == "readback_verified" and result.acknowledged
        assert result.capability == key and result.address == MENU[key][0]
        assert result.before_raw == expected[key]
        assert (
            result.write_attempted and result.requested_raw == result.after_raw == word
        )
        expected[key] = word
        check_settings(hass, registry, entry, ids, expected)
    return ids


async def interruption(hass, registry, entry, c, index):
    """Stop after the request, restart and verify the original operation token."""
    from custom_components.proxon_hesp.t300_commands import CommandRejected

    key = "boost_configured"
    rt = entry.runtime_data
    if index == 0:
        await select(hass, entry, c, {key})
        return
    guard = rt.reference_guard
    assert guard.ready
    if index == 1:
        assert not guard.pending
        switch = registry.async_get_entity_id(
            "switch", DOMAIN, f"{entry.unique_id}_{key}_control"
        )
        assert hass.states.is_state(switch, "off")
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": switch}, blocking=True
        )
        raise AssertionError("Expected the simulator to interrupt this process")
    if index == 4:
        assert rt.reference_read_only and not guard.pending
        return
    pending = guard.pending
    assert pending["intent"]["capability"] == key
    assert rt.data[key] is True
    if index == 2:
        assert rt.control_capabilities == {key} and rt.commands.inhibited
        try:
            await rt.async_set_setting(key, False)
        except CommandRejected:
            pass
        else:
            raise AssertionError("Open operation allowed a second change")
        await select(hass, entry, c, set())
        assert entry.runtime_data.reference_guard.pending == pending
        return
    assert index == 3 and rt.reference_read_only and not rt.control_capabilities
    # Wait for the next scheduled poll with no explicit refresh or F17 request.
    result = await hass.services.async_call(
        DOMAIN,
        "reconcile_t300_command",
        {
            "config_entry_id": entry.entry_id,
            "operation_id": pending["operation_id"],
            "expected_raw": 1,
        },
        blocking=True,
        return_response=True,
    )
    assert result["operation_id"] == pending["operation_id"]
    assert result["address"] == result["after_raw"] == 1
    assert result["status"] == "explicitly_reconciled"
    assert not result["acknowledged"] and not result["write_attempted"]
    assert not guard.pending


def phase():
    from check_control_upgrade import _install_device, exercise

    root = Path.cwd()
    index, port, crash_test = map(int, sys.argv[1:])

    async def scenario(hass, registry, ce, c):
        entries = hass.config_entries
        if index == 0:
            assert not entries.async_entries(DOMAIN)
            await _install_device(entries, c.PROFILE_T300, port, "t300")
        (entry,) = entries.async_entries(DOMAIN)
        if entry.state is ce.ConfigEntryState.NOT_LOADED:
            assert await entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ce.ConfigEntryState.LOADED
        if crash_test:
            await interruption(hass, registry, entry, c, index)
            return
        rights = STEPS[index]
        if index:
            assert entry.options[c.CONF_T300_CONTROL_SETTINGS] == sorted(rights)
        controls = await check_controls(hass, registry, entry, rights)
        if index + 1 < len(STEPS):
            next_set = STEPS[index + 1]
            if len(next_set) in (6, 7):
                await select(hass, entry, c, ALL, grant_all=True)
            if next_set != ALL:
                await select(hass, entry, c, next_set)
        await hass.async_add_executor_job(
            (root / "grants.json").write_text,
            json.dumps([entry.entry_id, controls]),
        )

    asyncio.run(exercise(root, "restart", [port], False, scenario=scenario))


def expected_requests(index, start, words):
    probe = [(4, 81, 1), (4, 13, 1), (4, 14, 1)]
    plan = list(start) if index else probe + [(fc, a, 1) for fc, a in words]
    rights = STEPS[index]
    if rights == ALL:
        # Independent wire expectations from T300_WRITE_ACCEPTANCE.md, not
        # generated by the helper driving HA or the integration's encoder.
        writes = [
            (2, 0),
            (2, 1),
            (0, 501),
            (0, 500),
            (1, 1),
            (1, 0),
            (3, 440),
            (3, 430),
            (9, 11),
            (9, 10),
            (25, 1),
            (25, 0),
            (10, 1),
            (10, 0),
            (3, 431),
            (3, 430),
        ]
    else:
        writes = [(MENU[key][0], raw) for key, raw in changes(rights)]
    for address, raw in writes:
        block = (3, 0, 4) if address < 4 else (3, 9, 2) if address < 25 else (3, 25, 1)
        plan.extend([(4, 81, 1), (3, 39, 1), block, (6, address, raw), block])
    if index + 1 < len(STEPS):
        plan.extend(start)
        if len(STEPS[index + 1]) == 6:
            plan.extend(start)
    return plan


async def check_interruption(root, peer, start, poll, words):
    setup = expected_requests(0, start, words)
    expected = [
        setup,
        [*start, (4, 81, 1), (3, 39, 1), (3, 0, 4), (6, 1, 1)],
        start * 2,
        start + poll,
        start,
    ]
    pending = None
    for index, plan in enumerate(expected):
        await launch(root, peer, index, crash_test=True)
        assert requests(peer) == plan, requests(peer)
        assert peer.words[1] == int(index > 0)
        (journal,) = (root / DOMAIN).glob("t300-writes-*.jsonl")
        rows = [json.loads(row) for row in journal.read_bytes().splitlines()]
        if index == 1:
            assert rows[-1]["kind"] == "pending"
            pending = rows[-1]
        elif index == 2:
            assert rows[-1] == pending
        elif index >= 3:
            assert rows[-2] == pending and rows[-1]["kind"] == "reconciled"
            assert rows[-1]["operation_id"] == pending["operation_id"]
        print("interruption", index + 1, len(plan), rows[-1]["kind"], flush=True)
    assert peer.connections == peer.closed_connections
    print(
        json.dumps(
            {
                "starts": len(expected),
                "interrupted_changes": 1,
                "writes_after_restart": 0,
                "local": True,
            }
        )
    )


def requests(peer):
    return [(r["function"], r["address"], r["argument"]) for r in peer.requests]


async def launch(root, peer, index, *, crash_test=False):
    """Only terminate a disposable HA child started here, never a live instance."""
    interrupt = crash_test and index == 1
    peer.mode = "lost_ack" if interrupt else "normal"
    peer.requests.clear()
    peer.responses.clear()
    peer.disconnected.clear()
    peer.seen.clear()
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        "-c",
        "import runpy,sys; runpy.run_path(sys.argv.pop(1))['phase']()",
        str(SCRIPT),
        str(index),
        str(peer.port),
        str(int(crash_test)),
        cwd=root,
    )
    try:
        async with asyncio.timeout(60):
            if interrupt:
                while not peer.writes and proc.returncode is None:
                    await peer.seen.wait()
                    peer.seen.clear()
                assert (
                    len(peer.writes) == 1
                    and len(peer.responses) == len(peer.requests) - 1
                )
                proc.kill()
                assert await proc.wait() < 0
            else:
                assert await proc.wait() == 0, (index, peer.faults, len(peer.requests))
            await peer.disconnected.wait()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert not peer.faults and peer.peak_connections == 1, peer.faults


async def run(root, *, crash_test):
    from check_control_upgrade import POLL, START, _copy_sources
    from check_t300_native import VERSIONS, WORDS
    from check_t300_strict_port import peer_scope

    assert all(version(name) == pin for name, pin in VERSIONS.items())
    _copy_sources(root, None)
    initial = {address: raw for address, raw, _ in MENU.values()} | {39: 1}
    ids = {}
    writes = 0
    async with peer_scope() as peer:
        peer.words = initial.copy()
        peer.input_words = {a: v for (f, a), v in WORDS.items() if f == 4}
        peer.input_words.update({23: 2, 59: 100, 60: 20})
        peer.read_blocks = set(START) | {(fc, a, 1) for fc, a in WORDS}
        if crash_test:
            await check_interruption(root, peer, START, POLL, WORDS)
            return
        for index, rights in enumerate(STEPS):
            await launch(root, peer, index)
            actual = requests(peer)
            assert actual == expected_requests(index, START, WORDS), (index, actual)
            assert peer.words == initial
            entry, controls = json.loads((root / "grants.json").read_bytes())
            assert controls.keys() == rights
            if index == 0:
                original = entry
            assert entry == original
            if index == 1:
                ids = controls
            assert controls == {k: ids[k] for k in rights}
            writes += len(peer.writes)
            print("start", index + 1, sorted(rights), len(peer.writes), flush=True)
    assert writes == 120 and peer.connections == peer.closed_connections
    print(json.dumps({"starts": len(STEPS), "verified_changes": writes, "local": True}))


if not __debug__:
    raise SystemExit("Assertions required")
sys.path.insert(0, str(SCRIPT.parent))
if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--interruption"]):
        raise SystemExit("Optional: --interruption")
    with tempfile.TemporaryDirectory(prefix="proxon-grants-") as directory:
        asyncio.run(run(Path(directory), crash_test=bool(sys.argv[1:])))
