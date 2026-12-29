"""V0038 combined controls with synthetic blocks and a real private journal."""

import asyncio
from itertools import count
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import t300_commands as commands
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    T300Commands,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_connection import MENU_B_0038
from custom_components.proxon_hesp.t300_settings import SETTINGS
from custom_components.proxon_hesp.t300_write_guard import WriteGuardError
from custom_components.proxon_hesp.t300_write_plan import (
    SingleRegisterIntent,
    propose_d04,
    propose_setting,
    propose_target_temperature,
)
from tests.test_t300_write_guard import make_guard

POLICY = WritePolicy(True, frozenset(SETTINGS), MENU_B_0038)
PREFLIGHT = [(4, 81, 1), (3, 39, 1)]
CASES = [
    ("target_temperature", 50.1, 0, 501, (3, 0, 4)),
    ("boost_configured", True, 1, 1, (3, 0, 4)),
    ("operation_enabled", False, 2, 0, (3, 0, 4)),
    ("heat_rod_target", 44.0, 3, 440, (3, 0, 4)),
    ("heat_rod_target", 43.1, 3, 431, (3, 0, 4)),
    ("display_standby", 11, 9, 11, (3, 9, 2)),
    ("pv_priority_configured", True, 10, 1, (3, 9, 2)),
    ("legionella_config", True, 25, 1, (3, 25, 1)),
]


class BlockPort:
    """Keep distinct neighbors so the tests catch wrong offsets on readback."""

    single_frame_writes_verified = True

    def __init__(self):
        self.config = SimpleNamespace(reference_control="combined")
        self.words = {0: 500, 1: 0, 2: 1, 3: 430, 9: 10, 10: 0, 25: 0, 39: 1}
        self.log = []
        self.firmware = 38
        self.lose_ack = False
        self.drop_write = False
        self.truncate = False

    async def read_input_registers(self, address, count):
        self.log.append((4, address, count))
        return [self.firmware]

    async def read_holding_registers(self, address, count):
        self.log.append((3, address, count))
        block = [self.words[i] for i in range(address, address + count)]
        return block[:-1] if self.truncate and count > 1 else block

    async def write_register_once(self, address, value, *, before_dispatch):
        before_dispatch()
        self.log.append((6, address, value))
        if not self.drop_write:
            self.words[address] = value
        if self.lose_ack:
            raise TimeoutError


@pytest.fixture
async def setup(tmp_path, monkeypatch):
    # Exercise dispatch and journal recovery independently of host I/O latency.
    # The expiry case supplies its own timestamps.
    ticks = count(0, 1_000_000)
    monkeypatch.setattr(commands, "time", SimpleNamespace(monotonic_ns=ticks.__next__))
    path = tmp_path / "proxon_hesp" / "guard.jsonl"
    guard = make_guard(path)
    await guard.initialize()
    port = BlockPort()
    masked = []
    controller = T300Commands(
        port,
        asyncio.Lock(),
        POLICY,
        write_guard=guard,
        on_uncertain_register=masked.append,
    )
    return SimpleNamespace(
        command=controller, port=port, guard=guard, path=path, masked=masked
    )


@pytest.mark.parametrize("capability,desired,address,raw,block", CASES)
@pytest.mark.parametrize("lost_ack", [False, True])
async def test_combined_single_dispatch_and_restart(
    setup, capability, desired, address, raw, block, lost_ack
):
    port, cmd = setup.port, setup.command
    port.lose_ack = lost_ack
    if capability == "legionella_config":
        intent = propose_d04(desired)
    elif capability == "target_temperature":
        intent = propose_target_temperature(desired, write_range=MENU_B_0038)
    else:
        intent = propose_setting(capability, desired)
    assert intent.readback_expectation == ((address, raw),)
    before = port.words[address]
    if not lost_ack:
        result = await cmd.apply(intent, expected_before_raw=before)
        assert result.status == "readback_verified" and result.after_raw == raw
        assert not setup.masked and not cmd.inhibited
        assert port.log == [*PREFLIGHT, block, (6, address, raw), block]
        result = await cmd.apply(intent, expected_before_raw=raw)
        assert result.status == "unchanged" and not result.write_attempted
        assert port.log == [
            *PREFLIGHT,
            block,
            (6, address, raw),
            block,
            *PREFLIGHT,
            block,
        ]
        return

    with pytest.raises(CommandUnconfirmed) as error:
        await cmd.apply(intent, expected_before_raw=before)
    assert not error.value.result.acknowledged and error.value.result.after_raw == raw
    assert port.log == [*PREFLIGHT, block, (6, address, raw), block]
    assert setup.masked == [capability] and cmd.inhibited
    guard = make_guard(setup.path, require_existing=True)
    await guard.initialize()
    assert guard.pending["intent"] == {
        "capability": capability,
        "address": address,
        "requested_raw": raw,
        "before_raw": before,
        "source_id": intent.source_id,
    }
    restarted = T300Commands(port, asyncio.Lock(), POLICY, write_guard=guard)
    token = guard.pending["operation_id"]
    port.log.clear()
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await restarted.apply(propose_d04(False), expected_before_raw=0)
    with pytest.raises(CommandRejected, match="invalid_expected_reconciliation"):
        await restarted.reconcile(expected_raw=900, expected_operation_id=token)
    assert not port.log
    result = await restarted.reconcile(expected_raw=raw, expected_operation_id=token)
    assert result.status == "explicitly_reconciled" and guard.pending is None
    assert port.log == [(4, 81, 1), block]


@pytest.mark.parametrize(
    "capability,desired",
    [
        ("legionella_config", True),
        ("target_temperature", 50),
        ("clock_minute_qualification", 15),
        ("boost_configured", 1),
        ("operation_enabled", "on"),
        ("heat_rod_target", 43.05),
        ("heat_rod_target", 19.9),
        ("heat_rod_target", 70.1),
        ("display_standby", True),
        ("pv_priority_configured", 2),
    ],
)
def test_additional_proposals_are_named_typed_and_bounded(capability, desired):
    with pytest.raises(ValueError):
        propose_setting(capability, desired)


@pytest.mark.parametrize(
    "fault,code",
    [
        ("wrong_profile", "write_capability_disabled"),
        ("missing", "invalid_expected_before_value"),
        ("out_of_range", "invalid_expected_before_value"),
        ("firmware", "unsupported_t300_firmware"),
        ("f17", "modbus_write_not_enabled"),
        ("changed", "before_value_changed"),
        ("truncated", "preflight_read_failed"),
        ("invalid", "preflight_read_failed"),
    ],
)
async def test_combined_preflight_fails_closed(setup, fault, code):
    port = setup.port
    if fault == "wrong_profile":
        port.config.reference_control = "legionella_config"
    if fault == "firmware":
        port.firmware = 37
    if fault == "f17":
        port.words[39] = 0
    if fault == "changed":
        port.words[3] = 440
    if fault == "truncated":
        port.truncate = True
    if fault == "invalid":
        port.words[3] = 65535
    before = {"missing": None, "out_of_range": 199}.get(fault, 430)
    with pytest.raises(CommandRejected, match=code):
        await setup.command.apply(
            propose_setting("heat_rod_target", 44), expected_before_raw=before
        )
    assert not any(call[0] == 6 for call in port.log)
    assert not setup.guard.pending and not setup.masked


async def test_expired_combined_request_never_reaches_the_port(setup, monkeypatch):
    ticks = iter((0, 30_000_000_000, 30_000_000_000))
    monkeypatch.setattr(commands, "time", SimpleNamespace(monotonic_ns=ticks.__next__))
    with pytest.raises(CommandRejected, match="t300_setting_request_expired"):
        await setup.command.apply(
            propose_setting("display_standby", 5), expected_before_raw=10
        )
    assert not setup.port.log and not setup.guard.pending


async def test_combined_mismatch_stays_masked_without_retry(setup):
    setup.port.drop_write = True
    with pytest.raises(CommandUnconfirmed) as error:
        await setup.command.apply(
            propose_setting("pv_priority_configured", True), expected_before_raw=0
        )
    assert error.value.result.error_code == "readback_mismatch"
    assert setup.port.log == [*PREFLIGHT, (3, 9, 2), (6, 10, 1), (3, 9, 2)]
    assert setup.masked == ["pv_priority_configured"] and setup.guard.pending


@pytest.mark.parametrize("h0,expected", [(501, 501), (0xFFFF, None)])
async def test_reconcile_out_of_range_d01_after_switch_to_menu_b_profile(
    setup, h0, expected
):
    setup.port.drop_write = True
    with pytest.raises(CommandUnconfirmed) as error:
        await setup.command.apply(
            propose_setting("heat_rod_target", 44), expected_before_raw=430
        )
    setup.port.config.reference_control = "target_temperature"
    setup.port.words[0] = h0  # Changed or lost since the new owner's last poll.
    setup.port.words[3] = 701  # Readable, outside the write range.
    setup.port.log.clear()
    policy = WritePolicy(True, frozenset({"target_temperature"}), MENU_B_0038)
    shared = {}
    owner = T300Commands(
        setup.port,
        asyncio.Lock(),
        policy,
        write_guard=setup.guard,
        on_shared_setting=shared.__setitem__,
    )
    result = await owner.reconcile(
        expected_raw=701, expected_operation_id=error.value.result.operation_id
    )
    assert result.after_raw == 701 and setup.guard.pending is None
    assert shared == {
        "target_temperature": expected,
        "boost_configured": 0,
        "operation_enabled": 1,
    }
    with pytest.raises(CommandRejected, match="write_capability_disabled"):
        await owner.apply(propose_setting("heat_rod_target", 44))
    assert setup.port.log == [(4, 81, 1), (3, 0, 4)]


@pytest.mark.parametrize("truncated", [False, True])
async def test_reconcile_pv_after_switch_to_d04_keeps_only_complete_observations(
    setup, truncated
):
    setup.port.drop_write = True
    with pytest.raises(CommandUnconfirmed):
        await setup.command.apply(
            propose_setting("pv_priority_configured", True), expected_before_raw=0
        )
    pending = setup.guard.pending
    setup.port.config.reference_control = "legionella_config"
    setup.port.words[9] = 11
    setup.port.truncate = truncated
    setup.port.log.clear()
    shared = {}
    owner = T300Commands(
        setup.port,
        asyncio.Lock(),
        WritePolicy(True, frozenset({"legionella_config"})),
        write_guard=setup.guard,
        on_shared_setting=shared.__setitem__,
    )
    # A fresh D03 observation cannot confirm a mismatched or missing D05.
    code = "read_failed" if truncated else "value_changed"
    with pytest.raises(CommandRejected, match=f"t300_reconciliation_{code}"):
        await owner.reconcile(
            expected_raw=1, expected_operation_id=pending["operation_id"]
        )
    assert shared == ({} if truncated else {"display_standby": 11})
    assert setup.guard.pending == pending and owner.inhibited
    assert setup.port.log == [(4, 81, 1), (3, 9, 2)]


async def test_d01_whole_degree_history_and_new_tenths_survive_reload(setup):
    legacy = {
        "capability": "heat_rod_target",
        "address": 3,
        "requested_raw": 440,
        "before_raw": 430,
        "source_id": "T300:0038:D01:provisional-v1",
    }
    for field in ("before_raw", "requested_raw"):
        with pytest.raises(WriteGuardError, match="invalid_guard_intent"):
            await setup.guard.arm({**legacy, field: 431})
    token = await setup.guard.arm(legacy)
    await setup.guard.resolve(
        token, {"after_raw": 440, "acknowledged": True, "error_code": None}
    )
    setup.port.words[3] = 440
    for before, after in ((440, 431), (431, 430)):
        result = await setup.command.apply(
            propose_setting("heat_rod_target", after / 10), expected_before_raw=before
        )
        assert result.after_raw == after
    guard = make_guard(setup.path, require_existing=True)
    await guard.initialize()
    assert guard.ready and guard.pending is None


async def test_ledger_rejects_misdirected_or_impossible_intents_and_results(setup):
    with pytest.raises(ValueError, match="invalid_setting_intent"):
        SingleRegisterIntent("heat_rod_target", 701)
    intent = {
        "capability": "heat_rod_target",
        "address": 3,
        "requested_raw": 440,
        "before_raw": 430,
        "source_id": SETTINGS["heat_rod_target"].source_id,
    }
    for changed in ({"address": 0}, {"requested_raw": 701}, {"before_raw": False}):
        with pytest.raises(WriteGuardError, match="invalid_guard_intent"):
            await setup.guard.arm({**intent, **changed})
    token = await setup.guard.arm(intent)
    with pytest.raises(WriteGuardError, match="invalid_guard_result"):
        await setup.guard.resolve(
            token, {"after_raw": 801, "acknowledged": True, "error_code": None}
        )
    assert setup.guard.pending["operation_id"] == token
