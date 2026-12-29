"""Opt-in candidate reads and append-only receipts through the existing T300 owner.

These are register-word receipts, not an original RTU wire recording. Candidate
results remain diagnostic evidence; they do not create decoded HA entities.
"""

import asyncio
import json
import os
import stat
import time
from copy import copy, deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .t300_evidence import T300EvidenceRecorder

_RECOVERY = f"{DOMAIN}.t300_failed_captures"

# Named, source-backed hypotheses only. All addresses are zero-based; no scans.
# Cadences describe the earliest next attempt, not guaranteed sampling intervals.
CANDIDATES = {
    "legionella_config": (900, ((3, 25),)),
    "clock": (
        60,
        tuple((3, address) for address in range(200, 207)) * 2,
    ),
    "auxiliary_temperature": (30, ((4, 17),)),
    "valve_diagnostic": (30, ((4, 22),)),
    "defrost_diagnostic": (30, ((4, 19),)),
    "defrost_counter": (60, ((4, 65),)),
    "legionella_elapsed": (60, ((4, 59), (4, 60), (4, 59), (4, 60))),
    "valve_temperature_candidate": (30, ((4, 29),)),
    # Explicit direct-source settings, not ranges or GLT offset conversions.
    # These mostly static fields do not need a 30-second production poll.
    "d_settings": (3600, ((3, 3), (3, 6), (3, 9), (3, 10), (3, 11), (3, 12))),
    "pv_settings": (3600, ((3, 88), (3, 89), (3, 90), (3, 91))),
    "fan_settings": (3600, ((3, 4), (3, 5), (3, 50), (3, 92))),
    "thermal_settings": (
        3600,
        (
            (3, 26),
            (3, 27),
            (3, 28),
            (3, 29),
            (3, 30),
            (3, 31),
            (3, 35),
            (3, 52),
            (3, 65),
        ),
    ),
    "defrost_pressure_settings": (3600, ((3, 33), (3, 34))),
    "interface_settings": (3600, ((3, 24), (3, 51), (3, 81))),
    "serial_settings": (3600, ((3, 36), (3, 37), (3, 38))),
    "unassigned_heat_e": (60, ((4, 23),)),
    "alternate_target": (60, ((4, 79),)),
    "heater_counter": (300, ((4, 48),)),
}

# Each of these fields is an independent setting. One unsupported register may
# not hide every later source-backed field. Each is attempted at most once per
# due pass, using the existing owner; no application retry or reconnect is added.
INDEPENDENT_GROUPS = frozenset(
    {
        "d_settings",
        "pv_settings",
        "fan_settings",
        "thermal_settings",
        "defrost_pressure_settings",
        "interface_settings",
        "serial_settings",
    }
)


class _Changed(OSError):
    """The previous batch no longer identifies the file at this path."""


@dataclass(frozen=True, slots=True)
class _Journal:
    path: Path
    device: int
    inode: int
    size: int
    modified: int
    changed: int

    @classmethod
    def inspect(cls, path: Path, info: os.stat_result):
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise _Changed
        return cls(
            path,
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    def check(self) -> None:
        try:
            current = self.inspect(self.path, self.path.lstat())
        except OSError:
            raise _Changed from None
        if current != self:
            raise _Changed


def _append(
    path: Path, rows: list[dict], previous: _Journal | None, *, create=False
) -> _Journal:
    """Only acknowledge a batch synced to the original, still named file."""
    data = b"".join(
        (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        for row in rows
    )
    if previous is not None:
        previous.check()
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    elif previous is None:
        raise _Changed
    flags = os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    flags |= os.O_CREAT | os.O_EXCL if create else os.O_APPEND
    with os.fdopen(os.open(path, flags, 0o600), "ab") as handle:
        fd = handle.fileno()
        before = _Journal.inspect(path, os.fstat(fd))
        if (create and before.size) or (not create and before != previous):
            raise _Changed
        before.check()
        handle.write(data)
        handle.flush()
        os.fsync(fd)
        after = _Journal.inspect(path, os.fstat(fd))
        if after.size != before.size + len(data):
            raise _Changed
        after.check()
        if create and previous is not None:
            previous.check()
        return after


def forget_failed_capture(hass: HomeAssistant, entry_id: str) -> None:
    hass.data.get(_RECOVERY, {}).pop(entry_id, None)


class T300Acquisition:
    """Bound the session and journal receipts without owning a network client."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        operation_lock: asyncio.Lock | None = None,
        unit_id: int = 20,
        reference_read_only: bool = False,
        control_strategy: str | None = None,
    ) -> None:
        self.hass = hass
        self.recorder = T300EvidenceRecorder(
            max_entries=100_000,
            max_bytes=64 * 1024**2,
            reference_read_only=reference_read_only,
            control_strategy=control_strategy,
        )
        self.candidates: tuple[str, ...] = ()
        self.results: dict[str, dict] = {}
        self._next_due: dict[str, float] = {}
        self._path: Path | None = None
        self._journal: _Journal | None = None
        self._binding: dict | None = None
        self._recovered: dict | None = None
        self._journal_sequence = 0
        self._journal_lock = asyncio.Lock()
        self._lifecycle_lock = asyncio.Lock()
        self._operation_lock = operation_lock or asyncio.Lock()
        self._unit_id = unit_id
        self._journal_error: str | None = None
        self._footer_written = False
        self._timer: asyncio.TimerHandle | None = None
        self._stop_reason: str | None = None

    def bind(self, entry_id: str, binding: dict) -> None:
        """Recover only a stopped export, never a timer, owner or active poll."""
        self._binding = binding
        saved = self.hass.data.get(_RECOVERY, {}).get(entry_id)
        if saved is not None and saved[0] == binding:
            self.recorder = copy(saved[1])
            self._recovered = saved[2]
            self._journal_error = self._recovered["journal_error"]

    def retain_failure(self, entry_id: str) -> None:
        """Keep one bounded in-memory recovery per entry through a reload."""
        if self._binding is None or not self._journal_error or self.recording:
            return
        summary = self.summary()
        if summary["capture_id"] and (
            summary["record_count"] or summary["candidate_results"]
        ):
            self.hass.data.setdefault(_RECOVERY, {})[entry_id] = (
                self._binding,
                copy(self.recorder),
                summary,
            )

    async def start(
        self, duration_seconds: int, candidates: list[str], *, replace: bool = False
    ) -> dict:
        async with self._lifecycle_lock:
            return await self._start(duration_seconds, candidates, replace=replace)

    async def _start(
        self, duration_seconds: int, candidates: list[str], *, replace: bool
    ) -> dict:
        if (
            not isinstance(candidates, list)
            or any(
                not isinstance(key, str) or key not in CANDIDATES for key in candidates
            )
            or len(candidates) != len(set(candidates))
        ):
            raise ValueError("invalid_t300_candidates")
        if self.recorder.uses_reference_blocks and candidates:
            raise ValueError("reference_candidates_disabled")
        # A previous journal must be flushed before replacing its memory view.
        await self.flush()
        if self._journal_error:
            # Keep memory receipts available for paged recovery after a disk error.
            raise ValueError("t300_journal_failed")
        # start() allocates fresh record buffers. Keep the old ones exportable
        # throughout header creation, including disk-full and cancellation.
        staged = copy(self.recorder)
        capture_id = staged.start(duration_seconds, replace=replace)["capture_id"]
        path = Path(self.hass.config.path(DOMAIN, f"t300-{capture_id}.jsonl"))
        header = self._header(staged, path, candidates)
        try:
            cancelled = await self._write_executor(
                self._create_journal, path, header, self._journal
            )
        except OSError as err:
            self._journal_error = (
                "journal_changed"
                if isinstance(err, _Changed)
                else "journal_create_failed"
            )
            raise ValueError("t300_journal_failed") from None
        self.recorder = staged
        self._path = path
        self.candidates = tuple(candidates)
        self.results = {}
        self._next_due = {}
        self._journal_sequence = 0
        self._journal_error = None
        self._footer_written = False
        self._stop_reason = None
        if cancelled:
            await self._stop("start_cancelled")
            raise asyncio.CancelledError
        self._timer = asyncio.get_running_loop().call_later(
            duration_seconds, self._duration_reached, capture_id
        )
        return self.summary()

    @staticmethod
    def _create_journal(
        path: Path, summary: dict, previous: _Journal | None
    ) -> _Journal:
        return _append(
            path, [{"kind": "session_start", **summary}], previous, create=True
        )

    async def _write_executor(self, function, *args) -> bool:
        """Settle a dispatched write before releasing its owner on cancellation."""
        future = self.hass.async_add_executor_job(function, *args)
        cancelled = False
        while not future.done():
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                cancelled = True
        self._journal = future.result()
        return cancelled

    def _duration_reached(self, capture_id: str) -> None:
        if self.recorder.status()["capture_id"] != capture_id:
            return
        self._timer = None
        self.hass.async_create_task(self._stop_at_deadline(capture_id))

    async def _stop_at_deadline(self, capture_id: str) -> None:
        async with self._operation_lock:
            async with self._lifecycle_lock:
                if self.recorder.status()["capture_id"] == capture_id:
                    await self._stop("duration_limit")

    @property
    def recording(self) -> bool:
        return self.recorder.status()["status"] == "recording"

    def due(self) -> list[tuple[str, tuple[tuple[int, int], ...]]]:
        if not self.recording:
            return []
        now = time.monotonic()
        due = []
        for key in self.candidates:
            interval, reads = CANDIDATES[key]
            if now >= self._next_due.get(key, 0):
                self._next_due[key] = now + interval
                due.append((key, reads))
        return due

    def candidate_result(self, key: str, words: list[int], error: str | None) -> None:
        self.results[key] = {
            "observed_at_utc": datetime.now(UTC).isoformat(),
            "raw_words": list(words),
            "error": error,
            "interpretation": "unconfirmed_candidate",
        }

    def _header(self, recorder, path, candidates) -> dict:
        return {
            **recorder.status(),
            "unit_id": self._unit_id,
            "profile": "t300_v38_modbus",
            "source": "existing_ha_t300_owner",
            "candidate_groups": list(candidates),
            "candidate_results": {},
            "journal_file": path.name if path else None,
            "journal_last_sequence": 0,
            "journal_error": None,
            "stop_reason": None,
            "wire_frames_available": False,
        }

    def summary(self) -> dict:
        if self._recovered is not None:
            return deepcopy(self._recovered)
        status = self._header(self.recorder, self._path, self.candidates)
        return {
            **status,
            "candidate_results": {
                key: {**value, "raw_words": list(value["raw_words"])}
                for key, value in self.results.items()
            },
            "journal_last_sequence": self._journal_sequence,
            "journal_error": self._journal_error,
            "stop_reason": self._stop_reason
            or (status["status"] if not status["active"] else None),
        }

    async def flush(self) -> None:
        """Append only new records; any I/O failure ends acquisition explicitly."""
        async with self._journal_lock:
            if self._path is None or self._journal_error:
                return
            while True:
                batch = self.recorder.records_since(self._journal_sequence, limit=1000)
                rows = [{"kind": "receipt", **row} for row in batch["records"]]
                if rows:
                    try:
                        cancelled = await self._write_executor(
                            _append, self._path, rows, self._journal
                        )
                    except OSError:
                        self.recorder.stop()
                        self._journal_error = "journal_append_failed"
                        self._stop_reason = "journal_error"
                        self._cancel_timer()
                        return
                    self._journal_sequence = batch["next_sequence"]
                    if cancelled:
                        raise asyncio.CancelledError
                if not batch["has_more"]:
                    break
            if not self.recording and not self._footer_written:
                self._cancel_timer()
                try:
                    cancelled = await self._write_executor(
                        _append,
                        self._path,
                        [{"kind": "session_stop", **self.summary()}],
                        self._journal,
                    )
                except OSError:
                    self._journal_error = "journal_footer_failed"
                    return
                self._footer_written = True
                if cancelled:
                    raise asyncio.CancelledError

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    async def stop(self, reason: str = "manual") -> dict:
        async with self._lifecycle_lock:
            return await self._stop(reason)

    async def _stop(self, reason: str) -> dict:
        self._cancel_timer()
        if (
            self._footer_written
            and reason == "entry_unload"
            and self._journal is not None
        ):
            try:
                await self.hass.async_add_executor_job(self._journal.check)
            except OSError:
                self._journal_error = "journal_changed"
            return self.summary()
        status = self.recorder.status()
        self._stop_reason = (
            status["status"]
            if status["status"] in {"duration_limit", "entry_limit", "byte_limit"}
            else reason
        )
        self.recorder.stop()
        await self.flush()
        return self.summary()
