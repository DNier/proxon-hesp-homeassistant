"""One durable P2 calendar reservation per entry. Never replay a clock SET."""

import asyncio
import re
from dataclasses import dataclass, fields, replace
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.util.file import WriteError

from .const import CONF_PROFILE, DOMAIN, PROFILE
from .hesp.calendar import calendar_payload
from .p2_journal import load_record, save_record

DAILY_SOURCES = ("initial", "dst", "scheduled_button")
_SOURCES = (*DAILY_SOURCES, "manual", "reconnect")
_LOCKS = f"{DOMAIN}.clock_journal_locks"
_ERRORS = (OSError, ValueError, TypeError, WriteError, RuntimeError, OverflowError)


def _identity(entry) -> tuple[str, str, str, int]:
    host, port = entry.data.get(CONF_HOST), entry.data.get(CONF_PORT)
    if (
        entry.data.get(CONF_PROFILE) != PROFILE
        or not isinstance(entry.entry_id, str)
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", entry.entry_id)
        or not isinstance(entry.unique_id, str)
        or not entry.unique_id
        or not isinstance(host, str)
        or not host.strip()
        or type(port) is not int
        or not 1 <= port <= 65535
    ):
        raise ValueError("Invalid calendar binding")
    return entry.entry_id, entry.unique_id, host, port


@dataclass(frozen=True)
class ClockRecord:
    """An interrupted update stays unconfirmed even after passive resolution."""

    entry_id: str
    unique_id: str
    host: str
    port: int
    operation_id: str
    target: str
    source: str
    automatic_day: str | None
    status: str = "unconfirmed"
    resolved: bool = False
    automatic_paused: bool = True

    @property
    def unresolved(self) -> bool:
        return self.status == "unconfirmed" and not self.resolved

    def matches(self, entry) -> bool:
        try:
            return _identity(entry) == (
                self.entry_id,
                self.unique_id,
                self.host,
                self.port,
            )
        except AttributeError, ValueError:
            return False

    def validate(self) -> None:
        local = datetime.fromisoformat(self.target)
        calendar_payload(local)
        if (
            local.isoformat() != self.target
            or type(self.port) is not int
            or not re.fullmatch(r"[0-9a-f]{32}", self.operation_id)
            or self.source not in _SOURCES
            or self.status not in ("confirmed", "unconfirmed", "aborted")
            or type(self.resolved) is not bool
            or type(self.automatic_paused) is not bool
            or (self.unresolved and not self.automatic_paused)
            or (self.status == "confirmed" and self.automatic_paused)
            or (self.resolved and self.status != "unconfirmed")
            or (
                self.automatic_day is not None
                and date.fromisoformat(self.automatic_day).isoformat()
                != self.automatic_day
            )
            or (
                self.source in DAILY_SOURCES
                and self.automatic_day != local.date().isoformat()
            )
        ):
            raise ValueError("Invalid calendar record")


def _load(path: Path) -> ClockRecord | None:
    data = load_record(path)
    return parse_record(data) if data is not None else None


def parse_record(data: dict) -> ClockRecord:
    # Older passive resolutions only established a readable clock. They
    # did not prove that the two clocks were back in agreement.
    data.setdefault("automatic_paused", data.get("status") == "unconfirmed")
    if data.keys() != {f.name for f in fields(ClockRecord)}:
        raise ValueError("Incomplete calendar record")
    record = ClockRecord(**data)
    record.validate()
    return record


def _save(path: Path, previous: ClockRecord | None, record: ClockRecord) -> None:
    record.validate()
    if _load(path) != previous:
        raise ValueError("Calendar record changed")
    save_record(path, previous, record)


class ClockJournal:
    """Serialize replacements across reloads and settle disk I/O before cancellation."""

    def __init__(self) -> None:
        self.record: ClockRecord | None = None
        self.error = False
        self._entry = None
        self._binding = None
        self._owned = None
        self._previous_pause = False

    @property
    def blocked(self) -> bool:
        return self.error or (self.record is not None and self.record.unresolved)

    @property
    def automatic_paused(self) -> bool:
        """A readable but still offset clock cannot rearm automatic writes."""
        return self.error or (self.record is not None and self.record.automatic_paused)

    @property
    def _automatic_day(self) -> str | None:
        """Include a reconnect saved before it counted toward the daily limit."""
        record = self.record
        if record is None:
            return None
        if record.source == "reconnect":
            # Keep the original record intact for the next compare-and-save.
            day = datetime.fromisoformat(record.target).date().isoformat()
            return max(record.automatic_day or "", day)
        return record.automatic_day

    def automatic_attempted(self, target: datetime) -> bool:
        """Do not follow an automatic correction with an initial or DST attempt."""
        day = self._automatic_day
        return day is not None and day >= target.date().isoformat()

    async def open(self, hass, entry) -> None:
        try:
            if self._entry is not None and (
                self._entry is not entry or self._hass is not hass
            ):
                raise ValueError("Calendar journal already bound")
            self._hass = hass
            self._entry = entry
            self._binding = self._owned = None
            identity = _identity(entry)
            self._path = Path(
                hass.config.path(DOMAIN, f"clock-{entry.entry_id}", "latest.json")
            )
            locks = hass.data.setdefault(_LOCKS, {})
            self._lock = locks.setdefault(entry.entry_id, asyncio.Lock())
            async with self._lock:
                stored = await hass.async_add_executor_job(_load, self._path)
                if _identity(entry) != identity or (
                    stored and not stored.matches(entry)
                ):
                    raise ValueError("Calendar binding changed")
                self.record = stored
                self._binding = identity
        except (*_ERRORS, AttributeError):
            self.error = True

    async def _commit(self, updated: ClockRecord) -> None:
        if self.error or self._binding is None or not updated.matches(self._entry):
            self.error = True
            raise ValueError("Calendar journal unavailable")
        if self._lock.locked():
            raise ValueError("Calendar journal busy")
        async with self._lock:
            cancelled = False
            try:
                job = self._hass.async_add_executor_job(
                    _save, self._path, self.record, updated
                )
                while not job.done():
                    try:
                        # Wait without cancelling the worker or reporting a
                        # delayed disk failure twice through HA's event loop.
                        await asyncio.wait((job,))
                    except asyncio.CancelledError:
                        cancelled = True
                job.result()
                self.record = updated
                if not updated.matches(self._entry):
                    raise ValueError("Calendar binding changed")
            except _ERRORS as exc:
                self.error = True
                raise ValueError("Calendar journal unavailable") from exc
            finally:
                if cancelled:
                    raise asyncio.CancelledError

    async def reserve(self, entry, target: datetime, source: str) -> None:
        """Persist the interlock before the caller can send the calendar frame."""
        if self.blocked:
            raise ValueError("Calendar update blocked")
        if source not in _SOURCES or not isinstance(target, datetime):
            raise ValueError("Invalid calendar reservation")
        calendar_payload(target)
        if source in DAILY_SOURCES and self.automatic_attempted(target):
            raise ValueError("Automatic calendar update already attempted")
        if source != "manual" and self.automatic_paused:
            raise ValueError("Previous calendar update not confirmed")
        if entry is not self._entry or self._binding is None:
            raise ValueError("Calendar journal not bound to this entry")
        day = self._automatic_day
        # A recovery consumes the scheduled opportunity too, but a new
        # independently observed outage remains eligible on the same day.
        if source != "manual":
            day = max(day or "", target.date().isoformat())
        record = ClockRecord(
            *self._binding,
            uuid4().hex,
            target.isoformat(),
            source,
            day,
        )
        if self._lock.locked():
            raise ValueError("Calendar journal busy")
        self._previous_pause = self.automatic_paused
        self._owned = record.operation_id
        await self._commit(record)

    async def finish(self, status: str) -> None:
        if (
            not self.record
            or not self.record.unresolved
            or self._owned != self.record.operation_id
            or status not in ("confirmed", "aborted")
        ):
            raise ValueError("No matching calendar operation")
        # A manual reservation may replace a passively resolved attempt.
        # Aborting before dispatch must not lift its automation interlock.
        await self._commit(
            replace(
                self.record,
                status=status,
                automatic_paused=status == "aborted" and self._previous_pause,
            )
        )

    async def resolve(self, *, aligned: bool = False) -> None:
        """Allow manual action first. Resume automatics only after agreement."""
        record = self.record
        if (
            type(aligned) is not bool
            or not record
            or not record.automatic_paused
            or not (record.unresolved or aligned)
        ):
            raise ValueError("No unresolved calendar operation")
        await self._commit(
            replace(
                record,
                resolved=record.status == "unconfirmed",
                automatic_paused=not aligned,
            )
        )
