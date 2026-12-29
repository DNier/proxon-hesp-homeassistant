"""Durable, append-only T300 command guard; contains no device I/O.

A pending event is not evidence that a frame was sent. It survives restart and
must be resolved explicitly. File hashes detect changes against this owner's
loaded snapshot, not malicious tampering. A new object cannot distinguish a
never-created file from deletion: callers with a persisted creation marker
must pass ``require_existing=True``. Reload never creates a missing ledger.
"""

import asyncio
import copy
import fcntl
import hashlib
import json
import os
import re
import stat
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .t300_clock_qualification import CAPABILITY as CLOCK_MINUTE
from .t300_clock_qualification import (
    HOUR_SYNC_SOURCE_ID,
    SOURCE_ID,
    SYNC_SOURCE_ID,
    TIME_SYNC_SOURCE_ID,
    calendar_words,
    clock_sync_intent,
    clock_time_intent,
    minute_intent,
)
from .t300_settings import SETTINGS

MAX_BYTES = 4 * 1024 * 1024
MAX_EVENTS = 10_000
MAX_LINE_BYTES = 4096
_HOUR_SOURCES = (HOUR_SYNC_SOURCE_ID, TIME_SYNC_SOURCE_ID)
_ENTRY = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_EVENT_KEYS = {
    "version",
    "sequence",
    "entry_id",
    "binding",
    "kind",
    "operation_id",
    "recorded_utc",
    "recorded_monotonic_ns",
    "intent",
    "result",
}


class WriteGuardError(RuntimeError):
    """A stable refusal code, with no private path or underlying exception text."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _fail(code: str):
    raise WriteGuardError(code)


def _integer(value, minimum=0, maximum=(1 << 63) - 1) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _binding(value):
    if type(value) is not dict or value.keys() != {
        "profile",
        "entry_unique_id",
        "endpoint_sha256",
        "unit_id",
    }:
        _fail("invalid_guard_binding")
    if (
        value["profile"] != "t300_v38_modbus"
        or not isinstance(value["entry_unique_id"], str)
        or not _ENTRY.fullmatch(value["entry_unique_id"])
        or not isinstance(value["endpoint_sha256"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", value["endpoint_sha256"])
        or not _integer(value["unit_id"], 1, 247)
    ):
        _fail("invalid_guard_binding")
    return copy.deepcopy(value)


def _clock_plan(intent):
    """Distinguish a manual sync from a retired trial even for a +2 change."""
    before = intent["expected_words"]
    try:
        if intent["source_id"] in _HOUR_SOURCES:
            target = calendar_words(intent["target_words"])
            return clock_time_intent(before, target[0], target[1])
        if intent["source_id"] == SYNC_SOURCE_ID:
            return clock_sync_intent(before, intent["requested_raw"])
        if intent["source_id"] == SOURCE_ID:
            return minute_intent(before, intent["requested_raw"])
    except ValueError:
        _fail("invalid_guard_clock_intent")
    _fail("invalid_guard_clock_intent")


def _intent(value):
    if type(value) is dict and value.get("capability") == CLOCK_MINUTE:
        keys = {
            "capability",
            "address",
            "requested_raw",
            "before_raw",
            "source_id",
            "expected_words",
        }
        if value.get("source_id") in _HOUR_SOURCES:
            keys.add("target_words")
        if value.keys() != keys:
            _fail("invalid_guard_clock_intent")
        checked = _clock_plan(value)
        if (
            value != checked.guard_intent()
            or type(value["address"]) is not int
            or type(value["requested_raw"]) is not int
            or type(value["before_raw"]) is not int
        ):
            _fail("invalid_guard_clock_intent")
        return copy.deepcopy(value)
    if type(value) is not dict or value.keys() != {
        "capability",
        "address",
        "requested_raw",
        "before_raw",
        "source_id",
    }:
        _fail("invalid_guard_intent")
    capability = value["capability"]
    if not isinstance(capability, str) or capability not in SETTINGS:
        _fail("unsupported_guard_capability")
    setting = SETTINGS[capability]
    # Legacy Menu B records used the caller's sourced range. Keep their
    # original read limits so enabling combined mode never invalidates history.
    accepted = (
        setting.valid_read
        if capability == "target_temperature"
        else setting.valid_write
    )
    if (
        type(value["address"]) is not int
        or value["address"] != setting.address
        or not accepted(value["requested_raw"])
        or not accepted(value["before_raw"])
        or not isinstance(value["source_id"], str)
        or not 1 <= len(value["source_id"]) <= 512
        or not value["source_id"].strip()
        or not value["source_id"].isprintable()
    ):
        _fail("invalid_guard_intent")
    # Earlier D01 intents used whole degrees, including the starting value.
    # Preserve that constraint when reading their original journal records.
    if (
        capability == "heat_rod_target"
        and value["source_id"] != setting.source_id
        and (value["requested_raw"] % 10 or value["before_raw"] % 10)
    ):
        _fail("invalid_guard_intent")
    return copy.deepcopy(value)


def _result(value, pending, kind):
    if pending["intent"]["capability"] == CLOCK_MINUTE:
        if type(value) is not dict or value.keys() != {
            "after_words",
            "acknowledged",
            "error_code",
        }:
            _fail("invalid_guard_clock_result")
        try:
            after = calendar_words(value["after_words"])
        except ValueError:
            _fail("invalid_guard_clock_result")
        error = value["error_code"]
        if type(value["acknowledged"]) is not bool or (
            error is not None
            and (not isinstance(error, str) or not _CODE.fullmatch(error))
        ):
            _fail("invalid_guard_clock_result")
        if kind == "verified":
            expected = _clock_plan(pending["intent"])
            if after != expected.target_words or not value["acknowledged"] or error:
                _fail("unverified_guard_clock_result")
        elif value["acknowledged"] or error != "explicit_read_reconciliation":
            _fail("invalid_guard_clock_reconciliation")
        return copy.deepcopy(value)
    if type(value) is not dict or value.keys() != {
        "after_raw",
        "acknowledged",
        "error_code",
    }:
        _fail("invalid_guard_result")
    setting = SETTINGS[pending["intent"]["capability"]]
    error = value["error_code"]
    if (
        not setting.valid_read(value["after_raw"])
        or type(value["acknowledged"]) is not bool
        or (
            error is not None
            and (not isinstance(error, str) or not _CODE.fullmatch(error))
        )
    ):
        _fail("invalid_guard_result")
    if kind == "verified" and (
        value["acknowledged"] is not True
        or error is not None
        or value["after_raw"] != pending["intent"]["requested_raw"]
    ):
        _fail("unverified_guard_result")
    # Neither a fresh observation nor cancellation before dispatch is a
    # write acknowledgement. An arbitrary failure code cannot close a lock.
    # Both paths may observe a value different from the one requested.
    if kind == "reconciled" and (
        value["acknowledged"]
        or error not in ("explicit_read_reconciliation", "not_sent_preflight")
    ):
        _fail("invalid_guard_reconciliation")
    return copy.deepcopy(value)


def _operation_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        _fail("invalid_guard_operation_id")
    if uuid.UUID(value).version != 4:
        _fail("invalid_guard_operation_id")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail("duplicate_guard_key")
        result[key] = value
    return result


@dataclass(frozen=True, slots=True)
class _State:
    sequence: int
    size: int
    sha256: str
    identity: tuple[int, int]
    pending: dict | None


def _replay(data, entry_id, binding, identity):
    if not data or len(data) > MAX_BYTES or not data.endswith(b"\n"):
        _fail("invalid_guard_file_size_or_tail")
    pending, seen, sequence = None, set(), 0
    for raw in data.splitlines(keepends=True):
        sequence += 1
        if sequence > MAX_EVENTS or len(raw) > MAX_LINE_BYTES:
            _fail("guard_limit_reached")
        try:
            event = json.loads(raw, object_pairs_hook=_pairs)
        except ValueError, UnicodeError, RecursionError:
            _fail("invalid_guard_json")
        if type(event) is not dict or event.keys() != _EVENT_KEYS:
            _fail("invalid_guard_event")
        if (
            type(event["version"]) is not int
            or event["version"] not in (1, 2)
            or type(event["sequence"]) is not int
            or event["sequence"] != sequence
            or event["entry_id"] != entry_id
            or event["binding"] != binding
        ):
            _fail("guard_identity_or_sequence_mismatch")
        _binding(event["binding"])
        if not _integer(event["recorded_monotonic_ns"]):
            _fail("invalid_guard_timestamp")
        try:
            stamp = datetime.fromisoformat(event["recorded_utc"])
        except TypeError, ValueError:
            _fail("invalid_guard_timestamp")
        if stamp.utcoffset() != timedelta(0):
            _fail("invalid_guard_timestamp")
        kind, token = event["kind"], event["operation_id"]
        if sequence == 1:
            if (
                event["version"] != 1
                or kind != "initialized"
                or any(
                    event[key] is not None
                    for key in ("operation_id", "intent", "result")
                )
            ):
                _fail("missing_guard_initialization")
        elif kind == "pending":
            _operation_id(token)
            if pending is not None or token in seen or event["result"] is not None:
                _fail("invalid_guard_pending_transition")
            _intent(event["intent"])
            if event["version"] != (
                2 if event["intent"]["capability"] == CLOCK_MINUTE else 1
            ):
                _fail("invalid_guard_event_version")
            pending = event
            seen.add(token)
        elif kind in ("verified", "reconciled"):
            _operation_id(token)
            if pending is None or token != pending["operation_id"]:
                _fail("guard_resolution_token_mismatch")
            if event["intent"] is not None:
                _fail("invalid_guard_resolution_transition")
            _result(event["result"], pending, kind)
            if event["version"] != pending["version"]:
                _fail("invalid_guard_event_version")
            pending = None
        else:
            _fail("invalid_guard_transition")
    return _State(
        sequence, len(data), hashlib.sha256(data).hexdigest(), identity, pending
    )


def _checked_file(fd):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        _fail("unsafe_guard_file")
    if info.st_size > MAX_BYTES:
        _fail("guard_limit_reached")
    return info


def _read(fd):
    info = _checked_file(fd)
    remaining, parts = info.st_size, []
    while remaining:
        chunk = os.read(fd, min(65536, remaining))
        if not chunk:
            _fail("guard_changed_during_read")
        parts.append(chunk)
        remaining -= len(chunk)
    after = _checked_file(fd)
    if (after.st_size, after.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
        _fail("guard_changed_during_read")
    return b"".join(parts), (info.st_dev, info.st_ino)


def _flags(mode):
    if not hasattr(os, "O_NOFOLLOW"):
        _fail("guard_nofollow_unavailable")
    return (
        mode
        | os.O_NOFOLLOW
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )


def _require_marker(marker_valid):
    if marker_valid is not None and marker_valid() is not True:
        _fail("guard_marker_missing")


def inspect_history(path, entry_id):
    """Read another owner's assignment and lock. Never open it for commands."""
    with _locked_snapshot(path) as (data, identity):
        header = data[:MAX_LINE_BYTES].split(b"\n", 1)[0]
        init = json.loads(header, object_pairs_hook=_pairs)
        if not isinstance(init, dict):
            _fail("invalid_guard_event")
        binding = _binding(init.get("binding"))
        state = _replay(data, entry_id, binding, identity)
        return binding, state.pending is not None


@contextmanager
def _locked_snapshot(path):
    with os.fdopen(os.open(path, _flags(os.O_RDONLY)), "rb") as handle:
        _checked_file(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield _read(handle.fileno())


def _load(path, entry_id, binding, known=None, marker_valid=None):
    _require_marker(marker_valid)
    with _locked_snapshot(path) as (data, identity):
        # A failed fsync can leave a complete new event. Permit recovery of
        # that suffix, but never forget an already observed pending intent by
        # accepting a replacement or a shorter, independently valid ledger.
        if known is not None and (
            identity != known.identity
            or len(data) < known.size
            or hashlib.sha256(memoryview(data)[: known.size]).hexdigest()
            != known.sha256
        ):
            _fail("guard_snapshot_changed")
        return _replay(data, entry_id, binding, identity)


def _line(event):
    raw = json.dumps(event, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
    if len(raw) > MAX_LINE_BYTES:
        _fail("guard_line_limit_reached")
    return raw


def _write_all(fd, raw):
    offset = 0
    while offset < len(raw):
        written = os.write(fd, raw[offset:])
        if written <= 0:
            _fail("guard_append_failed")
        offset += written


def _sync_directory(path):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(path, _flags(flags))
    try:
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            _fail("unsafe_guard_directory")
        os.fsync(fd)
    finally:
        os.close(fd)


def _sync_ancestors(path):
    # A previous initialization could have failed while synchronizing a newly
    # created directory. Seeing its file again does not prove that pathname was
    # durable. Commit the names too before allowing a subsequent device write.
    while True:
        _sync_directory(path)
        if path.parent == path:
            return
        path = path.parent


def _initialize(path, entry_id, binding, event, allow_create):
    try:
        return _load(path, entry_id, binding)
    except FileNotFoundError:
        if not allow_create:
            _fail("guard_file_missing")
    missing, parent = [], path.parent
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    for directory in reversed(missing):
        directory.mkdir(mode=0o700, exist_ok=True)
    try:
        fd = os.open(
            path, _flags(os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_EXCL), 0o600
        )
    except FileExistsError:
        return _load(path, entry_id, binding)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = _checked_file(fd)
        raw = _line(event)
        state = _replay(raw, entry_id, binding, (info.st_dev, info.st_ino))
        _write_all(fd, raw)
        os.fsync(fd)
        _sync_directory(path.parent)
        for directory in missing:
            _sync_directory(directory.parent)
        return state
    finally:
        os.close(fd)


def _verify_current(path, entry_id, binding, expected):
    if _load(path, entry_id, binding) != expected:
        _fail("guard_snapshot_changed")
    return expected


def _append(path, entry_id, binding, expected, event, reserve_resolution, marker_valid):
    # The marker is independent of the ledger. Verify both on the same
    # executor job before committing either a pending or a terminal event.
    _require_marker(marker_valid)
    fd = os.open(path, _flags(os.O_RDWR | os.O_APPEND))
    try:
        _checked_file(fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data, identity = _read(fd)
        actual = _replay(data, entry_id, binding, identity)
        if (
            identity != expected.identity
            or actual.size != expected.size
            or actual.sha256 != expected.sha256
        ):
            _fail("guard_snapshot_changed")
        raw = _line(event)
        reserved_lines = 1 if reserve_resolution else 0
        if (
            actual.sequence + 1 + reserved_lines > MAX_EVENTS
            or actual.size + len(raw) + reserved_lines * MAX_LINE_BYTES > MAX_BYTES
        ):
            _fail("guard_limit_reached")
        state = _replay(data + raw, entry_id, binding, identity)
        _write_all(fd, raw)
        os.fsync(fd)
        _sync_ancestors(path.parent.resolve())
        return state
    finally:
        os.close(fd)


class T300WriteGuard:
    """Serialize and durably retain one unresolved command intent.

    ``ready`` means loaded and healthy, not permission to write: ``pending``
    inhibits another arm. Events are never replayed to a device or discarded.
    Executor cancellation waits for owned disk I/O, adopts its successful state,
    then propagates cancellation. Any I/O uncertainty makes the guard unready.
    """

    def __init__(
        self,
        path,
        entry_id,
        *,
        binding,
        executor=asyncio.to_thread,
        require_existing=False,
        marker_valid=None,
    ):
        if not isinstance(entry_id, str) or not _ENTRY.fullmatch(entry_id):
            _fail("invalid_guard_entry_id")
        if type(require_existing) is not bool or not callable(executor):
            _fail("invalid_guard_configuration")
        if marker_valid is not None and not callable(marker_valid):
            _fail("invalid_guard_configuration")
        self._marker_valid = marker_valid
        self._path, self._entry_id = Path(path), entry_id
        self._binding = _binding(binding)
        self._executor, self._require_existing = executor, require_existing
        self._lock = asyncio.Lock()
        self._attempted = self._healthy = False
        self._state: _State | None = None
        self.error_code: str | None = None

    @property
    def ready(self):
        return self._healthy and self._state is not None

    @property
    def entry_id(self):
        """Expose the immutable config-entry identity used by every event."""
        return self._entry_id

    @property
    def binding(self):
        """Expose a defensive copy for owner/endpoint pairing checks."""
        return copy.deepcopy(self._binding)

    @property
    def pending(self):
        return copy.deepcopy(self._state.pending) if self._state is not None else None

    def _event(self, kind, *, operation_id=None, intent=None, result=None):
        previous = self.pending
        version = 2 if intent and intent["capability"] == CLOCK_MINUTE else 1
        if result is not None and previous:
            version = previous["version"]
        return {
            "version": version,
            "sequence": self._state.sequence + 1 if self._state else 1,
            "entry_id": self._entry_id,
            "binding": copy.deepcopy(self._binding),
            "kind": kind,
            "operation_id": operation_id,
            "recorded_utc": datetime.now(UTC).isoformat(),
            "recorded_monotonic_ns": time.monotonic_ns(),
            "intent": intent,
            "result": result,
        }

    async def _io(self, function, *args):
        cancelled = False
        try:
            task = asyncio.ensure_future(self._executor(function, *args))
            while not task.done():
                try:
                    # Cancelling the waiter must not cancel the disk operation.
                    # Retrieve failures once below, even when cancellation races
                    # a failing append. A cancelled shield can report the same
                    # failure to HA's loop exception handler before we adopt it.
                    await asyncio.wait((task,))
                except asyncio.CancelledError:
                    cancelled = True
            state = task.result()
        except asyncio.CancelledError:
            self._healthy = False
            self.error_code = "guard_io_cancelled"
            raise
        except Exception as error:
            self._healthy = False
            self.error_code = (
                error.code
                if isinstance(error, WriteGuardError)
                else "guard_file_missing"
                if isinstance(error, FileNotFoundError)
                else "guard_io_failed"
            )
            if cancelled:
                raise asyncio.CancelledError from None
            raise WriteGuardError(self.error_code) from None
        self._state, self._healthy, self.error_code = state, True, None
        if cancelled:
            raise asyncio.CancelledError

    async def initialize(self):
        async with self._lock:
            if self._attempted:
                if not self.ready:
                    _fail("guard_not_ready")
                return
            self._attempted = True
            await self._io(
                _initialize,
                self._path,
                self._entry_id,
                self._binding,
                self._event("initialized"),
                not self._require_existing,
            )

    async def verify_current(self):
        """Refuse a missing or superseded ledger without adopting a new snapshot."""
        async with self._lock:
            if not self.ready:
                _fail("guard_not_ready")
            await self._io(
                _verify_current, self._path, self._entry_id, self._binding, self._state
            )

    async def reload(self):
        """Recover complete appends to the known ledger without losing its prefix."""
        async with self._lock:
            self._attempted = True
            await self._io(
                _load,
                self._path,
                self._entry_id,
                self._binding,
                self._state,
                self._marker_valid,
            )

    async def arm(self, intent):
        checked = _intent(intent)
        if checked["capability"] == CLOCK_MINUTE and checked["source_id"] == SOURCE_ID:
            _fail("guard_clock_write_retired")
        async with self._lock:
            if not self.ready:
                _fail("guard_not_ready")
            if self._state.pending is not None:
                _fail("guard_write_pending")
            token = uuid.uuid4().hex
            event = self._event("pending", operation_id=token, intent=checked)
            await self._io(
                _append,
                self._path,
                self._entry_id,
                self._binding,
                self._state,
                event,
                True,
                self._marker_valid,
            )
            return token

    async def resolve(self, operation_id, result, *, kind="verified"):
        if kind not in ("verified", "reconciled"):
            _fail("invalid_guard_resolution_kind")
        _operation_id(operation_id)
        async with self._lock:
            if not self.ready:
                _fail("guard_not_ready")
            pending = self._state.pending
            if pending is None or pending["operation_id"] != operation_id:
                _fail("guard_resolution_token_mismatch")
            if (
                pending["intent"]["capability"] == CLOCK_MINUTE
                and pending["intent"]["source_id"] == SOURCE_ID
                and kind != "reconciled"
            ):
                _fail("guard_clock_reconciliation_required")
            checked = _result(result, pending, kind)
            event = self._event(kind, operation_id=operation_id, result=checked)
            await self._io(
                _append,
                self._path,
                self._entry_id,
                self._binding,
                self._state,
                event,
                False,
                self._marker_valid,
            )
