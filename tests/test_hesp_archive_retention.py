"""Verify time boundaries against synthetic exports from the P2 recorder."""

from datetime import datetime, timedelta

import pytest

from custom_components.proxon_hesp import event_capture
from tests import test_verify_hesp_archive as fixtures
from tools.verify_hesp_archive import verify

clock = fixtures.clock
runtime = fixtures.runtime
complete = fixtures.complete
path = fixtures.path


def _check_rejected(path, data, reason):
    fixtures.save(path, data)
    before = path.read_bytes()
    report = verify(path)
    assert not report["ready"] and not report["readable"]
    assert report["reasons"] == [reason]
    assert path.read_bytes() == before


async def test_manual_marker_deadline_precedes_delayed_stop(
    runtime, clock, frames, path
):
    recorder = runtime.capture
    recorder.start()
    recorder.feed(frames["0xe1"])
    clock.seconds = recorder.recording_duration - 0.0001
    recorder.mark_observation("private", "private")
    clock.seconds += 2
    recorder.stop("duration_limit")
    data = runtime.diagnostics()
    marker = data["capture"]["observations"][0]
    assert marker["elapsed_ms"] == recorder.recording_duration * 1000
    fixtures.save(path, data)
    assert verify(path)["ready"]
    marker["elapsed_ms"] += 1
    _check_rejected(path, data, "manual_invalid_elapsed_ms")


async def test_archive_cannot_lose_first_buffered_chunk(complete, path):
    old = complete["event_capture"]["previous_captures"][0]
    assert old["pre_duration_seconds"] > 0
    first = old["chunks"].pop(0)
    old["bytes"] -= len(bytes.fromhex(first["hex"]))
    old["chunk_count"] -= 1
    assert old["chunks"][0]["elapsed_ms"] > 0
    _check_rejected(path, complete, "archive_prehistory_start")


@pytest.mark.parametrize("extend", [True, False])
async def test_trigger_needs_an_open_window(runtime, clock, frames, path, extend):
    events = runtime.event_capture
    events.configure(True)
    events.feed(frames["0xe1"])
    events.trigger_diagnostic("private")
    clock.seconds = event_capture.POST_SECONDS - 0.0001
    events.feed(frames["0xe1"])
    if extend:
        events.observe_raw_bit("raw_118007_0191", "0000")
        events.observe_raw_bit("raw_118007_0191", "0200")
        clock.seconds += event_capture.RAW_BIT_POST_SECONDS
    else:
        events.trigger_diagnostic("private")
    clock.seconds += 2
    events.feed(frames["0xe1"])
    data = runtime.diagnostics()
    current = data["event_capture"]
    trigger = current["events"][-1]
    assert trigger["elapsed_ms"] == event_capture.POST_SECONDS * 1000
    fixtures.save(path, data)
    assert verify(path)["ready"]
    trigger["elapsed_ms"] += 2
    if extend:
        current["duration_seconds"] = (
            trigger["elapsed_ms"] / 1000 + event_capture.RAW_BIT_POST_SECONDS
        )
    _check_rejected(path, data, "event_trigger_deadline")


async def test_extended_window_keeps_later_triggers(runtime, clock, frames, path):
    events = runtime.event_capture
    events.configure(True)
    events.feed(frames["0xe1"])
    events.trigger_diagnostic("private")
    for second in (120, 240):
        clock.seconds = second
        events.feed(frames["0xe1"])
        events.observe_raw_bit("raw_118007_0191", "0000")
        events.observe_raw_bit("raw_118007_0191", "0200")
    clock.seconds += event_capture.RAW_BIT_POST_SECONDS
    events.feed(frames["0xe1"])
    fixtures.save(path, runtime.diagnostics())
    report = verify(path)
    assert report["ready"] and report["event"]["events"] == 3


async def test_passive_last_receipt_must_still_fit_ring_age(complete, path):
    snapshot = complete["event_capture"]["passive_capture"]
    first = datetime.fromisoformat(snapshot["started_utc"])
    last = first + timedelta(seconds=178)
    snapshot["chunks"][-1].update(elapsed_ms=179000, received_utc=last.isoformat())
    snapshot["received_until_utc"] = last.isoformat()
    # 179 s of chunks leave at most 1 s to export, plus 1 s of UTC skew.
    snapshot["exported_at_utc"] = (first + timedelta(seconds=180)).isoformat()
    fixtures.save(path, complete)
    assert verify(path)["ready"]
    snapshot["exported_at_utc"] = (first + timedelta(seconds=181)).isoformat()
    _check_rejected(path, complete, "passive_receipt_clock")
