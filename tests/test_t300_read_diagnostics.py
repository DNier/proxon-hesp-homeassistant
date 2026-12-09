"""Read failures against actual pinned SDK and an audited local RTU peer."""

import asyncio
import json
from contextlib import asynccontextmanager
from copy import deepcopy

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry
from tmodbus.exceptions import CRCError, IllegalDataAddressError

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.t300_commands import T300Commands, WritePolicy
from custom_components.proxon_hesp.t300_read_diagnostics import (
    BACKEND_INVOKED,
    LOCAL_REFUSAL,
    ReadDiagnostics,
    begin_read,
    exception_chain,
)
from custom_components.proxon_hesp.t300_strict_port import (
    StrictPortConfig,
    T300StrictPort,
)
from tests.test_t300 import WORDS, FakeUnit
from tools.check_t300_strict_port import (
    _POLICY,
    SyntheticPeer,
    crc,
    install_audit,
)


class ReadFaultPeer(SyntheticPeer):
    """Fault only a selected read, leaving the real strict client unchanged."""

    def __init__(self):
        super().__init__()
        self.fault = None
        self.fault_identity = (4, 12)
        self.words.update(
            {address: word for (_function, address), word in WORDS.items()}
        )

    async def _reply(self, writer, body):
        request = self.requests[-1]
        if (
            self.fault
            and (request["function"], request["address"]) == self.fault_identity
        ):
            if self.fault == "timeout":
                return
            if self.fault == "crc":
                writer.write(body + bytes((crc(body)[0] ^ 1, crc(body)[1])))
                await writer.drain()
                return
            if self.fault == "peer_close":
                writer.close()
                await writer.wait_closed()
                return
            if self.fault == "device_exception":
                return await super()._reply(
                    writer, bytes((20, request["function"] | 0x80, 2))
                )
        return await super()._reply(writer, body)


@asynccontextmanager
async def local_peer():
    install_audit()
    policy = {"port": None}
    token = _POLICY.set(policy)
    peer = ReadFaultPeer()
    server = await asyncio.start_server(peer.handle, "127.0.0.1", 0)
    peer.port = policy["port"] = server.sockets[0].getsockname()[1]
    try:
        yield peer
    finally:
        server.close()
        await server.wait_closed()
        for writer in tuple(peer._writers):
            writer.close()
        if peer._handlers:
            await asyncio.wait_for(asyncio.gather(*peer._handlers), 3)
        _POLICY.reset(token)


@pytest.mark.parametrize("fault", ["timeout", "crc", "peer_close", "device_exception"])
async def test_real_read_fault_survives_later_closed_port_polls(
    hass, monkeypatch, socket_enabled, fault, caplog
):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    async with local_peer() as peer:
        port = T300StrictPort(
            StrictPortConfig(
                "127.0.0.1",
                peer.port,
                20,
                timeout_seconds=0.15,
                message_spacing_seconds=0,
            )
        )
        entry = MockConfigEntry(
            domain="proxon_hesp", data={"profile": "t300_v38_modbus"}
        )
        entry.add_to_hass(hass)
        # Isolate transport diagnostics from the separately tested, published
        # entry recovery policy: an unbound reader cannot reconnect itself.
        owner = entry.runtime_data = t300.T300Coordinator(hass, None, port)
        await port.start()
        try:
            await owner._async_update_data()
            baseline = deepcopy(owner.read_diagnostics["last_successful_poll"])
            assert baseline["poll_id"] == 1
            assert len(peer.requests) == 17 and not peer.writes
            assert owner.read_diagnostics["transport"]["first_failure"] is None
            peer.fault = fault
            with pytest.raises(UpdateFailed):
                await owner._async_update_data()
            observed = owner.read_diagnostics
            root = deepcopy(observed["transport"]["first_failure"])
            actual_read_failure = deepcopy(observed["poll_reads"]["first_failure"])
            assert root is not None and actual_read_failure is not None
            assert actual_read_failure["function"] == 4
            assert actual_read_failure["address"] == 12
            assert actual_read_failure["count"] == 1
            assert actual_read_failure["stage"] == "core"
            assert actual_read_failure["poll_id"] == 2
            assert actual_read_failure["io_state"] == BACKEND_INVOKED
            assert (
                actual_read_failure["request_start_monotonic_ns"]
                <= actual_read_failure["request_end_monotonic_ns"]
            )
            assert actual_read_failure["request_start_utc"].endswith("+00:00")
            assert actual_read_failure["exception_chain"]
            assert not port.connected and port.state == "failed"
            count = len(peer.requests)
            for _ in range(3):
                with pytest.raises(UpdateFailed):
                    await owner._async_update_data()
            final = owner.read_diagnostics
            assert len(peer.requests) == count  # proof: no new FC03/04 on the peer
            assert peer.connections == 1 and not peer.writes
            assert final["transport"]["first_failure"] == root
            assert final["poll_reads"]["first_failure"] == actual_read_failure
            assert final["poll_reads"]["last_failure"] == actual_read_failure
            assert final["poll_reads"]["local_refusal_count"] == 3
            assert final["transport"]["local_refusal_count"] == 3
            refusal = final["poll_reads"]["last_local_refusal"]
            assert refusal["address"] == 81 and refusal["io_state"] == LOCAL_REFUSAL
            assert refusal["backend_invoked"] is False
            assert refusal["error_code"] == "port_not_open"
            assert final["last_successful_poll"] == baseline
            assert owner.last_poll["poll_id"] == 5 and not owner.last_poll["success"]
            messages = [
                record
                for record in caplog.records
                if record.name == t300.__name__
                and record.getMessage().startswith("T300 first read failure:")
            ]
            assert len(messages) == 1 and messages[0].exc_info is None
            logged = json.loads(messages[0].getMessage().split(": ", 1)[1])
            assert logged == actual_read_failure
            diagnostic = await async_get_config_entry_diagnostics(hass, entry)
            assert diagnostic["read_diagnostics"] == final
            types = {x["type"] for x in actual_read_failure["exception_chain"]}
            if fault == "timeout":
                assert actual_read_failure["error_code"] == "timeout"
                assert "TimeoutError" in types
            elif fault == "crc":
                assert actual_read_failure["error_code"] == "invalid_response"
                assert "CRCError" in types
            elif fault == "device_exception":
                assert actual_read_failure["error_code"] == "device_exception"
                assert any(
                    x.get("modbus_exception_code") == 2
                    for x in actual_read_failure["exception_chain"]
                )
                assert "IllegalDataAddressError" in types
            else:
                assert final["transport"]["first_connection_loss"] is not None
            # Snapshots are defensive: a diagnostic client cannot alter the cause.
            final["transport"]["first_failure"]["error_code"] = "changed"
            assert owner.read_diagnostics["transport"]["first_failure"] == root
        finally:
            await port.close()


@pytest.mark.parametrize("stage", ["d04_control", "candidate:valve_diagnostic"])
async def test_optional_read_failure_is_retained_even_when_core_poll_succeeds(
    hass, tmp_path, monkeypatch, socket_enabled, stage
):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    hass.config.config_dir = str(tmp_path)
    async with local_peer() as peer:
        identity = (3, 25) if stage == "d04_control" else (4, 22)
        peer.words[identity[1]] = 0
        peer.fault_identity = identity
        port = T300StrictPort(
            StrictPortConfig(
                "127.0.0.1",
                peer.port,
                20,
                timeout_seconds=0.15,
                message_spacing_seconds=0,
            )
        )
        entry = MockConfigEntry(
            domain="proxon_hesp", data={"profile": "t300_v38_modbus"}
        )
        entry.add_to_hass(hass)
        owner = t300.T300Coordinator(hass, entry, port)
        if stage == "d04_control":
            owner.commands = T300Commands(
                port,
                owner.operation_lock,
                WritePolicy(True, frozenset({"legionella_config"})),
            )
        else:
            await owner.acquisition.start(60, ["valve_diagnostic"])
        await port.start()
        try:
            peer.fault = "timeout"
            await owner._async_update_data()
            assert owner.last_poll["success"] is True
            diagnostics = owner.read_diagnostics
            failure = deepcopy(diagnostics["poll_reads"]["first_failure"])
            assert failure["stage"] == stage
            assert (failure["function"], failure["address"]) == identity
            assert failure["error_code"] == "timeout"
            assert not port.connected
            count = len(peer.requests)
            with pytest.raises(UpdateFailed):
                await owner._async_update_data()
            assert len(peer.requests) == count and not peer.writes
            assert owner.read_diagnostics["poll_reads"]["first_failure"] == failure
            assert owner.read_diagnostics["last_successful_poll"]["poll_id"] == 1
            assert (
                "optional_read_failures_separate"
                in owner.read_diagnostics["last_successful_poll"]["semantics"]
            )
        finally:
            await owner.acquisition.stop()
            await port.close()


def test_sanitized_chain_keeps_codes_and_types_without_private_text_or_bytes():
    crc_error = CRCError("privatehost-secret-password", response_bytes=b"secret-frame")
    outer = TimeoutError("socket://private-host:4196 token=sensitive")
    outer.__cause__ = crc_error
    chain = exception_chain(outer)
    assert [row["type"] for row in chain] == ["TimeoutError", "CRCError"]
    dumped = json.dumps(chain)
    assert (
        "private" not in dumped and "secret" not in dumped and "sensitive" not in dumped
    )
    response = IllegalDataAddressError(4)
    chain = exception_chain(response)
    assert chain[0]["error_code"] == 2 and chain[0]["function_code"] == 4


def test_long_cyclic_exception_chain_is_bounded_and_unknown_codes_omitted():
    first = current = OSError("private")
    first.error_code = "token-private-123"
    for _ in range(20):
        current.__cause__ = OSError("private")
        current = current.__cause__
    current.__cause__ = first
    chain = exception_chain(first)
    assert len(chain) == 6 and all("error_code" not in row for row in chain)


def test_exception_properties_cannot_break_diagnostics_or_expose_text():
    class HostileError(Exception):
        @property
        def error_code(self):
            raise RuntimeError("credential-private-value")

    assert exception_chain(HostileError("privatehost")) == [
        {"type": "Exception", "relation": "raised"}
    ]


@pytest.mark.parametrize("missing", [True, False])
async def test_native_diagnostic_without_runtime_returns_unknown_setup_state(
    hass, missing
):
    entry = MockConfigEntry(domain="proxon_hesp", data={"profile": "t300_v38_modbus"})
    entry.add_to_hass(hass)
    if not missing:
        entry.runtime_data = None
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["runtime_available"] is False
    assert result["entry_state"] == entry.state.value
    assert result["last_update_success"] is None and result["read_only"] is None
    assert result["read_diagnostics"] is None
    assert (
        result["diagnostic_limit"] == "first_refresh_cause_unavailable_without_runtime"
    )


async def test_idle_connection_loss_preserves_callback_before_local_read_refusal(
    hass, monkeypatch, socket_enabled, caplog
):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    async with local_peer() as peer:
        failed = asyncio.Event()

        def state_changed(state):
            if state == "failed":
                failed.set()

        port = T300StrictPort(
            StrictPortConfig("127.0.0.1", peer.port, 20, message_spacing_seconds=0),
            on_state_change=state_changed,
        )
        await port.start()
        try:
            await port.read_input_registers(81, 1)
            for writer in tuple(peer._writers):
                writer.close()
            await asyncio.wait_for(failed.wait(), 2)
            before = deepcopy(port.read_diagnostics["first_failure"])
            assert before["stage"] == "connection_lost"
            assert before["function"] is None and before["address"] is None
            calls = len(peer.requests)
            entry = MockConfigEntry(
                domain="proxon_hesp", data={"profile": "t300_v38_modbus"}
            )
            entry.add_to_hass(hass)
            owner = t300.T300Coordinator(hass, entry, port)
            for _ in range(3):
                with pytest.raises(UpdateFailed):
                    await owner._async_update_data()
            assert len(peer.requests) == calls
            assert port.read_diagnostics["first_failure"] == before
            assert (
                port.read_diagnostics["last_local_refusal"]["io_state"] == LOCAL_REFUSAL
            )
            messages = [
                r.getMessage()
                for r in caplog.records
                if r.name == t300.__name__
                and r.getMessage().startswith("T300 first read failure:")
            ]
            assert len(messages) == 1
            logged = json.loads(messages[0].split(": ", 1)[1])
            assert logged["stage"] == "connection_lost"
            assert logged["error_code"] == "connection_lost"
            assert (
                logged["request_end_monotonic_ns"] == before["request_end_monotonic_ns"]
            )
            assert logged["observed_by_poll_id"] == 1
        finally:
            await port.close()


async def test_native_unknown_io_and_response_validation_keep_last_good_poll(
    hass, monkeypatch
):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    entry = MockConfigEntry(domain="proxon_hesp", data={"profile": "t300_v38_modbus"})
    entry.add_to_hass(hass)
    port = FakeUnit()
    owner = t300.T300Coordinator(hass, entry, port)
    await owner._async_update_data()
    good = deepcopy(owner.read_diagnostics["last_successful_poll"])
    port.words[4, 12] = []
    with pytest.raises(UpdateFailed):
        await owner._async_update_data()
    failure = owner.read_diagnostics["poll_reads"]["first_failure"]
    assert failure["stage"] == "response_validation:core"
    assert failure["error_code"] == "invalid_single_register_response"
    assert failure["io_state"] == "reader_api_invoked_io_unknown"
    assert failure["backend_invoked"] is None
    assert owner.read_diagnostics["last_successful_poll"] == good
    port.words[4, 12] = [1080]
    await owner._async_update_data()
    assert owner.read_diagnostics["last_successful_poll"]["poll_id"] == 3
    assert owner.read_diagnostics["poll_reads"]["first_failure"] == failure


async def test_failed_first_refresh_is_logged_even_without_published_runtime(
    hass, monkeypatch, socket_enabled, caplog
):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    async with local_peer() as peer:
        port = T300StrictPort(
            StrictPortConfig(
                "127.0.0.1",
                peer.port,
                20,
                timeout_seconds=0.15,
                message_spacing_seconds=0,
            )
        )
        entry = MockConfigEntry(
            domain="proxon_hesp", data={"profile": "t300_v38_modbus"}
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.SETUP_IN_PROGRESS)
        owner = t300.T300Coordinator(hass, entry, port)
        peer.fault = "timeout"
        await port.start()
        try:
            with pytest.raises(ConfigEntryNotReady):
                await owner.async_config_entry_first_refresh()
            assert getattr(entry, "runtime_data", None) is None
            result = await async_get_config_entry_diagnostics(hass, entry)
            assert result["runtime_available"] is False
            messages = [
                r.getMessage()
                for r in caplog.records
                if r.name == t300.__name__
                and r.getMessage().startswith("T300 first read failure:")
            ]
            assert len(messages) == 1
            logged = json.loads(messages[0].split(": ", 1)[1])
            assert logged["function"] == 4 and logged["address"] == 12
            assert logged["poll_id"] == 1 and logged["error_code"] == "timeout"
            assert len(peer.requests) == 6 and not peer.writes
        finally:
            await port.close()


async def test_first_error_log_contains_no_private_backend_message(hass, caplog):
    entry = MockConfigEntry(domain="proxon_hesp", data={"profile": "t300_v38_modbus"})
    entry.add_to_hass(hass)
    unit = FakeUnit()
    unit.words[4, 81] = OSError("socket://private-host:4196 token=secret-value")
    owner = t300.T300Coordinator(hass, entry, unit)
    with pytest.raises(UpdateFailed):
        await owner._async_update_data()
    messages = [
        r
        for r in caplog.records
        if r.name == t300.__name__
        and r.getMessage().startswith("T300 first read failure:")
    ]
    assert len(messages) == 1 and messages[0].exc_info is None
    assert not any(
        word in messages[0].getMessage()
        for word in ["private", "secret", "socket://", "4196"]
    )


def test_tracker_never_promotes_local_refusal_to_original_transport_failure():
    tracker = ReadDiagnostics()
    for _ in range(50):
        tracker.record(
            begin_read(4, 81, 1, "core"),
            LOCAL_REFUSAL,
            error=OSError("secret"),
            code="port_not_open",
        )
    snapshot = tracker.snapshot()
    assert snapshot["first_failure"] is None and snapshot["last_failure"] is None
    assert snapshot["local_refusal_count"] == 50
    assert len(json.dumps(snapshot)) < 2000
