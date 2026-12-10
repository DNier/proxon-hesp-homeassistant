"""Reference transport uses an exact read allowlist and never retries or writes."""

import asyncio

import pytest

from custom_components.proxon_hesp import t300_strict_port as strict
from tools.check_t300_reference_transport import peer_scope, run_checks


def config(peer):
    return strict.StrictPortConfig(
        "127.0.0.1",
        peer.port,
        20,
        timeout_seconds=0.25,
        message_spacing_seconds=0,
    )


async def test_real_reference_block_frames_validation_and_single_owner(socket_enabled):
    result = await run_checks(strict)
    assert len(result) == 9
    for name in ("normal", "fragmented"):
        assert len(result[name]["requests"]) == 15
        assert sum(row["count"] for row in result[name]["requests"]) == 45
    for name, row in result.items():
        assert row["connections"] == row["peak_connections"] == 1
        assert all(request["function"] in (3, 4) for request in row["requests"])
        proof = row["runtime_proof"]
        assert proof["reference_read_only"] is True
        assert proof["writes_allowed"] is False
        assert proof["reconnect_allowed"] is False
        assert proof["firmware_request_limit"] == 1
        assert proof["reference_ranges"] == [
            list(item) for item in strict.REFERENCE_RANGES
        ]
        if name not in {"normal", "fragmented"}:
            assert len(row["requests"]) == 2
    assert result["busy"]["error_code"] == "device_busy"
    assert result["silent"]["error_code"] == "timeout"


async def test_reference_rejects_all_extra_requests_and_firmware_repetition(
    socket_enabled,
):
    async with peer_scope() as peer:
        port = strict.T300StrictPort(config(peer), reference_read_only=True)
        try:
            await port.start()
            assert port.reference_read_only is True
            assert port.single_frame_writes_verified is False
            before = len(peer.requests)
            for function, address, count in [
                (3, 0, 1),
                (3, 39, 1),
                (4, 13, 1),
                (4, 11, 5),
                (4, 82, 1),
            ]:
                read = (
                    port.read_input_registers
                    if function == 4
                    else port.read_holding_registers
                )
                with pytest.raises(
                    strict.StrictPortError, match="reference_read_not_allowed"
                ):
                    await read(address, count)
            for operation in (
                port.reconnect,
                port.reconnect_for_read,
                lambda: port.write_register_once(0, 450),
            ):
                with pytest.raises(strict.StrictPortError, match="reference_read_only"):
                    await operation()
            assert len(peer.requests) == before == 0
            assert await port.read_input_registers(81, 1) == [38]
            with pytest.raises(
                strict.StrictPortError, match="reference_firmware_already_read"
            ):
                await port.read_input_registers(81, 1)
            assert len(peer.requests) == 1 and port.connected
        finally:
            await port.close()


async def test_queued_firmware_requests_cannot_issue_second_frame(socket_enabled):
    async with peer_scope() as peer:
        port = strict.T300StrictPort(config(peer), reference_read_only=True)
        try:
            await port.start()
            result = await asyncio.gather(
                port.read_input_registers(81, 1),
                port.read_input_registers(81, 1),
                return_exceptions=True,
            )
            assert result[0] == [38]
            assert isinstance(result[1], strict.StrictPortError)
            assert len(peer.requests) == 1
        finally:
            await port.close()


async def test_reference_cancel_closes_without_retry(socket_enabled):
    async with peer_scope("hold") as peer:
        port = strict.T300StrictPort(config(peer), reference_read_only=True)
        try:
            await port.start()
            await port.read_input_registers(81, 1)
            peer.seen.clear()
            reading = asyncio.create_task(port.read_holding_registers(0, 4))
            await asyncio.wait_for(peer.seen.wait(), 2)
            reading.cancel()
            with pytest.raises(asyncio.CancelledError):
                await reading
            assert not port.connected
            # The synthetic responder must leave its deliberate hold before
            # it can observe the already completed client disconnect.
            peer.release.set()
            await asyncio.wait_for(peer.disconnected.wait(), 2)
            assert port.state == "failed" and len(peer.requests) == 2
            with pytest.raises(strict.StrictPortError, match="reference_read_only"):
                await port.reconnect_for_read()
            assert peer.connections == 1
        finally:
            await port.close()


async def test_standard_transport_still_rejects_multiword_reads_locally(socket_enabled):
    async with peer_scope() as peer:
        port = strict.T300StrictPort(config(peer))
        try:
            await port.start()
            assert (
                port.reference_read_only is False and port.single_frame_writes_verified
            )
            with pytest.raises(ValueError, match="invalid_count"):
                await port.read_holding_registers(0, 4)
            assert peer.requests == []
        finally:
            await port.close()


@pytest.mark.parametrize("value", [None, 0, 1, "true", [], {}])
def test_reference_selection_is_explicit_boolean(value):
    with pytest.raises(ValueError, match="invalid_reference_read_only"):
        strict.T300StrictPort(
            strict.StrictPortConfig("127.0.0.1", 12345, 20), reference_read_only=value
        )


@pytest.mark.parametrize(
    "response",
    [
        [100],
        [100, 101, 102, True],
        [100, 101, 102, -1],
        [100, 101, 102, 65536],
        (100, 101, 102, 103),
    ],
)
async def test_reference_rejects_malformed_decoded_word_lists(socket_enabled, response):
    async with peer_scope() as peer:
        port = strict.T300StrictPort(config(peer), reference_read_only=True)
        try:
            await port.start()

            async def invalid_response(address, count):
                return response

            port._client.read_holding_registers = invalid_response
            with pytest.raises(
                strict.StrictPortError, match="invalid_register_response"
            ):
                await port.read_holding_registers(0, 4)
            assert port.state == "failed"
        finally:
            await port.close()


async def test_reference_reopens_only_a_link_it_invalidated(socket_enabled):
    async with peer_scope("silent") as peer:
        port = strict.T300StrictPort(config(peer), reference_read_only=True)
        try:
            await port.start()
            assert await port.read_input_registers(81, 1) == [38]
            with pytest.raises(strict.StrictPortTimeoutError):
                await port.read_holding_registers(0, 4)
            assert port.state == "failed" and not port.connected
            # The failed request is never repeated by the reopen itself.
            requests = len(peer.requests)
            peer.mode = "normal"
            await port.reopen_after_failed_cycle(lambda: True)
            assert port.connected and peer.connections == 2
            assert len(peer.requests) == requests
            # A new connection allows one more firmware check, not two.
            assert await port.read_input_registers(81, 1) == [38]
            with pytest.raises(
                strict.StrictPortError, match="reference_firmware_already_read"
            ):
                await port.read_input_registers(81, 1)
            assert await port.read_holding_registers(0, 4) == [3000, 3001, 3002, 3003]
            proof = port.runtime_proof
            assert proof["reopen_after_failed_cycle"] is True
            assert proof["firmware_request_limit_scope"] == "per_connection"
        finally:
            await port.close()
        with pytest.raises(strict.StrictPortError, match="read_reconnect_not_allowed"):
            await port.reopen_after_failed_cycle(lambda: True)
        assert peer.connections == 2


async def test_reopen_refuses_open_links_stale_owners_and_standard_ports(
    socket_enabled,
):
    async with peer_scope() as peer:
        port = strict.T300StrictPort(config(peer), reference_read_only=True)
        standard = strict.T300StrictPort(config(peer))
        try:
            await port.start()
            with pytest.raises(
                strict.StrictPortError, match="read_reconnect_not_allowed"
            ):
                await port.reopen_after_failed_cycle(lambda: True)
            with pytest.raises(
                strict.StrictPortError, match="reference_reopen_not_allowed"
            ):
                await standard.reopen_after_failed_cycle(lambda: True)
            assert peer.connections == 1 and peer.requests == []
        finally:
            await port.close()
            await standard.close()
