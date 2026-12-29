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


@pytest.mark.parametrize("section", ["manual", "event", "archive"])
async def test_late_timer_does_not_extend_chunk_deadline(
    runtime, clock, frames, path, section
):
    frame = frames["0xe1"]
    if section == "manual":
        recorder = runtime.capture
        recorder.duration = 30
        recorder.start()
    else:
        recorder = runtime.event_capture
        recorder.configure(True)
        recorder.feed(frame)
        clock.seconds += 1
        recorder.trigger_diagnostic("private")
        if section == "event":
            # A later edge extends this window beyond its original deadline.
            clock.seconds += 2
            recorder.observe_raw_bit("raw_118007_0191", "0000")
            recorder.observe_raw_bit("raw_118007_0191", "0200")
    window = recorder if section == "manual" else recorder.capture
    clock.seconds = window.recording_duration - 0.0001
    recorder.feed(frame)
    clock.seconds += 4
    recorder.feed(frame)
    assert window.reason == "duration_limit"
    if section == "archive":
        recorder.trigger_diagnostic("next")
        clock.seconds += event_capture.POST_SECONDS
        recorder.feed(frame)
    data = runtime.diagnostics()
    record = data["capture"] if section == "manual" else data["event_capture"]
    if section == "archive":
        record = record["previous_captures"][0]
    deadline = round(record["duration_seconds"] * 1000)
    assert record["chunks"][-1]["elapsed_ms"] == deadline
    fixtures.save(path, data)
    assert verify(path)["ready"]
    record["chunks"][-1]["elapsed_ms"] = deadline + 1
    _check_rejected(path, data, f"{section}_invalid_elapsed_ms")


@pytest.mark.parametrize("section", ["manual", "event", "archive"])
@pytest.mark.parametrize(
    ("shift_us", "ready"),
    [
        (None, False),
        (-1_000_501, False),
        (-1_000_500, True),
        (1_000_500, True),
        (1_000_501, False),
    ],
)
async def test_window_duration_matches_both_clocks(
    runtime, clock, frames, path, capsys, section, shift_us, ready
):
    frame = frames["0xe1"]
    runtime.capture.start()
    runtime.capture.feed(frame)
    clock.seconds += 20
    runtime.capture.mark_observation("private", "private")
    runtime.capture.stop()
    events = runtime.event_capture
    events.configure(True)
    for label in ("first", "second"):
        clock.seconds += 3  # Separate the windows even with the longest shift.
        events.feed(frame)
        events.trigger_diagnostic(label)
        clock.seconds += event_capture.POST_SECONDS
        events.feed(frame)
    data = runtime.diagnostics()
    current = data["event_capture"]
    window = {
        "manual": data["capture"],
        "event": current,
        "archive": current["previous_captures"][0],
    }[section]
    if shift_us is None:
        window["stopped_utc"] = window["started_utc"]
    else:
        stop = datetime.fromisoformat(window["stopped_utc"])
        window["stopped_utc"] = (stop + timedelta(microseconds=shift_us)).isoformat()
    fixtures.save(path, data)
    before = path.read_bytes()
    report = fixtures.cli(path, capsys, 0 if ready else 1)
    assert report["readable"] and report["ready"] is ready
    assert report["reasons"] == ([] if ready else [f"{section}_duration_clock"])
    assert report["manual"]["markers"] == report["archive"]["windows"] == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize("index", [0, 1], ids=["archive-pair", "before-current"])
async def test_duplicate_window_with_valid_counters_needs_review(
    runtime, clock, frames, path, capsys, index
):
    recorder = runtime.event_capture
    recorder.configure(True)
    for label in ("first", "second", "third"):
        recorder.feed(frames["0xe1"])
        recorder.trigger_diagnostic(label)
        clock.seconds += event_capture.POST_SECONDS
        recorder.feed(frames["0xe1"])
    data = runtime.diagnostics()
    fixtures.save(path, data)
    assert verify(path)["ready"]
    current = data["event_capture"]
    windows = [*current["previous_captures"], current]
    old, following = windows[index : index + 2]
    assert "profile" not in old and "integration_version" not in old
    # Keep the older window's own counters. No top-level version or nested
    # archive fields are copied into an archived v3 window.
    for key in old.keys() - {"capture_count", "overwritten_captures"}:
        old[key] = following[key]
    fixtures.save(path, data)
    before = path.read_bytes()
    report = fixtures.cli(path, capsys, 1)
    assert report["readable"] and not report["ready"]
    assert report["status"] == "partial"
    assert report["reasons"] == ["archive_window_order"]
    assert report["archive"]["windows"] == 2
    assert path.read_bytes() == before


@pytest.mark.parametrize(("offset_us", "ready"), [(0, True), (500, True), (501, False)])
async def test_event_order_uses_first_trigger_at_recorded_precision(
    runtime, clock, frames, path, offset_us, ready
):
    recorder = runtime.event_capture
    recorder.configure(True)
    recorder.feed(frames["0xe1"])
    recorder.trigger_diagnostic("first")
    clock.seconds = event_capture.POST_SECONDS - 2
    recorder.feed(frames["0xe1"])
    clock.seconds += 2
    recorder.feed(frames["0xe1"])
    recorder.trigger_diagnostic("second")
    clock.seconds += event_capture.POST_SECONDS
    recorder.feed(frames["0xe1"])
    data = runtime.diagnostics()
    current = data["event_capture"]
    first = current["previous_captures"][0]
    stop = datetime.fromisoformat(first["stopped_utc"])
    assert datetime.fromisoformat(current["started_utc"]) < stop
    # The first trigger is rounded to milliseconds. A larger wall clock
    # reversal makes the ordering uncertain, even with a valid byte stream.
    first["stopped_utc"] = (stop + timedelta(microseconds=offset_us)).isoformat()
    fixtures.save(path, data)
    report = verify(path)
    assert report["readable"] and report["ready"] is ready
    assert report["reasons"] == ([] if ready else ["archive_window_order"])


async def test_archive_cannot_lose_first_buffered_chunk(complete, path):
    old = complete["event_capture"]["previous_captures"][0]
    assert old["pre_duration_seconds"] > 0
    first = old["chunks"].pop(0)
    old["bytes"] -= len(bytes.fromhex(first["hex"]))
    old["chunk_count"] -= 1
    assert old["chunks"][0]["elapsed_ms"] > 0
    _check_rejected(path, complete, "archive_prehistory_start")


@pytest.mark.parametrize("section", ["event", "archive"])
@pytest.mark.parametrize("pre", [0, 0.0004])
async def test_diagnostic_trigger_requires_first_chunk_even_at_zero_prehistory(
    runtime, clock, frames, path, section, pre
):
    events = runtime.event_capture
    events.configure(True)
    frame = frames["0xe1"]
    events.feed(frame)
    clock.seconds += pre
    events.trigger_diagnostic("private")
    clock.seconds += 4
    events.feed(frame)
    clock.seconds += event_capture.POST_SECONDS
    events.feed(frame)
    if section == "archive":
        events.trigger_diagnostic("next")
        clock.seconds += event_capture.POST_SECONDS
        events.feed(frame)
    data = runtime.diagnostics()
    window = data["event_capture"]
    if section == "archive":
        window = window["previous_captures"][0]
    assert window["pre_duration_seconds"] == 0
    fixtures.save(path, data)
    assert verify(path)["ready"]
    del window["chunks"][0]
    window["bytes"] -= len(frame)
    window["chunk_count"] -= 1
    assert window["chunks"][0]["elapsed_ms"] == 4000
    _check_rejected(path, data, f"{section}_prehistory_start")


@pytest.mark.parametrize("section", ["event", "archive"])
@pytest.mark.parametrize("joined", [True, False])
async def test_diagnostic_trigger_needs_recent_preceding_data(
    runtime, clock, frames, path, capsys, section, joined
):
    events = runtime.event_capture
    events.configure(True)
    frame = frames["0xe1"]
    events.feed(frame)
    if joined:
        events.trigger_diagnostic("first")
    clock.seconds += event_capture.STALE_SECONDS - 0.0001
    events.trigger_diagnostic("second")
    clock.seconds += 0.1
    events.feed(frame)
    clock.seconds += event_capture.POST_SECONDS
    events.feed(frame)
    if section == "archive":
        events.trigger_diagnostic("next")
        clock.seconds += event_capture.POST_SECONDS
        events.feed(frame)
    data = runtime.diagnostics()
    window = data["event_capture"]
    if section == "archive":
        window = window["previous_captures"][0]
    assert window["events"][-1]["elapsed_ms"] == 30000
    fixtures.save(path, data)
    assert verify(path)["ready"]
    # A later block cannot supply the missing context. Keep the start and
    # deadline coherent for a trigger opening the window.
    window["events"][-1]["elapsed_ms"] += 1
    if not joined:
        window["pre_duration_seconds"] += 0.001
        window["duration_seconds"] += 0.001
    fixtures.save(path, data)
    before = path.read_bytes()
    report = fixtures.cli(path, capsys, 1)
    assert report["readable"] and not report["ready"]
    assert report["reasons"] == [f"{section}_trigger_context"]
    assert path.read_bytes() == before


async def test_rpm_trigger_can_start_without_buffered_data(
    runtime, clock, frames, path
):
    events = runtime.event_capture
    events.configure(True)
    events.observe_rpm(0)
    events.observe_rpm(2000)
    clock.seconds += 4
    events.feed(frames["0xe1"])
    clock.seconds += event_capture.POST_SECONDS
    events.feed(frames["0xe1"])
    data = runtime.diagnostics()
    assert data["event_capture"]["chunks"][0]["elapsed_ms"] == 4000
    fixtures.save(path, data)
    assert verify(path)["ready"]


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
