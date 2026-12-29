"""Use the real receiver lifecycle and in-memory streams, including a slow close."""

import asyncio
from unittest.mock import AsyncMock, Mock

from custom_components.proxon_hesp.bde_controls import bde_current_value
from custom_components.proxon_hesp.hesp import transport
from tests.test_bde_control_entities import ALL, REF, create_entry, ids
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import COMFORT, ECO3, reply


async def test_eof_withdraws_panel_before_writer_finishes_closing(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    closing = asyncio.Event()
    release = asyncio.Event()
    resumed = asyncio.Event()
    first, second = transport.ReceiptReader(), transport.ReceiptReader()
    old, new = Mock(), Mock()
    for writer in (old, new):
        writer.is_closing.return_value = False
        writer.transport.get_write_buffer_size.return_value = 0

    async def hold_close():
        closing.set()
        await release.wait()

    old.wait_closed = hold_close
    new.wait_closed = AsyncMock()
    streams = iter(((first, old), (second, new)))

    async def open_stream(host, port):
        reader, writer = next(streams)
        if reader is first:
            reader.feed_data(b"".join(cycle(ECO3)))
        else:
            resumed.set()
        return reader, writer

    monkeypatch.setattr(transport, "open_stream", open_stream)
    monkeypatch.setattr(transport, "select", Mock(return_value=([], [], [])))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    mode = ids(hass)["mode"]
    try:
        rt.capture.start()
        packet = reply(0x191, 2) + reply(0x195, 30)
        first.feed_data(packet)
        await asyncio.sleep(0)
        assert hass.states.is_state(mode, "eco_winter")
        assert rt.diagnostics()["bde_mode_readback"]["mode"] == "eco_winter"
        assert rt.boost_status()["preset_readback_minutes"] == 30
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": mode, "option": "eco_winter"},
            blocking=True,
        )
        assert rt._bde_session.command_status() == ("unchanged", "mode")

        first.feed_eof()
        await asyncio.wait_for(closing.wait(), 1)
        assert rt.writer is None and not rt.connected
        assert rt._bde_session.already_current is None
        assert hass.states.is_state(mode, "unavailable")
        assert bde_current_value(rt, "mode") is None
        assert rt.diagnostics()["bde_mode_readback"] is None
        assert rt.boost_status() is None
        assert rt.capture.reason == "disconnected"
        assert [chunk["hex"] for chunk in rt.capture.chunks] == [packet.hex()]

        release.set()
        await asyncio.wait_for(resumed.wait(), 3)
        assert rt.connected and rt.writer is new
        assert hass.states.is_state(mode, "unavailable")
        assert not rt.values
        second.feed_data(b"".join(cycle(COMFORT)))
        await asyncio.sleep(0)
        assert hass.states.is_state(mode, "comfort")
        assert rt._bde_session.command_status() == ("idle", None)
        assert rt.diagnostics()["bde_mode_readback"] is None
        assert "preset_readback_minutes" not in rt.boost_status()
        assert [chunk["hex"] for chunk in rt.capture.chunks] == [packet.hex()]
    finally:
        release.set()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        for writer in (old, new):
            writer.write.assert_not_called()
            writer.writelines.assert_not_called()
