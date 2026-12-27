"""Offline checks with synthetic windows from the integration's own exporter."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import capture, event_capture
from custom_components.proxon_hesp.coordinator import ProxonRuntime
from tools.verify_hesp_archive import main, verify


@pytest.fixture
def clock(monkeypatch):
    state = SimpleNamespace(seconds=0)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            assert tz == UTC
            return cls(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=state.seconds)

    for module in (capture, event_capture):
        monkeypatch.setattr(module, "datetime", Clock)
        monkeypatch.setattr(
            module, "time", SimpleNamespace(monotonic=lambda: state.seconds)
        )
    return state


@pytest.fixture
def runtime(hass, clock):
    # Exercise the actual diagnostics path without starting a receiver.
    rt = ProxonRuntime(hass, "private.test", 4196, integration_version="0.18.1")
    yield rt
    rt.event_capture.clear()
    rt.capture.clear()
    assert rt.task is None and rt.application_bytes_sent == 0


@pytest.fixture
def path(tmp_path):
    return tmp_path / "private_file.json"


def save(path, data):
    path.write_text(json.dumps({"data": data}))


def cli(path, capsys, expected):
    assert main([str(path)]) == expected
    out, err = capsys.readouterr()
    assert not err and "private" not in out
    return json.loads(out)


@pytest.fixture
async def complete(runtime, clock, frames):
    frame = frames["0xe1"]
    manual = runtime.capture
    manual.start()
    manual.feed(frame[:5])
    clock.seconds += 0.125
    manual.feed(frame[5:])
    manual.mark_observation("private_label", "private_observation")
    manual.stop()
    events = runtime.event_capture
    events.configure(True)
    events.feed(frame)
    clock.seconds += 1
    events.feed(frame)
    events.trigger_diagnostic("private_trigger")
    events.observe_rpm(0)
    events.observe_rpm(2000)
    events.observe_rpm(0)
    events.observe_status("00000000")
    events.observe_status("00000010")
    clock.seconds += event_capture.POST_SECONDS
    events.feed(frame)
    events.observe_raw_bit("raw_118007_0191", "0000")
    events.observe_raw_bit("raw_118007_0191", "0200")
    clock.seconds += event_capture.RAW_BIT_POST_SECONDS
    events.feed(frame)
    clock.seconds += 2
    events.feed(frame)
    return runtime.diagnostics()


async def test_whole_export_and_unwrapped_data(complete, frames, path, capsys):
    save(path, complete)
    before = path.read_bytes()
    report = cli(path, capsys, 0)
    assert path.read_bytes() == before
    assert report["ready"] and report["readable"] and not report["reasons"]
    assert report["manual"]["frames"] == report["manual"]["markers"] == 1
    assert report["manual"]["chunks"] == 2
    assert report["event"]["events"] == 1
    assert report["archive"]["windows"] == 1
    assert report["archive"]["events"] == 4
    assert report["passive"]["frames"] == 2
    assert "passive_partial_snapshot" in report["warnings"]
    assert frames["0xe1"].hex() not in json.dumps(report)
    assert "2026-" not in json.dumps(report)
    path.write_text(json.dumps(complete))
    assert verify(path) == report


async def test_ongoing_and_disconnected(runtime, frames, path, capsys):
    runtime.capture.start()
    runtime.capture.feed(frames["0xe1"])
    events = runtime.event_capture
    events.configure(True)
    events.feed(frames["0xe1"])
    events.trigger_diagnostic("private_trigger")
    save(path, runtime.diagnostics())
    assert cli(path, capsys, 1)["reasons"] == [
        "event_recording",
        "manual_recording",
    ]
    runtime.capture.stop("disconnected")
    events.disconnect()
    save(path, runtime.diagnostics())
    assert verify(path)["reasons"] == [
        "event_disconnected",
        "manual_disconnected",
        "passive_missing",
    ]


async def test_no_data_vs_passive_snapshot_only(runtime, frames, path):
    save(path, runtime.diagnostics())
    assert verify(path)["reasons"] == ["no_recorded_data"]
    runtime.event_capture.configure(True)
    runtime.event_capture.feed(frames["0xe1"])
    data = runtime.diagnostics()
    save(path, data)
    assert verify(path)["warnings"] == ["passive_partial_snapshot"]
    assert verify(path)["ready"]
    data["event_capture"]["passive_capture"]["prefix_bytes_omitted"] = 17
    save(path, data)
    assert verify(path)["reasons"] == ["passive_prefix_omitted"]


async def test_archive_replacement_and_trigger_loss(runtime, frames, path, clock):
    events = runtime.event_capture
    events.configure(True)
    for i in range(event_capture.MAX_CAPTURES + 2):
        events.feed(frames["0xe1"])
        events.trigger_diagnostic("private")
        if i == 3:
            events.observe_rpm(0)
            for _ in range(event_capture.MAX_EVENTS):
                events.observe_rpm(2000)
                events.observe_rpm(0)
        clock.seconds += event_capture.POST_SECONDS + 1
        events.feed(frames["0xe1"])
    data = runtime.diagnostics()
    save(path, data)
    report = verify(path)
    assert report["readable"] and not report["ready"]
    assert report["reasons"] == ["archive_omitted_events", "event_overwritten"]
    assert report["event"]["overwritten_captures"] == 2
    assert report["archive"]["windows"] == 3
    assert report["archive"]["omitted_events"] == event_capture.MAX_EVENTS + 1
    data["event_capture"]["previous_captures"].reverse()
    save(path, data)
    assert verify(path)["reasons"] == ["event_archive_sequence"]


async def test_retrigger_and_disabled_partial_windows(runtime, frames, path, clock):
    events = runtime.event_capture
    events.configure(True)
    for _ in range(2):
        events.feed(frames["0xe1"])
        events.observe_raw_bit("raw_118000_01f8", "00000000")
        events.observe_raw_bit("raw_118000_01f8", "00080000")
        clock.seconds += 301
    events.configure(False)
    save(path, runtime.diagnostics())
    assert verify(path)["reasons"] == [
        "archive_candidate_retriggered",
        "event_disabled",
    ]


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("profile", "private_profile", "file_wrong_profile"),
        ("capture.integration_version", "other", "file_inconsistent_export"),
        ("capture.format_version", 2, "manual_recording_format"),
        ("capture.started_utc", "2026-01-01", "manual_invalid_utc"),
        ("capture.observations", [], "manual_marker_count"),
        ("capture.observations.0.label", " ", "manual_invalid_annotation"),
        ("capture.observations.0.elapsed_ms", 126, "manual_invalid_elapsed_ms"),
        ("capture.chunks.0.hex", "zz", "manual_invalid_hex"),
        ("capture.bytes", 1, "manual_byte_count"),
        ("capture.status", "private_status", "manual_status"),
        ("capture.chunk_count", True, "manual_invalid_count"),
        ("event_capture.previous_captures", [], "event_archive_count"),
        ("event_capture.previous_captures.0.events", [], "archive_event_count"),
        ("event_capture.events.0.active", False, "event_state"),
        ("event_capture.status", "waiting", "event_status"),
        (
            "event_capture.passive_capture.chunks.1.elapsed_ms",
            0,
            "passive_receipt_clock",
        ),
        ("event_capture.passive_capture.chunks.0.hex", "abc", "passive_invalid_hex"),
        ("event_capture.passive_capture.status", "ready", "passive_format"),
    ],
)
async def test_invalid_export_fields(complete, path, field, value, code):
    parts = field.split(".")
    target = complete
    for part in parts[:-1]:
        target = target[int(part) if part.isdigit() else part]
    target[parts[-1]] = value
    save(path, complete)
    report = verify(path)
    assert not report["readable"] and not report["ready"]
    assert report["reasons"] == [code]
    assert "private" not in json.dumps(report)


@pytest.mark.parametrize("reason", ["byte_limit", "chunk_limit", "duration_limit"])
async def test_truncated_recordings(runtime, frames, path, reason):
    runtime.capture.start()
    runtime.capture.feed(frames["0xe1"])
    runtime.capture.stop(reason)
    save(path, runtime.diagnostics())
    code = "short_duration" if reason == "duration_limit" else reason
    assert verify(path)["reasons"] == [f"manual_{code}"]


@pytest.mark.parametrize("limit", ["MAX_BYTES", "MAX_CHUNKS"])
@pytest.mark.parametrize("section", ["manual", "event"])
async def test_exact_recording_limit_cannot_be_relabelled_as_complete(
    runtime, frames, path, clock, monkeypatch, limit, section
):
    frame = frames["0xe1"]
    monkeypatch.setattr(capture, limit, 2 * len(frame) if limit == "MAX_BYTES" else 2)
    if section == "manual":
        recorder = runtime.capture
        recorder.start()
        recorder.feed(frame)
    else:
        recorder = runtime.event_capture
        recorder.configure(True)
        recorder.feed(frame)
        recorder.trigger_diagnostic("private")
        # A regular deadline stop would also round to this duration.
        clock.seconds += event_capture.POST_SECONDS - 0.0004
    recorder.feed(frame)
    data = runtime.diagnostics()
    if section == "manual":
        data["capture"]["status"] = "manual"
    else:
        data["event_capture"]["completion_reason"] = "duration_limit"
    save(path, data)
    report = verify(path)
    assert report["readable"] and not report["ready"]
    assert report["reasons"] == [f"{section}_unreported_limit"]


async def test_checksum_failures_and_split_edges(runtime, frames, path):
    frame = frames["0xe1"]
    damaged = frame[:-1] + bytes([frame[-1] ^ 1])

    def record(data):
        runtime.capture.start()
        runtime.capture.feed(data)
        runtime.capture.stop()
        save(path, runtime.diagnostics())
        return verify(path)

    assert record(damaged)["reasons"] == ["manual_no_complete_frame"]
    assert record(frame + damaged + frame)["reasons"] == ["manual_unparsed_stream"]
    assert record(frame + damaged)["reasons"] == ["manual_unparsed_stream"]
    report = record(frame[-3:] + frame + frame[:4])
    assert report["ready"] and report["warnings"] == ["manual_edge_bytes"]


@pytest.mark.parametrize(
    "raw", [None, b"{", b'{"a":1,"a":2}', b'{"k":NaN}', b"\xff", b"[]"]
)
def test_invalid_or_missing_file(raw, path, capsys):
    if raw is not None:
        path.write_bytes(raw)
    report = cli(path, capsys, 2)
    assert not report["ready"] and not report["readable"]
    assert len(report["reasons"]) == 1
