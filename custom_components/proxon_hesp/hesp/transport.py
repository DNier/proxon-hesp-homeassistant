"""TCP reception with an optional writer callback for explicit clock correction."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress

from .decoder import Decoder, Reading


class NoSupportedData(Exception):
    """TCP works but the supported checksum-verified HESP subset was not seen."""


@asynccontextmanager
async def open_receiver(host: str, port: int, on_writer: Callable | None = None):
    """Close the stream on cancellation, setup failure, EOF and normal exit."""
    async with asyncio.timeout(5):
        reader, writer = await asyncio.open_connection(host, port)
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
    on_data: Callable[[bytes], None] | None = None,
    *,
    include_rejected: bool = False,
) -> AsyncIterator[list[Reading]]:
    """Require supported readings and optionally yield rejected-only batches."""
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
        if not data:
            raise ConnectionError("Gateway closed the connection")
        if on_data is not None:
            on_data(data)
        rejected_before = decoder.stats.value_rejected
        readings = decoder.feed(data)
        if readings:
            deadline = loop.time() + timeout
            yield readings
        elif include_rejected and decoder.stats.value_rejected > rejected_before:
            yield readings


async def probe(host: str, port: int, timeout: float = 20) -> None:
    """Validate passive reception without persisting any measurements."""
    async with open_receiver(host, port) as reader:
        async for _readings in receive(reader, Decoder(), timeout):
            return
