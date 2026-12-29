"""HA-owned temporary journals preserve originals across lifecycle and cancel."""

import asyncio
import json
import os
import stat
import threading
import time
from datetime import UTC, datetime

import pytest

from custom_components.proxon_hesp import t300_acquisition as acquisition_module
from custom_components.proxon_hesp.t300_acquisition import T300Acquisition


@pytest.fixture
async def acquisition(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    recorder = T300Acquisition(hass)
    yield recorder
    await recorder.stop()
    await hass.async_block_till_done()


def record(acquisition, *, words=None, error=None, poll_id=1):
    """Supply synthetic backend words and real, local request brackets."""
    start_utc, start_ns = datetime.now(UTC), time.monotonic_ns()
    return acquisition.recorder.record(
        function=4,
        address=13,
        count=1,
        words=words,
        poll_id=poll_id,
        request_start_utc=start_utc,
        request_end_utc=datetime.now(UTC),
        request_start_monotonic_ns=start_ns,
        request_end_monotonic_ns=time.monotonic_ns(),
        error=error,
    )


def journal_path(tmp_path, summary):
    return tmp_path / "proxon_hesp" / summary["journal_file"]


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


async def test_manual_flush_stop_is_durable_and_preserves_original_words(
    acquisition, tmp_path
):
    assert acquisition.summary()["status"] == "idle"
    assert not list(tmp_path.rglob("*.jsonl"))
    summary = await acquisition.start(60, [])
    path = journal_path(tmp_path, summary)
    original_header = path.read_bytes()
    assert len(rows(path)) == 1
    words = [1440]
    assert record(acquisition, words=words)
    words[0] = 9999
    assert record(acquisition, error="ModbusTimeoutError", poll_id=2)
    await acquisition.flush()
    after_flush = path.read_bytes()
    assert after_flush.startswith(original_header)
    await acquisition.flush()
    assert path.read_bytes() == after_flush
    stopped = await acquisition.stop()
    content = rows(path)
    assert [row["kind"] for row in content] == [
        "session_start",
        "receipt",
        "receipt",
        "session_stop",
    ]
    assert content[1]["words"] == [1440]
    assert content[1]["backend_validated_response"] is True
    assert content[2]["words"] is None
    assert content[2]["error"] == "ModbusTimeoutError"
    assert content[2]["backend_validated_response"] is False
    assert [row["sequence"] for row in content if row["kind"] == "receipt"] == [1, 2]
    assert stopped["journal_last_sequence"] == 2
    assert stopped["stop_reason"] == "manual"
    assert content[0]["source"] == content[-1]["source"] == "existing_ha_t300_owner"
    assert content[0]["format"] == "raw_register_words"
    assert content[0]["validation"] == "backend_validated_response"
    assert content[0]["wire_frames_available"] is False
    assert content[-1]["wire_frames_available"] is False
    assert not {"crc", "tx", "rx", "original_frames"} & content[1].keys()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    complete = path.read_bytes()
    await acquisition.stop()
    assert path.read_bytes() == complete


async def test_replace_creates_new_journal_and_retains_old_file(acquisition, tmp_path):
    first = await acquisition.start(60, ["clock"])
    assert record(acquisition, words=[1440])
    await acquisition.stop()
    old_path = journal_path(tmp_path, first)
    original = old_path.read_bytes()
    with pytest.raises(ValueError, match="requires_replace"):
        await acquisition.start(60, [])
    assert old_path.read_bytes() == original
    second = await acquisition.start(60, ["legionella_config"], replace=True)
    new_path = journal_path(tmp_path, second)
    assert second["capture_id"] != first["capture_id"]
    assert new_path != old_path
    assert record(acquisition, words=[1460], poll_id=3)
    await acquisition.stop()
    assert old_path.read_bytes() == original
    assert len(list(tmp_path.rglob("*.jsonl"))) == 2
    new_rows = rows(new_path)
    assert [row["kind"] for row in new_rows] == [
        "session_start",
        "receipt",
        "session_stop",
    ]
    assert all(row["capture_id"] == second["capture_id"] for row in new_rows)
    assert new_rows[1]["sequence"] == 2
    assert new_rows[1]["words"] == [1460]


async def test_append_failure_stops_and_prevents_replacing_unflushed_evidence(
    acquisition, tmp_path, monkeypatch
):
    summary = await acquisition.start(60, [])
    path = journal_path(tmp_path, summary)
    original = path.read_bytes()
    assert record(acquisition, words=[1440])

    def fail_append(*args, **kwargs):
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(acquisition_module, "_append", fail_append)
    await acquisition.flush()
    failed = acquisition.summary()
    assert not acquisition.recording
    assert failed["journal_error"] == "journal_append_failed"
    assert failed["stop_reason"] == "journal_error"
    assert failed["journal_last_sequence"] == 0
    assert acquisition.recorder.export()["records"][0]["words"] == [1440]
    with pytest.raises(ValueError, match="t300_journal_failed"):
        await acquisition.start(60, [], replace=True)
    assert acquisition.summary()["capture_id"] == summary["capture_id"]
    assert acquisition.summary()["journal_file"] == summary["journal_file"]
    assert path.read_bytes() == original
    assert len(list(tmp_path.rglob("*.jsonl"))) == 1


@pytest.mark.parametrize("when", ["receipt", "footer", "replace"])
@pytest.mark.parametrize(
    "change", ["rotated", "deleted", "shortened", "extended", "link", "hardlink"]
)
async def test_changed_journal_never_accepts_another_batch_or_loses_memory(
    acquisition, tmp_path, change, when
):
    summary = await acquisition.start(60, [])
    path = journal_path(tmp_path, summary)
    assert record(acquisition, words=[1440])
    if when != "receipt":
        await acquisition.flush()
    if when == "replace":
        await acquisition.stop()
    old = tmp_path / "saved"
    if change == "rotated":
        path.rename(old)
        path.write_bytes(old.read_bytes())
        path.chmod(0o600)
    elif change == "deleted":
        path.unlink()
    elif change == "shortened":
        path.write_bytes(path.read_bytes()[:-1])
    elif change == "extended":
        with path.open("ab") as stream:
            stream.write(b"{}\n")
    elif change == "link":
        path.rename(old)
        path.symlink_to(old)
    else:
        os.link(path, old)
    before = {p: p.read_bytes() for p in (path, old) if p.exists()}
    if when == "receipt":
        await acquisition.flush()
    if when == "footer":
        await acquisition.stop()
    with pytest.raises(ValueError, match="t300_journal_failed"):
        await acquisition.start(60, [], replace=True)
    failure = acquisition.summary()
    assert (
        failure["journal_error"]
        == {
            "receipt": "journal_append_failed",
            "footer": "journal_footer_failed",
            "replace": "journal_changed",
        }[when]
    )
    assert failure["capture_id"] == summary["capture_id"]
    assert failure["journal_last_sequence"] == int(when != "receipt")
    assert not acquisition.recording and not acquisition.due()
    assert acquisition.recorder.records_since(0)["records"][0]["words"] == [1440]
    assert before == {p: p.read_bytes() for p in (path, old) if p.exists()}
    assert not set(tmp_path.rglob("*.jsonl")) - {path}


async def test_new_header_failure_keeps_previous_receipts(
    acquisition, tmp_path, monkeypatch
):
    summary = await acquisition.start(60, [])
    assert record(acquisition, words=[1440])
    await acquisition.stop()
    path = journal_path(tmp_path, summary)
    original = path.read_bytes()

    def failed(*args, **kwargs):
        raise OSError("no space")

    monkeypatch.setattr(acquisition_module, "_append", failed)
    with pytest.raises(ValueError, match="t300_journal_failed"):
        await acquisition.start(60, ["clock"], replace=True)
    assert acquisition.summary()["capture_id"] == summary["capture_id"]
    assert acquisition.summary()["journal_error"] == "journal_create_failed"
    assert acquisition.recorder.export()["records"][0]["words"] == [1440]
    assert path.read_bytes() == original


async def test_old_deadline_waiter_and_callback_cannot_stop_new_capture(
    acquisition, hass
):
    first = await acquisition.start(60, [])
    async with acquisition._operation_lock:
        waiting = asyncio.create_task(
            acquisition._stop_at_deadline(first["capture_id"])
        )
        await asyncio.sleep(0)
        assert not waiting.done()
        await acquisition.stop()
        second = await acquisition.start(60, [], replace=True)
        new_timer = acquisition._timer
    await waiting
    acquisition._duration_reached(first["capture_id"])
    await hass.async_block_till_done()
    assert acquisition.recording
    assert acquisition.summary()["capture_id"] == second["capture_id"]
    assert acquisition._timer is new_timer
    assert not new_timer.cancelled()


@pytest.mark.parametrize("stage", ["open", "sync"])
async def test_journal_swapped_inside_append_is_never_acknowledged(
    acquisition, tmp_path, monkeypatch, stage
):
    info = await acquisition.start(60, [])
    path = journal_path(tmp_path, info)
    assert record(acquisition, words=[1440])
    saved = tmp_path / "saved"
    original = path.read_bytes()
    open_file, sync = os.open, os.fsync

    def rotate():
        path.rename(saved)
        path.write_bytes(original)

    def replace_before_open(name, *args, **kwargs):
        if name == path:
            rotate()
        return open_file(name, *args, **kwargs)

    def replace_after_sync(fd):
        sync(fd)
        if os.fstat(fd).st_ino == path.stat().st_ino:
            rotate()

    with monkeypatch.context() as patch:
        if stage == "open":
            patch.setattr(os, "open", replace_before_open)
        else:
            patch.setattr(os, "fsync", replace_after_sync)
        await acquisition.flush()
    assert not acquisition.recording
    assert acquisition.summary()["journal_error"] == "journal_append_failed"
    assert acquisition.summary()["journal_last_sequence"] == 0
    assert acquisition.recorder.export()["records"][0]["words"] == [1440]
    assert path.read_bytes() == original
    assert len(rows(saved)) == (1 if stage == "open" else 2)


@pytest.mark.parametrize("stage", ["session_start", "session_stop"])
async def test_cancel_at_session_boundary_leaves_one_complete_journal(
    acquisition, tmp_path, monkeypatch, stage
):
    saved, release = threading.Event(), threading.Event()
    append = acquisition_module._append

    def hold_boundary(path, batch, previous, *, create=False):
        result = append(path, batch, previous, create=create)
        if batch[0]["kind"] == stage:
            saved.set()
            if not release.wait(5):
                raise TimeoutError("synthetic writer was not released")
        return result

    monkeypatch.setattr(acquisition_module, "_append", hold_boundary)
    if stage == "session_start":
        task = asyncio.create_task(acquisition.start(60, []))
    else:
        await acquisition.start(60, [])
        assert record(acquisition, words=[1440])
        task = asyncio.create_task(acquisition.stop())
    try:
        assert await asyncio.to_thread(saved.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 5)
    info = acquisition.summary()
    assert info["journal_error"] is None
    assert not acquisition.recording and acquisition._timer is None
    path = journal_path(tmp_path, info)
    expected = ["session_start", "session_stop"]
    if stage == "session_stop":
        expected.insert(1, "receipt")
    else:
        assert info["stop_reason"] == "start_cancelled"
    assert [row["kind"] for row in rows(path)] == expected
    before = path.read_bytes()
    await acquisition.stop("entry_unload")
    assert path.read_bytes() == before


async def test_cancel_after_durable_append_commits_cursor_before_propagating(
    acquisition, tmp_path, monkeypatch
):
    summary = await acquisition.start(60, [])
    path = journal_path(tmp_path, summary)
    assert record(acquisition, words=[1440])
    append = acquisition_module._append
    appended, release = threading.Event(), threading.Event()
    held = False

    def hold_after_append(path, batch, previous, *, create=False):
        nonlocal held
        saved = append(path, batch, previous, create=create)
        if not held and any(row["kind"] == "receipt" for row in batch):
            held = True
            appended.set()
            if not release.wait(5):
                raise TimeoutError("synthetic writer was not released")
        return saved

    monkeypatch.setattr(acquisition_module, "_append", hold_after_append)
    flushing = asyncio.create_task(acquisition.flush())
    try:
        assert await asyncio.wait_for(asyncio.to_thread(appended.wait, 5), 6)
        assert [row["kind"] for row in rows(path)] == ["session_start", "receipt"]
        flushing.cancel()
        await asyncio.sleep(0)
        assert not flushing.done(), "cancellation must wait for the real executor"
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(flushing, 5)
    assert acquisition.summary()["journal_last_sequence"] == 1
    after_cancel = path.read_bytes()
    await acquisition.flush()
    assert path.read_bytes() == after_cancel
    assert record(acquisition, words=[1460], poll_id=2)
    await acquisition.flush()
    await acquisition.stop()
    receipts = [row for row in rows(path) if row["kind"] == "receipt"]
    assert [row["sequence"] for row in receipts] == [1, 2]
    assert [row["words"] for row in receipts] == [[1440], [1460]]
