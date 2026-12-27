"""Snapshots must preserve capture order and detach all mutable data."""

import json
from copy import deepcopy

from custom_components.proxon_hesp.capture import MAX_BYTES, MAX_CHUNKS
from custom_components.proxon_hesp.event_capture import MAX_CAPTURES, EventCapture


def _mutable_ids(value):
    if isinstance(value, dict | list):
        yield id(value)
        for item in value.values() if isinstance(value, dict) else value:
            yield from _mutable_ids(item)


async def test_export_is_independent_of_active_and_archived_storage():
    recorder = EventCapture(True)
    for window in range(MAX_CAPTURES):
        recorder.feed(bytes([window]))
        recorder.trigger_diagnostic(f"Event {window}")
        recorder.capture.mark_observation("Panel", f"Observation {window}")
        recorder.feed(bytes([window, 255]))
        if window < MAX_CAPTURES - 1:
            recorder.capture.stop("manual")
            recorder.disconnect()

    timer = recorder.capture.timer
    try:
        original = [
            recorder.previous_captures,
            recorder.capture.chunks,
            recorder.capture.observations,
            recorder.events,
        ]
        before = deepcopy(original)
        first = recorder.export()
        second = recorder.export()
        assert recorder.capture.timer is timer and not timer.cancelled()
        assert set(_mutable_ids(first)).isdisjoint(_mutable_ids(original))
        assert set(_mutable_ids(second)).isdisjoint(_mutable_ids(first))
        for window in [*first["previous_captures"], first]:
            window["chunks"][0]["hex"] = "ff"
            window["observations"][0]["label"] = "modified"
            window["events"].clear()
        first["previous_captures"].clear()
        assert original == before
        assert second["previous_captures"] == before[0]
        assert second["chunks"] == before[1]
        assert second["observations"] == before[2]
        assert second["events"] == before[3]
        saved = json.dumps(second)
    finally:
        recorder.clear()
    assert json.dumps(second) == saved


async def test_full_windows_keep_every_byte_timestamp_and_original_export_shape():
    # Exercise the actual maximum instead of asserting host-dependent timing.
    recorder = EventCapture(True)
    size = MAX_BYTES // MAX_CHUNKS
    for number in range(MAX_CAPTURES):
        part = bytes([number]) * size
        recorder.feed(part)
        recorder.trigger_diagnostic(f"Event {number}")
        recorder.capture.mark_observation("Panel", f"Observation {number}")
        for _ in range(MAX_CHUNKS - 1):
            recorder.feed(part)
        assert recorder.capture.reason == "byte_limit"
        recorder.disconnect()

    snapshot = recorder.export()
    assert len(snapshot["previous_captures"]) == MAX_CAPTURES - 1
    assert snapshot["previous_captures"] == recorder.previous_captures
    for number, window in enumerate([*snapshot["previous_captures"], snapshot]):
        assert window["format_version"] == 3
        assert window["bytes"] == MAX_BYTES
        assert len(window["chunks"]) == window["chunk_count"] == MAX_CHUNKS
        assert window["events"][0]["label"] == f"Event {number}"
        assert window["observations"][0]["observation"] == f"Observation {number}"
        expected = (bytes([number]) * size).hex()
        assert all(
            row == {"elapsed_ms": row["elapsed_ms"], "hex": expected}
            and type(row["elapsed_ms"]) is int
            for row in window["chunks"]
        )
    assert snapshot["chunks"] == recorder.capture.chunks
