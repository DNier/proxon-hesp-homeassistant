"""Reference transport validation and lifecycle faults stop without further I/O."""

from unittest.mock import AsyncMock

import pytest
from tmodbus.exceptions import InvalidResponseError

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp import t300_strict_port as strict
from custom_components.proxon_hesp.const import CONF_T300_REFERENCE_STOPPED
from tests.test_t300_reference import reference  # noqa: F401


class FailingSDKClient:
    """An in-memory SDK boundary; it never creates or connects a socket."""

    def __init__(self, error, *, disconnect_failures=0):
        self.error = error
        self.disconnect_failures = disconnect_failures
        self.connected = True
        self.reads = []
        self.disconnect_calls = 0

    async def read_holding_registers(self, address, count):
        self.reads.append((3, address, count))
        raise self.error

    async def read_input_registers(self, address, count):
        self.reads.append((4, address, count))
        raise self.error

    async def disconnect(self):
        self.disconnect_calls += 1
        if self.disconnect_failures:
            self.disconnect_failures -= 1
            raise OSError("synthetic disconnect failure")
        self.connected = False


@pytest.fixture
async def strict_fault(reference, monkeypatch):  # noqa: F811
    """Exercise the real port's mapping and cleanup after a successful poll."""
    entry, owner, _unit = reference
    await owner.async_refresh()
    assert owner.last_update_success
    ports = []

    def bind(error, *, disconnect_failures=0, callback=None):
        port = strict.T300StrictPort(
            strict.StrictPortConfig("synthetic.invalid", 4196, 20),
            reference_read_only=True,
            on_state_change=callback,
        )
        client = FailingSDKClient(error, disconnect_failures=disconnect_failures)
        # Inject an already-open in-memory SDK client, not a network transport.
        port._client = client
        port._state = "open"
        port._claim()
        close = AsyncMock(wraps=port.disconnect)
        reopen = AsyncMock(side_effect=AssertionError("unexpected reference reopen"))
        monkeypatch.setattr(port, "disconnect", close)
        monkeypatch.setattr(port, "reopen_after_failed_cycle", reopen)
        owner.unit = port
        ports.append((port, client))
        return port, client, close, reopen

    try:
        yield entry, owner, bind
    finally:
        for port, client in ports:
            client.disconnect_failures = 0
            await port.close()


async def assert_stopped_without_more_io(entry, owner, original, client, close, reopen):
    """Check the durable stop as well as forced refreshes after cleanup."""
    assert not owner.last_update_success
    assert owner.reference_stopped
    assert entry.options == {**original, CONF_T300_REFERENCE_STOPPED: True}
    assert owner.update_interval is None
    assert owner.read_diagnostics["reference"]["saved_stop"] is True
    assert owner.read_diagnostics["reference"]["stop_rule"]["failed_cycles_total"] == 0
    assert close.await_count == 1
    reads = list(client.reads)
    closes = client.disconnect_calls
    for _ in range(3):
        await owner.async_refresh()
    assert client.reads == reads
    assert client.disconnect_calls == closes
    assert close.await_count == 1
    reopen.assert_not_awaited()


async def test_mapped_invalid_protocol_response_latches_before_another_poll(
    strict_fault,
):
    entry, owner, bind = strict_fault
    original = dict(entry.options)
    port, client, close, reopen = bind(
        InvalidResponseError("synthetic malformed reply", response_bytes=b"\x00")
    )
    await owner.async_refresh()
    assert client.reads == [(3, 0, 4)]
    assert port.state == "closed" and client.connected is False
    assert owner.read_diagnostics["poll_reads"]["first_failure"]["error_code"] == (
        "invalid_response"
    )
    failure = owner.read_diagnostics["reference"]["first_failure"]
    assert failure["code"] == "invalid_response"
    assert failure["transport_cleanup_failed"] is False
    assert failure["transport_callback_failed"] is False
    await assert_stopped_without_more_io(entry, owner, original, client, close, reopen)


async def test_timeout_with_failed_disconnect_latches_and_finishes_cleanup(
    strict_fault,
):
    entry, owner, bind = strict_fault
    original = dict(entry.options)
    port, client, close, reopen = bind(TimeoutError(), disconnect_failures=1)
    await owner.acquisition.start(3600, [])
    await owner.async_refresh()
    # The port's first disconnect failed; the coordinator must finish closing
    # immediately rather than wait for another scheduled cycle to refuse reopen.
    assert port.cleanup_failed
    assert client.disconnect_calls == 2
    assert port.state == "closed" and client.connected is False
    assert not owner.acquisition.recording
    assert owner.acquisition.summary()["stop_reason"] == "reference_error"
    records = owner.acquisition.recorder.export()["records"]
    assert len(records) == 1 and records[0]["words"] is None
    diagnostics = owner.read_diagnostics
    assert diagnostics["poll_reads"]["first_failure"]["error_code"] == "timeout"
    assert diagnostics["transport"]["first_failure"]["error_code"] == "timeout"
    assert diagnostics["reference"]["cleanup_failed"] is True
    failure = diagnostics["reference"]["first_failure"]
    assert failure["code"] == "timeout"
    assert failure["transport_cleanup_failed"] is True
    assert failure["transport_callback_failed"] is False
    await assert_stopped_without_more_io(entry, owner, original, client, close, reopen)


async def test_failed_final_close_preserves_stop_and_original_timeout(strict_fault):
    entry, owner, bind = strict_fault
    original = dict(entry.options)
    port, client, close, reopen = bind(TimeoutError(), disconnect_failures=2)
    await owner.acquisition.start(3600, [])
    await owner.async_refresh()
    # Even a second cleanup failure must leave the durable stop and forbid I/O.
    assert port.cleanup_failed and client.connected
    assert client.disconnect_calls == 2 and port.state == "failed"
    assert not owner.acquisition.recording
    assert owner.acquisition.summary()["stop_reason"] == "reference_error"
    diagnostics = owner.read_diagnostics
    assert diagnostics["reference"]["cleanup_failed"] is True
    assert diagnostics["reference"]["first_failure"]["code"] == "timeout"
    assert diagnostics["reference"]["first_failure"]["transport_cleanup_failed"]
    assert diagnostics["poll_reads"]["first_failure"]["error_code"] == "timeout"
    await assert_stopped_without_more_io(entry, owner, original, client, close, reopen)


async def test_callback_fault_during_timeout_latches_immediately(strict_fault):
    entry, owner, bind = strict_fault
    original = dict(entry.options)

    def failed_callback(state):
        if state == "failed":
            raise RuntimeError("synthetic state callback failure")

    port, client, close, reopen = bind(TimeoutError(), callback=failed_callback)
    await owner.async_refresh()
    assert port.callback_failed
    assert port.state == "closed" and client.connected is False
    assert owner.read_diagnostics["poll_reads"]["first_failure"]["error_code"] == (
        "timeout"
    )
    failure = owner.read_diagnostics["reference"]["first_failure"]
    assert failure["code"] == "timeout"
    assert failure["transport_cleanup_failed"] is False
    assert failure["transport_callback_failed"] is True
    await assert_stopped_without_more_io(entry, owner, original, client, close, reopen)


async def test_callback_fault_is_fatal_even_for_local_lifecycle_refusal(
    strict_fault, monkeypatch
):
    entry, owner, bind = strict_fault
    original = dict(entry.options)

    def failed_callback(_state):
        raise RuntimeError("synthetic state callback failure")

    port, client, close, reopen = bind(TimeoutError(), callback=failed_callback)
    port._state_changed("opening")
    port._state_changed("open")
    assert port.callback_failed and port.connected
    monkeypatch.setattr(
        owner,
        "_poll",
        AsyncMock(side_effect=t300._ReadingNotAllowed("entry_unloading")),
    )
    await owner.async_refresh()
    assert client.reads == []
    assert port.state == "closed" and client.connected is False
    failure = owner.read_diagnostics["reference"]["first_failure"]
    assert failure["transport_cleanup_failed"] is False
    assert failure["transport_callback_failed"] is True
    await assert_stopped_without_more_io(entry, owner, original, client, close, reopen)
