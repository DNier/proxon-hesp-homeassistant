"""HESP preserves bytes, but gives only a unique delivery a timestamp."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from custom_components.proxon_hesp.hesp import transport
from custom_components.proxon_hesp.hesp.decoder import Decoder
from custom_components.proxon_hesp.hesp.transport import (
    NoSupportedData,
    ReceiptReader,
    open_stream,
    receive,
)


async def test_stream_protocol_marks_delivery_before_reader_wakes(monkeypatch, frames):
    loop = asyncio.get_running_loop()
    now = 100.0
    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: now))
    stream = Mock(spec=asyncio.Transport)
    stream.get_extra_info.return_value = None
    protocols = []

    async def connect(factory, host, port):
        assert (host, port) == ("panel.test", 4196)
        protocol = factory()
        protocols.append(protocol)
        protocol.connection_made(stream)
        return stream, protocol

    monkeypatch.setattr(loop, "create_connection", connect)
    reader, writer = await open_stream("panel.test", 4196)
    try:
        task = asyncio.create_task(reader.read(4096))
        await asyncio.sleep(0)
        protocols[0].data_received(frames["0xe1"])
        now += 0.02
        assert await task == frames["0xe1"]
        assert reader.received_at == 100
        assert not stream.write.called
    finally:
        writer.close()
        protocols[0].connection_lost(None)
        await writer.wait_closed()
    stream.close.assert_called_once()


async def test_split_callbacks_keep_telemetry_and_cannot_claim_a_slot(frames):
    data = frames["0xe1"]
    reader = ReceiptReader()
    reader.feed_data(data[:4])
    reader.feed_data(data[4:])
    observations = []
    consumer = receive(
        reader, Decoder(), on_data=lambda b, at: observations.append((b, at))
    )
    assert (await anext(consumer))[0].value == 3
    assert observations == [(data, None)]
    reader.feed_data(data * 2)
    assert (await anext(consumer))[0].value == 3
    assert observations[-1][0] == data * 2
    assert observations[-1][1] is not None
    await consumer.aclose()


async def test_partial_read_has_no_time_until_backlog_fully_drained():
    reader = ReceiptReader()
    reader.feed_data(b"a" * 4097)
    assert await reader.read(4096) == b"a" * 4096
    assert reader.received_at is None
    reader.feed_data(b"bc")
    assert await reader.read(4096) == b"abc"
    assert reader.received_at is None
    reader.feed_data(b"next")
    assert await reader.read(4096) == b"next"
    assert reader.received_at is not None
    reader.feed_eof()
    assert await reader.read(4096) == b""
    assert reader.received_at is None


async def test_late_receiver_may_not_renew_a_missed_deadline(frames):
    loop = asyncio.get_running_loop()
    now = loop.time()
    reader = ReceiptReader()
    seen = Mock()
    consumer = receive(reader, Decoder(), timeout=1, on_data=seen)
    with patch.object(loop, "time", lambda: now):
        task = asyncio.create_task(anext(consumer))
        await asyncio.sleep(0)
        now += 1
        # The reader is ready before the delayed timeout callback runs.
        reader.feed_data(frames["0xe1"])
        with pytest.raises(NoSupportedData):
            await task
    seen.assert_not_called()
