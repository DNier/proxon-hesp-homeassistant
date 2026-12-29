"""One HESP TCP stream with local delivery timing for the P2 controls."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from select import select

from .decoder import Decoder, Reading


class NoSupportedData(Exception):
    """TCP works but the supported checksum-verified HESP subset was not seen."""


def socket_input_pending(writer: asyncio.StreamWriter) -> bool:
    """Data or EOF can precede the asyncio reader callback. Never consume it."""
    try:
        sock = writer.get_extra_info("socket")
        if sock is None:
            return True
        readable, _, errors = select([sock], [], [sock], 0)
        return bool(readable or errors)
    except AttributeError, OSError, TypeError, ValueError, OverflowError:
        # A local descriptor failure cannot establish a quiet input.
        return True


@dataclass(frozen=True, slots=True)
class ReadBatch:
    """Diagnostic context only for reads without one unique delivery.

    An incomplete drain is deliberately opaque, including its final part.
    No individual packet time can be reconstructed from these bounds.
    """

    callbacks: int | None = None
    first: float | None = None
    last: float | None = None


_PARTIAL = ReadBatch()


class ReceiptReader(asyncio.StreamReader):
    """Time the HA transport callback before it wakes the single reader.

    Track lengths, callback count and outer times only. A partial drain or
    multiple callbacks invalidate timing until the backlog is fully drained.
    Every byte still reaches the decoder and both capture paths.
    """

    def __init__(self) -> None:
        super().__init__()
        self._queued_size = 0
        self._callbacks = 0
        self._first = self._last = 0.0
        self._partial = False
        self.batch: ReadBatch | None = None
        self.received_at: float | None = None
        # A lower bound for cache expiry only. It cannot date individual
        # replies or authorize a transmission in a merged or partial read.
        self.oldest_received_at: float | None = None
        self.on_delivery: Callable[[float], None] | None = None

    @property
    def has_pending_data(self) -> bool:
        """A transport callback has supplied bytes the decoder has not seen."""
        return self._queued_size > 0

    def feed_data(self, data: bytes) -> None:
        if data:
            self._last = time.monotonic()
            if not self._queued_size:
                self._first = self._last
            self._callbacks += 1
            self._queued_size += len(data)
            if self.on_delivery is not None:
                self.on_delivery(self._last)
        super().feed_data(data)

    async def read(self, n: int = -1) -> bytes:
        # This stream has a single bounded consumer, never read-until-EOF.
        if n < 0:
            raise ValueError("A bounded HESP read is required")
        data = await super().read(n)
        self._queued_size -= len(data)
        self.received_at = self.batch = None
        self.oldest_received_at = self._first if data else None
        if data:
            if self._partial or self._queued_size:
                self.batch = _PARTIAL
            elif self._callbacks == 1:
                self.received_at = self._first
            else:
                self.batch = ReadBatch(self._callbacks, self._first, self._last)
            self._partial = bool(self._queued_size)
            if not self._partial:
                self._callbacks = 0
        return data


async def open_stream(host: str, port: int):
    """Use asyncio's stream protocol with a timestamped reader."""
    loop = asyncio.get_running_loop()
    reader = ReceiptReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    transport, _ = await loop.create_connection(lambda: protocol, host, port)
    return reader, asyncio.StreamWriter(transport, protocol, reader, loop)


@asynccontextmanager
async def open_receiver(host: str, port: int, on_writer: Callable | None = None):
    """Close the stream on cancellation, setup failure, EOF and normal exit."""
    async with asyncio.timeout(5):
        reader, writer = await open_stream(host, port)
    try:
        if on_writer is not None:
            on_writer(writer)
        yield reader
    finally:
        if on_writer is not None:
            on_writer(None)
        writer.close()
        with suppress(OSError, TimeoutError):
            async with asyncio.timeout(2):
                await writer.wait_closed()


async def receive(
    reader: asyncio.StreamReader,
    decoder: Decoder,
    timeout: float = 30,
    on_data: Callable[[bytes, float | None], None] | None = None,
    *,
    include_rejected: bool = False,
    on_processed: Callable[[float], None] | None = None,
) -> AsyncIterator[list[Reading]]:
    """Keep the deadline tied to regular readings, including for observer updates."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise NoSupportedData
        try:
            async with asyncio.timeout(remaining):
                data = await reader.read(4096)
        except TimeoutError as err:
            raise NoSupportedData from err
        # A buffered read or a delayed event loop can beat an overdue timer.
        # Do not let either one renew the deadline or advance a command.
        if loop.time() >= deadline:
            raise NoSupportedData
        if not data:
            raise ConnectionError("Gateway closed the connection")
        if on_processed is not None:
            received = loop.time()
        if on_data is not None:
            on_data(
                data, reader.received_at if isinstance(reader, ReceiptReader) else None
            )
        rejected_before = decoder.stats.value_rejected
        boost_before = decoder.stats.bde_boost_replies
        duration_before = decoder.stats.bde_duration_replies
        target_before = decoder.stats.bde_target_replies
        fan_before = decoder.stats.bde_fan_replies
        mode_before = decoder.stats.bde_mode_replies
        cooling_before = (
            decoder.stats.bde_cooling_replies + decoder.stats.bde_cooling_reports
        )
        readings = decoder.feed(data)
        if readings:
            deadline = loop.time() + timeout
            yield readings
        elif include_rejected and (
            decoder.rejected_candidate
            or decoder.stats.value_rejected > rejected_before
            or decoder.stats.bde_boost_replies > boost_before
            or decoder.stats.bde_duration_replies > duration_before
            or decoder.stats.bde_target_replies > target_before
            or decoder.stats.bde_fan_replies > fan_before
            or decoder.stats.bde_mode_replies > mode_before
            or decoder.stats.bde_cooling_replies + decoder.stats.bde_cooling_reports
            > cooling_before
        ):
            # A direct reply or rejection may change the panel comparison.
            # It cannot refresh telemetry or defer a reconnect.
            yield readings
        if on_processed is not None:
            # Runs after the consumer resumes, including synchronous HA
            # listeners. The next reader wait is outside this measurement.
            on_processed(loop.time() - received)


async def probe(host: str, port: int, timeout: float = 20) -> None:
    """Validate passive reception without persisting any measurements."""
    async with open_receiver(host, port) as reader:
        async for _readings in receive(reader, Decoder(), timeout):
            return
