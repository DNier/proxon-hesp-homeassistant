"""One durable P2 interlock per config entry. Never replay a stored command."""

import asyncio
import re
from dataclasses import dataclass, fields, replace
from pathlib import Path
from uuid import uuid4

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.util.file import WriteError

from .const import CONF_PROFILE, DOMAIN, PROFILE
from .hesp.bde_preset import PresetChange
from .hesp.bde_transaction import FEEDBACK_FIELDS, BdeTransaction
from .hesp.decoder import BDE_PRESET_MENU, BDE_TARGETS, ECO_LEVELS, MODES
from .p2_journal import load_record, save_record

_PERMISSIONS = ("ptc", "cooling")


@dataclass(frozen=True)
class Intent:
    """A reservation is potentially effective after any unclean shutdown."""

    entry_id: str
    unique_id: str
    host: str
    port: int
    operation_id: str
    key: str
    requested: str | bool | int | float
    previous: str | bool | int | float | None
    status: str = "unconfirmed"
    missing_confirmation: str | None = "unknown"
    resolution: str | None = None
    observed: str | bool | int | float | None = None
    conflict: str | None = None

    @property
    def unresolved(self) -> bool:
        return self.status == "unconfirmed" and self.resolution is None

    def matches(self, entry) -> bool:
        return (
            entry.entry_id == self.entry_id
            and entry.unique_id == self.unique_id
            and entry.data.get(CONF_PROFILE) == PROFILE
            and entry.data.get(CONF_HOST) == self.host
            and entry.data.get(CONF_PORT) == self.port
        )

    def validate(self) -> None:
        # Reuse the exact type and value checks for both ends of a transition.
        if self.key in _PERMISSIONS:
            # A direct previous choice may arrive only after reservation.
            if (
                type(self.requested) is not bool
                or (self.previous is not None and type(self.previous) is not bool)
                or self.resolution not in (None, "panel")
            ):
                raise ValueError("Invalid permission reservation")
        elif self.key == "mode":
            if any(
                type(value) is not str or value not in MODES.values()
                for value in (self.previous, self.requested)
            ):
                raise ValueError("Invalid operating mode")
        elif self.key == "target":
            if any(
                type(value) is not float or value not in BDE_TARGETS
                for value in (self.previous, self.requested)
            ):
                raise ValueError("Invalid target temperature")
        elif self.key == "eco_level":
            BdeTransaction(self.key, self.requested, 0, previous_level=self.previous)
        elif self.key == "duration":
            PresetChange(self.previous, self.requested)
            # Regular traffic alone cannot prove a saved duration.
            if self.resolution is not None and (
                self.resolution != "panel" or self.observed not in BDE_PRESET_MENU
            ):
                raise ValueError("No qualified duration recovery")
        else:
            BdeTransaction(self.key, self.previous, 0)
            BdeTransaction(self.key, self.requested, 0)
        if (
            (
                self.previous == self.requested
                and not (self.key in _PERMISSIONS and self.status != "confirmed")
            )
            or not isinstance(self.unique_id, str)
            or not self.unique_id
            or not isinstance(self.host, str)
            or not self.host
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
            or not re.fullmatch(r"[a-f0-9]{32}", self.operation_id)
            or (
                self.status not in ("aborted", "confirmed", "unconfirmed")
                and not (
                    self.key in _PERMISSIONS
                    and self.status == "unchanged"
                    and self.previous in (None, self.requested)
                    and self.conflict is None
                )
            )
            or (
                self.conflict is not None
                and (self.status == "confirmed" or self.conflict not in FEEDBACK_FIELDS)
            )
            or self.missing_confirmation
            not in (None, "unknown", "acknowledgement", "readback", "cyclic_values")
            or (self.status == "unconfirmed") != (self.missing_confirmation is not None)
            or self.resolution not in (None, "passive", "manual", "panel")
            or (self.resolution is None) != (self.observed is None)
            or (
                self.resolution is not None
                and (
                    self.status != "unconfirmed"
                    or type(self.observed) is not type(self.requested)
                    or (self.key == "mode" and self.observed not in MODES.values())
                    or (self.key == "eco_level" and self.observed not in ECO_LEVELS)
                    or (self.key == "target" and self.observed not in BDE_TARGETS)
                    or (self.resolution in ("manual", "panel"))
                    != (self.key in ("eco_level", "duration", *_PERMISSIONS))
                )
            )
        ):
            raise ValueError("Invalid panel record")


def _load(path: Path) -> Intent | None:
    data = load_record(path)
    return parse_record(data) if data is not None else None


def parse_record(data: dict) -> Intent:
    # Older records predate the optional signal name. Keep the original
    # outcome and all mandatory interlock fields, without rewriting files.
    data.setdefault("conflict", None)
    if data.keys() != {item.name for item in fields(Intent)}:
        raise ValueError("Incomplete panel record")
    record = Intent(**data)
    record.validate()
    return record


def _save(path: Path, previous: Intent | None, updated: Intent) -> None:
    updated.validate()
    if _load(path) != previous:
        raise ValueError("Panel record changed")
    save_record(path, previous, updated)


class BdeJournal:
    """Storage failures inhibit further writes, never passive reception."""

    def __init__(self) -> None:
        self.record: Intent | None = None
        self.error = False
        self._path: Path | None = None

    @property
    def blocked(self) -> bool:
        return self.error or (self.record is not None and self.record.unresolved)

    async def open(self, hass, entry) -> None:
        self._hass = hass
        try:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", entry.entry_id):
                raise ValueError("Invalid entry ID")
            self._path = Path(
                hass.config.path(DOMAIN, f"bde-{entry.entry_id}", "latest.json")
            )
            record = await hass.async_add_executor_job(_load, self._path)
            if record and record.entry_id != entry.entry_id:
                raise ValueError("Unexpected panel record")
            self.record = record
        except OSError, ValueError, TypeError, RecursionError:
            self.error = True

    async def _commit(self, updated: Intent) -> None:
        if self._path is None or self.error:
            self.error = True
            raise ValueError("Panel record unavailable")
        # A cancelled service must not race a later reload with an in-flight
        # filesystem write. Finish the I/O before releasing ownership.
        job = self._hass.async_add_executor_job(_save, self._path, self.record, updated)
        cancelled = False
        try:
            while not job.done():
                try:
                    # Keep the executor job independent of each cancelled
                    # waiter. Only result() below should consume a disk error.
                    await asyncio.wait((job,))
                except asyncio.CancelledError:
                    cancelled = True
            job.result()
            self.record = updated
        except (OSError, ValueError, TypeError, WriteError, RecursionError) as err:
            self.error = True
            raise ValueError("Panel record unavailable") from err
        finally:
            if cancelled:
                raise asyncio.CancelledError

    async def reserve(self, entry, key, value, previous) -> None:
        if self.blocked:
            raise ValueError("Unresolved panel command")
        intent = Intent(
            entry.entry_id,
            entry.unique_id,
            entry.data[CONF_HOST],
            entry.data[CONF_PORT],
            uuid4().hex,
            key,
            value,
            previous,
        )
        await self._commit(intent)

    async def finish(
        self,
        status: str,
        missing: str | None,
        *,
        conflict: str | None = None,
        permission_baseline: bool | None = None,
    ) -> None:
        assert self.record is not None and self.record.unresolved
        record = self.record
        if permission_baseline is not None:
            if (
                record.key not in _PERMISSIONS
                or type(permission_baseline) is not bool
                or record.previous not in (None, permission_baseline)
            ):
                raise ValueError("Inconsistent panel permission baseline")
            record = replace(record, previous=permission_baseline)
        if (
            record.key in _PERMISSIONS
            and status == "confirmed"
            and record.previous is None
        ):
            raise ValueError("Missing panel permission baseline")
        await self._commit(
            replace(
                record,
                status=status,
                missing_confirmation=missing,
                conflict=conflict,
            )
        )

    async def resolve(self, method: str, observed) -> None:
        assert self.record is not None and self.record.unresolved
        await self._commit(replace(self.record, resolution=method, observed=observed))
