"""HA entry lifecycle with real recording controls and an in-memory receiver."""

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.proxon_hesp.const import CONF_EVENT_CAPTURE, DOMAIN
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.p2_capture_retention import stored_captures
from tests.test_bde_control_entities import GRANTS, REF, create_entry, edit
from tests.test_capture_diagnostics import diagnostic_setup as diagnostic_setup
from tests.test_capture_diagnostics import press
from tests.test_endpoint_ownership import configure
from tests.test_operating_telemetry import HEATING, STOPPED


async def options(hass, entry, *, enabled=True, duration=120):
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(
        form["flow_id"],
        {REF: True, "capture_duration": duration, CONF_EVENT_CAPTURE: enabled},
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()


async def mark(hass, entry):
    return await hass.services.async_call(
        DOMAIN,
        "mark_observation",
        {"config_entry_id": entry.entry_id, "label": "BDE", "observation": "Komfort"},
        blocking=True,
        return_response=True,
    )


@pytest.fixture
async def windows(hass, diagnostic_setup):
    """One marked recording plus one completed and one ongoing automatic event."""
    entry, streams, ids = diagnostic_setup
    await options(hass, entry)
    await press(hass, ids, "start")
    reader = streams[0][0]
    reader.feed_data(STOPPED + HEATING)
    await hass.async_block_till_done()
    events = entry.runtime_data.event_capture
    assert events.events[0]["type"] == "compressor_started"
    events.capture.stop("duration_limit")
    marker = await mark(hass, entry)
    reader.feed_data(STOPPED)
    await hass.async_block_till_done()
    assert events.events[0]["type"] == "compressor_stopped"
    assert len(events.previous_captures) == 1
    assert entry.runtime_data.capture.observations == [marker]
    assert len(streams) == 1
    return diagnostic_setup


async def test_controls_duration_and_rename_preserve_live_timers(hass, windows):
    entry, streams, ids = windows
    runtime = entry.runtime_data
    manual, automatic = runtime.capture, runtime.event_capture
    timers = manual.timer, automatic.capture.timer
    before = manual.export(), automatic.export()
    ring = list(automatic.ring)
    await edit(hass, entry, {GRANTS["boost"]: True})
    assert runtime.bde_permissions == {"boost"}
    await edit(hass, entry, {GRANTS["boost"]: False})
    assert not runtime.bde_permissions
    await options(hass, entry, duration=600)
    with patch("custom_components.proxon_hesp.config_flow.probe") as probe:
        renamed = await configure(hass, {**entry.data, "name": "New title"}, entry)
        assert renamed["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        probe.assert_not_called()
    assert entry.runtime_data is runtime and len(streams) == 1
    assert manual.duration == 600 and manual.recording_duration == 120
    assert (manual.timer, automatic.capture.timer) == timers
    assert all(not timer.cancelled() for timer in timers)
    assert manual.chunks == before[0]["chunks"]
    assert manual.observations == before[0]["observations"]
    assert list(automatic.ring) == ring
    assert automatic.events == before[1]["events"]
    assert automatic.capture.chunks == before[1]["chunks"]
    assert automatic.previous_captures == before[1]["previous_captures"]
    await press(hass, ids, "stop")
    await options(hass, entry, enabled=False)
    assert automatic.capture.reason == "disabled"
    assert not automatic.ring and automatic.export()["chunks"] == before[1]["chunks"]


@pytest.mark.parametrize("finished", [False, True])
async def test_enabling_an_entity_preserves_only_the_recorded_windows(
    hass, windows, finished, frames
):
    entry, streams, ids = windows
    old = entry.runtime_data
    if finished:
        await press(hass, ids, "stop")
        old.event_capture.capture.stop("duration_limit")
    manual = old.capture.export()
    events = old.event_capture.export()
    registry = er.async_get(hass)
    entity = ids["compressor_rpm"]
    assert registry.async_get(entity).disabled_by
    registry.async_update_entity(entity, disabled_by=None)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert entry.runtime_data is not old and len(streams) == 2
    assert old.capture.timer is None and old.event_capture.capture.timer is None
    runtime = entry.runtime_data
    assert runtime.capture.reason == ("manual" if finished else "disconnected")
    assert runtime.event_capture.capture.reason == (
        "duration_limit" if finished else "disconnected"
    )
    assert runtime.event_capture.status == "ready"
    assert runtime.capture.timer is None and runtime.event_capture.capture.timer is None
    assert not runtime.event_capture.baseline
    assert hass.states.get(ids["capture_status"]).state == runtime.capture.reason
    assert hass.states.get(ids["event_capture_status"]).state == "ready"
    # No old baseline, no bytes recorded across connections, no old pre-roll.
    streams[-1][0].feed_data(HEATING)
    await hass.async_block_till_done()
    report = await async_get_config_entry_diagnostics(hass, entry)
    for key, before in (("capture", manual), ("event_capture", events)):
        saved = report[key]
        for field in ("started_utc", "observations", "chunks", "bytes"):
            assert saved[field] == before[field]
        assert saved["stopped_utc"]
        if finished:
            assert {k: saved[k] for k in before} == before
    restored = report["event_capture"]
    assert restored["events"] == events["events"]
    assert restored["previous_captures"] == events["previous_captures"]
    assert restored["capture_count"] == 2
    assert [row["hex"] for row in restored["passive_capture"]["chunks"]] == [
        frames["0xe1"].hex(),
        HEATING.hex(),
    ]
    # The new listeners, including the nested automatic timer, own the data.
    await press(hass, ids, "clear")
    assert hass.states.get(ids["capture_status"]).state == "idle"
    streams[-1][0].feed_data(STOPPED)
    await hass.async_block_till_done()
    assert hass.states.get(ids["event_capture_status"]).state == "recording"
    runtime.event_capture.capture.stop("duration_limit")
    assert hass.states.get(ids["event_capture_status"]).state == "ready"


@pytest.mark.parametrize("cancelled", [False, True])
async def test_failed_reload_preserves_recordings_for_the_next_setup(
    hass, windows, cancelled
):
    entry, streams, _ = windows
    before = entry.runtime_data
    manual = before.capture.export()
    events = before.event_capture.export()
    if cancelled:
        waiting = asyncio.Event()

        async def hold(*_):
            waiting.set()
            await asyncio.Future()

        with patch("custom_components.proxon_hesp.hesp.transport.open_stream", hold):
            pending = asyncio.create_task(
                hass.config_entries.async_reload(entry.entry_id)
            )
            async with asyncio.timeout(3):
                await waiting.wait()
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
    else:
        with patch.object(
            hass.config_entries, "async_forward_entry_setups", side_effect=RuntimeError
        ):
            assert not await hass.config_entries.async_reload(entry.entry_id)
    assert stored_captures(hass, entry) is not None
    before.capture.clear()
    before.event_capture.clear()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(streams) == (2 if cancelled else 3)
    assert stored_captures(hass, entry) is None
    restored = await async_get_config_entry_diagnostics(hass, entry)
    assert restored["capture"]["observations"] == manual["observations"]
    assert restored["capture"]["chunks"] == manual["chunks"]
    assert restored["event_capture"]["previous_captures"] == events["previous_captures"]
    assert restored["event_capture"]["chunks"] == events["chunks"]
    assert restored["event_capture"]["events"] == events["events"]


async def test_removing_an_unloaded_entry_forgets_even_a_marker_only(
    hass, diagnostic_setup
):
    # A second device shares the same in-memory stream factory, never the recordings.
    entry = create_entry(hass, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    entry.runtime_data.capture.start()
    marker = await mark(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    manual, events = stored_captures(hass, entry)
    assert manual.reason == "disconnected" and not manual.size
    assert manual.observations == [marker]
    assert manual.on_change is events.on_change is events.capture.on_change is None
    assert stored_captures(hass, diagnostic_setup[0]) is None
    await hass.config_entries.async_remove(entry.entry_id)
    assert stored_captures(hass, entry) is None


@pytest.mark.parametrize("unloaded", [False, True])
async def test_out_of_band_endpoint_change_never_mixes_captures(
    hass, windows, unloaded
):
    entry, streams, _ = windows
    if unloaded:
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert stored_captures(hass, entry) is not None
    original = entry.data
    hass.config_entries.async_update_entry(entry, data={**entry.data, "port": 4296})
    if unloaded:
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(streams) == 2
    for port in (4296, original["port"]):
        if port != 4296:
            hass.config_entries.async_update_entry(entry, data=original)
            await hass.async_block_till_done()
        runtime = entry.runtime_data
        assert runtime.port == port
        assert runtime.capture.reason == "idle" and not runtime.capture.observations
        assert runtime.event_capture.status == "waiting"
        assert not runtime.event_capture.previous_captures
        assert not runtime.event_capture.events
        assert stored_captures(hass, entry) is None


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("during", [False, True])
async def test_active_capture_prevents_move_even_when_started_during_probe(
    hass, diagnostic_setup, automatic, during
):
    entry, streams, ids = diagnostic_setup
    runtime = entry.runtime_data
    if automatic:
        await options(hass, entry)

    async def begin(*_):
        if not automatic:
            await press(hass, ids, "start")
            await mark(hass, entry)
        streams[0][0].feed_data(STOPPED + HEATING)
        await hass.async_block_till_done()

    original = entry.data
    with patch("custom_components.proxon_hesp.config_flow.probe") as probe:
        if during:
            probe.side_effect = begin
        else:
            await begin()
        result = await configure(
            hass, {**original, "name": "Moved", "port": 4296}, entry
        )
        await hass.async_block_till_done()
        assert result["errors"] == {"base": "p2_capture_active"}
        assert probe.await_count == int(during)
    assert (
        entry.runtime_data is runtime and entry.data == original and len(streams) == 1
    )
    capture = runtime.event_capture.capture if automatic else runtime.capture
    assert capture.reason == "recording" and not capture.timer.cancelled()
    assert capture.chunks[0]["hex"] == (STOPPED + HEATING).hex()
    if automatic:
        assert runtime.event_capture.events[0]["type"] == "compressor_started"
    else:
        assert capture.observations[0]["label"] == "BDE"
