"""Raw status bits never claim actuator semantics or freshness."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.const import (
    CONF_EVENT_CAPTURE,
    DOMAIN,
    PROFILE,
    STALE_SECONDS,
)
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT
from tests.test_operating_telemetry import HEATING, STOPPED
from tests.test_raw_observations import SOURCES, source_frame


async def test_experimental_bits_raw_context_expiry_and_disconnect(hass, frames):
    reader = asyncio.StreamReader()
    reader.feed_data(frames["0xe1"])

    @asynccontextmanager
    async def receiver(*args):
        yield reader

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        unique_id="bits",
        data={"host": "example.test", "port": 4196, "profile": PROFILE},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    ids = {
        b: registry.async_get_or_create(
            "binary_sensor",
            DOMAIN,
            f"bits_experimental_0208_bit_{b}",
            config_entry=entry,
            disabled_by=None,
        ).entity_id
        for b in (8, 9, 28)
    }
    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert all(hass.states.get(i).state == "unavailable" for i in ids.values())
        # Recorded transition with no allowlisted fan-level interpretation.
        raw = bytes.fromhex("22400008020000081a130090c492")
        reader.feed_data(raw)
        await hass.async_block_till_done()
        for i in ids.values():
            state = hass.states.get(i)
            assert state.state == "on"
            assert state.attributes["payload_hex"] == "1a130090"
            assert state.attributes["status_word_hex"] == "9000131A"
            assert state.attributes["interpretation"] == "unconfirmed"
            assert state.attributes["last_valid_update"]
            assert "device_class" not in state.attributes
        runtime = entry.runtime_data
        assert runtime.get("controller_fan_level") is None
        previous = runtime.values["experimental_status_0208"]
        reader.feed_data(raw[:-1] + bytes([raw[-1] ^ 1]))
        await hass.async_block_till_done()
        assert runtime.values["experimental_status_0208"] == previous
        runtime.values["experimental_status_0208"] = (previous[0], previous[1] - 31)
        runtime._notify()
        for i in ids.values():
            assert hass.states.get(i).state == "unavailable"
            assert hass.states.get(i).attributes.get("payload_hex") is None
        reader.feed_data(bytes.fromhex("22400008020000081a100080b2dc"))
        await hass.async_block_till_done()
        assert all(hass.states.get(i).state == "off" for i in ids.values())
        reader.feed_eof()
        await hass.async_block_till_done()
        assert all(hass.states.get(i).state == "unavailable" for i in ids.values())
        assert runtime.diagnostics()["application_bytes_sent"] == 0
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_bit_28_event_is_independent_of_disabled_raw_entities(hass, frames):
    reader = asyncio.StreamReader()
    reader.feed_data(frames["0xe1"])

    @asynccontextmanager
    async def receiver(*args):
        yield reader

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Panel",
        unique_id="panel",
        data={"host": "example.test", "port": 4196, "profile": PROFILE},
        options={CONF_EVENT_CAPTURE: True},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        assert await hass.config_entries.async_setup(entry.entry_id)
        try:
            await hass.async_block_till_done()
            for bit in (8, 9, 28):
                unique = f"panel_experimental_0208_bit_{bit}"
                entity_id = registry.async_get_entity_id(
                    "binary_sensor", DOMAIN, unique
                )
                row = registry.async_get(entity_id)
                assert row.entity_category == EntityCategory.DIAGNOSTIC
                assert row.disabled_by == er.RegistryEntryDisabler.INTEGRATION
                assert row.original_name == f"Raw 0x0208 · bit {bit}"
                assert hass.states.get(entity_id) is None
            capture = entry.runtime_data.event_capture

            def feed(word):
                reader.feed_data(source_frame(SOURCES["raw_0208"], word))

            # Establish the initial bit, then change bits 8 and 9 alone.
            for word in ("1a100080", "1a110080", "1a130080"):
                feed(word)
                await hass.async_block_till_done()
            assert capture.status == "waiting"
            for word in ("1a130090", "1a130090", "1a130080"):
                feed(word)
                await hass.async_block_till_done()
            assert [(e["type"], e["active"]) for e in capture.events] == [
                ("status_0208_bit_28_changed", True),
                ("status_0208_bit_28_changed", False),
            ]
            assert entry.runtime_data.application_bytes_sent == 0
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("low", "high", "marker"),
    [
        (
            source_frame(SOURCES["raw_0208"], "1a130080"),
            source_frame(SOURCES["raw_0208"], "1a130090"),
            "status_0208_bit_28_changed",
        ),
        (
            source_frame(SOURCES["raw_118007_0191"], "0000"),
            source_frame(SOURCES["raw_118007_0191"], "0200"),
            "raw_bit_changed",
        ),
        (STOPPED, HEATING, "compressor_stopped"),
    ],
    ids=["bit-28", "raw-bit", "compressor"],
)
@pytest.mark.parametrize("delay", [0, 5])
async def test_event_baseline_ages_from_first_byte(
    hass, monkeypatch, low, high, marker, delay
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        events = session.runtime.event_capture
        events.configure(True)
        deadline = 101 + STALE_SECONDS
        await receive(101, low[:-1])
        if delay:
            await receive(deadline - delay, low[-1:])
            await receive(deadline, high)
        else:
            # One read finishes an expired fragment and contains a fresh value
            # of the same key. The fresh sample must not redate the old one.
            await receive(deadline, low[-1:] + high)
        assert events.status == "waiting"
        await receive(deadline + 1, low)
        assert [event["type"] for event in events.events] == [marker]
        assert b"".join(bytes.fromhex(c["hex"]) for c in events.export()["chunks"]) == (
            low + high + low
        )
        writer.write.assert_not_called()


async def test_bit_28_reload_does_not_cross_devices_or_reuse_a_baseline(hass, frames):
    streams = {}

    @asynccontextmanager
    async def receiver(host, *_):
        reader = asyncio.StreamReader()
        streams[host] = reader
        reader.feed_data(frames["0xe1"])
        yield reader

    entries = [
        MockConfigEntry(
            domain=DOMAIN,
            unique_id=name,
            data={"host": name, "port": 4196, "profile": PROFILE},
            options={CONF_EVENT_CAPTURE: True},
        )
        for name in ("first.test", "second.test")
    ]
    first, second = entries
    first.add_to_hass(hass)
    active_bit = (
        er.async_get(hass)
        .async_get_or_create(
            "binary_sensor",
            DOMAIN,
            "first.test_experimental_0208_bit_28",
            config_entry=first,
            disabled_by=None,
        )
        .entity_id
    )
    low = source_frame(SOURCES["raw_0208"], "1a130080")
    high = source_frame(SOURCES["raw_0208"], "1a130090")
    with patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver):
        assert await hass.config_entries.async_setup(first.entry_id)
        second.add_to_hass(hass)
        assert await hass.config_entries.async_setup(second.entry_id)
        try:
            streams["first.test"].feed_data(low + high)
            streams["second.test"].feed_data(high)
            await hass.async_block_till_done()
            assert hass.states.get(active_bit).state == "on"
            previous = first.runtime_data.event_capture.export()
            assert [e["active"] for e in previous["events"]] == [True]
            other = second.runtime_data.event_capture
            assert other.status == "waiting"

            assert await hass.config_entries.async_reload(first.entry_id)
            assert hass.states.get(active_bit).state == "unavailable"
            streams["first.test"].feed_data(low)
            streams["second.test"].feed_data(low)
            await hass.async_block_till_done()
            assert hass.states.get(active_bit).state == "off"
            restored = first.runtime_data.event_capture
            assert restored.status == "ready"
            assert restored.events == previous["events"]
            assert restored.export()["chunks"] == previous["chunks"]
            assert [e["active"] for e in other.events] == [False]

            streams["first.test"].feed_data(high)
            await hass.async_block_till_done()
            assert restored.status == "recording"
            assert [e["active"] for e in restored.events] == [True]
            assert restored.previous_captures[0]["events"] == previous["events"]
            assert [e["active"] for e in other.events] == [False]
            assert all(e.runtime_data.application_bytes_sent == 0 for e in entries)
        finally:
            for entry in entries:
                assert await hass.config_entries.async_unload(entry.entry_id)
