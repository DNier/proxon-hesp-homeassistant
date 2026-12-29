"""Explicit strict-owner preparation; never enabled by read-only setup.

Preparation performs local storage I/O only. The caller must unload the former
owner before ``async_start`` and use the returned port for every read and write.
Neither preparation, disabling controls nor closing an owner resolves a pending
intent. The separate marker and monotonic config-entry option prevent silent
ledger recreation; they are not protection against hostile storage changes.
"""

import asyncio
import copy
import json
import os
import re
import stat
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from homeassistant.const import CONF_HOST, CONF_PORT

from .const import (
    CONF_T300_CONTROL_GUARD_CREATED,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_UNIT_ID,
    DEFAULT_T300_UNIT_ID,
    DOMAIN,
    T300_BLOCK_CONTROLS,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_ESPHOME_TARGET,
)
from .journal_names import has_alias
from .t300_commands import WritePolicy
from .t300_permissions import configured_permissions, runtime_strategy
from .t300_strict_port import StrictPortConfig, T300StrictPort
from .t300_write_guard import T300WriteGuard, WriteGuardError
from .t300_write_plan import WriteRange

_LOCKS_KEY = f"{DOMAIN}.t300_control_setup_locks"
_MAX_MARKER_BYTES = 16_384
_ENTRY = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


class ControlSetupError(ValueError):
    """A stable refusal code without private paths or backend exception text."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class ControlSelectionError(ControlSetupError):
    """The prepared owner no longer matches the configured control rights."""


def _fail(code):
    raise ControlSetupError(code)


async def _finish(awaitable):
    """Drain owned disk/lifecycle work before propagating cancellation."""
    task = asyncio.ensure_future(awaitable)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    try:
        result = task.result()
    except Exception:
        if cancelled:
            raise asyncio.CancelledError from None
        raise
    if cancelled:
        raise asyncio.CancelledError
    return result


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail("invalid_t300_control_marker")
        result[key] = value
    return result


def _invalid_constant(_value):
    _fail("invalid_t300_control_marker")


def _flags(mode):
    if not hasattr(os, "O_NOFOLLOW"):
        _fail("t300_control_nofollow_unavailable")
    return mode | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | os.O_NONBLOCK


def _sync_directories(path):
    while True:
        fd = os.open(path, _flags(os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)))
        try:
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                _fail("unsafe_t300_control_directory")
            os.fsync(fd)
        finally:
            os.close(fd)
        if path.parent == path:
            return
        path = path.parent


def _read_marker(path, *, expected, sync):
    """Read only this integration's marker; never repair or move corruption."""
    try:
        fd = os.open(path, _flags(os.O_RDONLY))
    except FileNotFoundError:
        return None
    try:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or stat.S_IMODE(before.st_mode) != 0o600
            or not 1 <= before.st_size <= _MAX_MARKER_BYTES
        ):
            _fail("invalid_t300_control_marker")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            raw = handle.read(_MAX_MARKER_BYTES + 1)
        after = os.fstat(fd)
        if len(raw) != before.st_size or (before.st_size, before.st_mtime_ns) != (
            after.st_size,
            after.st_mtime_ns,
        ):
            _fail("t300_control_marker_changed")
        try:
            value = json.loads(
                raw, object_pairs_hook=_pairs, parse_constant=_invalid_constant
            )
        except ValueError, UnicodeError, RecursionError:
            _fail("invalid_t300_control_marker")
        if (
            type(value) is not dict
            or (expected is not None and value != expected)
            or type(value.get("format")) is not int
            or value.get("guard_created") is not True
            or type(value.get("binding")) is not dict
            or type(value["binding"].get("unit_id")) is not int
        ):
            _fail("t300_control_marker_mismatch")
        if sync:
            os.fsync(fd)
            _sync_directories(path.parent.resolve())
        return value, raw, (before.st_dev, before.st_ino)
    finally:
        os.close(fd)


def _marker(path, expected, sync=False):
    if expected is None:
        return False
    # This check also runs before first use when the entry flag may be absent.
    directory = path.parent
    ledger = f"t300-writes-{expected['entry_id']}.jsonl"
    if has_alias(directory.parent, directory.name) or has_alias(
        directory, path.name, ledger
    ):
        _fail("invalid_t300_control_marker")
    return _read_marker(path, expected=expected, sync=sync) is not None


def stored_marker(path, entry_id):
    """Keep the validated binding, bytes and file identity from one open."""
    from .t300_write_guard import _binding as validate_binding

    snapshot = _read_marker(path, expected=None, sync=False)
    if snapshot is None:
        _fail("t300_control_marker_mismatch")
    marker, raw, identity = snapshot
    if marker != {
        "format": 1,
        "entry_id": entry_id,
        "binding": marker["binding"],
        "guard_created": True,
    }:
        _fail("t300_control_marker_mismatch")
    return validate_binding(marker["binding"]), raw, identity


def stored_binding(path, entry_id):
    """Inspect an earlier owner's marker without touching its port or options."""
    return stored_marker(path, entry_id)[0]


def _exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _create_marker(path, data):
    # A failed save leaves its partial file in place, never a fresh-start signal.
    fd = os.open(path, _flags(os.O_WRONLY | os.O_CREAT | os.O_EXCL), 0o600)
    try:
        raw = (
            json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
        )
        offset = 0
        while offset < len(raw):
            written = os.write(fd, raw[offset:])
            if written <= 0:
                _fail("t300_control_marker_write_failed")
            offset += written
        os.fsync(fd)
        _sync_directories(path.parent.resolve())
    finally:
        os.close(fd)


def _checked_policy(policy):
    if type(policy) is not WritePolicy:
        _fail("invalid_t300_control_policy")
    if not policy.enabled:
        if policy.allowed_capabilities or policy.temperature_range is not None:
            _fail("invalid_t300_control_policy")
        return None
    if not policy.allowed_capabilities:
        _fail("empty_t300_control_policy")
    limits = policy.temperature_range
    if "target_temperature" in policy.allowed_capabilities:
        if (
            type(limits) is not WriteRange
            or not 5 <= limits.minimum <= limits.maximum <= 80
        ):
            _fail("missing_accepted_t300_temperature_range")
        limits = WriteRange(
            limits.minimum, limits.maximum, limits.step, limits.source_id
        )
    elif limits is not None:
        _fail("unused_t300_temperature_range")
    return WritePolicy(True, policy.allowed_capabilities, limits)


def _binding(entry, config):
    # Local import avoids setup/coordinator import cycles.
    from .t300_connection import command_guard_binding

    original = command_guard_binding(entry)
    if original != command_guard_binding(entry, port_config=config):
        _fail("t300_control_endpoint_mismatch")
    return original


def _opted_in(entry, policy) -> str | None:
    """Validate the selected permissions and return the port's reference mode."""
    try:
        strategy = runtime_strategy(entry.options)
    except ValueError:
        _fail("invalid_t300_control_policy")
    if strategy == T300_READ_ESPHOME_REFERENCE:
        _fail("t300_control_opt_in_required")
    control = T300_BLOCK_CONTROLS.get(strategy)
    if control == "combined":
        from .t300_connection import MENU_B_0038

        try:
            selected = configured_permissions(entry.options).settings
        except ValueError:
            _fail("invalid_t300_control_policy")
        # Menu B is the only control whose policy carries temperature limits.
        if policy.allowed_capabilities != selected or policy.temperature_range != (
            MENU_B_0038 if "target_temperature" in selected else None
        ):
            _fail("invalid_t300_control_policy")
        return control

    for capability in policy.allowed_capabilities:
        if capability == "target_temperature":
            if strategy != T300_READ_ESPHOME_TARGET:
                _fail("t300_control_opt_in_required")
        elif (
            capability != "legionella_config"
            or entry.options.get(CONF_T300_LEGIONELLA_CONTROL) is not True
        ):
            _fail("t300_control_opt_in_required")
    if control and policy.allowed_capabilities != {control}:
        _fail("invalid_t300_control_policy")
    return control


@dataclass(frozen=True, slots=True)
class PreparedControlOwner:
    """A stopped strict port and its persisted guard, bound to one endpoint."""

    port: T300StrictPort
    guard: T300WriteGuard
    policy: WritePolicy
    config: StrictPortConfig
    _hass: object
    _entry: object
    _marker_path: Path
    _marker_data: dict

    def _validate_current(self):
        try:
            control = _opted_in(self._entry, self.policy)
        except ControlSetupError as err:
            raise ControlSelectionError(err.code) from err
        if self.config.reference_control != control:
            raise ControlSelectionError("t300_control_owner_changed")
        if (
            self._hass.is_stopping
            or self.port.config != self.config
            or self.guard.binding != _binding(self._entry, self.config)
            or self._entry.options.get(CONF_T300_CONTROL_GUARD_CREATED) is not True
            or not self.guard.ready
        ):
            _fail("t300_control_owner_changed")

    async def async_start(self):
        """Connect explicitly after the caller has unloaded the former owner."""
        self._validate_current()
        valid = await _finish(
            self._hass.async_add_executor_job(
                _marker, self._marker_path, self._marker_data, True
            )
        )
        if not valid:
            _fail("t300_control_marker_missing")
        await self.guard.verify_current()
        # Disk verification yields to options/reconfigure/stop callbacks.
        self._validate_current()
        try:
            await self.port.start()
        except BaseException:
            await _finish(self.port.close())
            raise

    async def async_close(self):
        """Close this owner only; never modify its ledger or marker."""
        await _finish(self.port.close())

    async def async_reconnect_for_read(self, is_current):
        """Revalidate this owner and marker; reconnect without touching its guard."""
        self._validate_current()
        if not is_current():
            _fail("t300_control_owner_changed")
        valid = await _finish(
            self._hass.async_add_executor_job(
                _marker, self._marker_path, self._marker_data, True
            )
        )
        self._validate_current()
        if not valid or not is_current():
            _fail("t300_control_owner_changed")
        await self.guard.verify_current()
        self._validate_current()
        if not is_current():
            _fail("t300_control_owner_changed")
        await self.port.reconnect_for_read(is_current)
        self._validate_current()
        if not is_current():
            _fail("t300_control_owner_changed")


async def async_load_control_guard(hass, entry):
    """Load existing marked history for read-only reconciliation, never create it.

    A disabled option does not discard an unresolved intent. Native read-only
    setup keeps its current connection and does not construct a strict writer.
    Missing, orphaned or corrupt history remains an error, never a fresh start.
    """
    if (
        entry.domain != DOMAIN
        or not isinstance(entry.entry_id, str)
        or not _ENTRY.fullmatch(entry.entry_id)
        or type(entry.options.get(CONF_T300_CONTROL_GUARD_CREATED, False)) is not bool
        or hass.is_stopping
    ):
        _fail("invalid_t300_control_entry")
    locks = hass.data.setdefault(_LOCKS_KEY, {})
    async with locks.setdefault(entry.entry_id, asyncio.Lock()):
        try:
            config = StrictPortConfig(
                entry.data[CONF_HOST].strip().lower(),
                entry.data[CONF_PORT],
                entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID),
            )
            binding = _binding(entry, config)
            marker_path = Path(
                hass.config.path(
                    DOMAIN, f"t300-write-guard-created-{entry.entry_id}.json"
                )
            )
            ledger = Path(
                hass.config.path(DOMAIN, f"t300-writes-{entry.entry_id}.jsonl")
            )
            expected = {
                "format": 1,
                "entry_id": entry.entry_id,
                "binding": copy.deepcopy(binding),
                "guard_created": True,
            }
            marker_present = await _finish(
                hass.async_add_executor_job(_marker, marker_path, expected, True)
            )
            ledger_present = await _finish(hass.async_add_executor_job(_exists, ledger))
            if not marker_present and not ledger_present:
                if entry.options.get(CONF_T300_CONTROL_GUARD_CREATED) is True:
                    _fail("t300_control_history_missing")
                return None
            if not marker_present or not ledger_present:
                _fail("t300_control_history_missing")
            guard = T300WriteGuard(
                ledger,
                entry.entry_id,
                binding=binding,
                executor=hass.async_add_executor_job,
                require_existing=True,
                marker_valid=partial(_marker, marker_path, expected),
            )
            await guard.initialize()
            if hass.is_stopping or guard.binding != _binding(entry, config):
                _fail("t300_control_owner_changed")
            return guard
        except ControlSetupError, WriteGuardError:
            raise
        except Exception:
            raise ControlSetupError("t300_control_setup_failed") from None


async def async_prepare_control_owner(hass, entry, policy):
    """Prepare only an explicitly opted-in owner, without any network I/O.

    The internal option is monotonic and must be retained by every options flow.
    A marker without that option is authoritative too (crash before entry save).
    Any orphan, corruption or binding mismatch requires operator investigation;
    this function never adopts, deletes, recreates or reconciles that history.
    """
    policy = _checked_policy(policy)
    if policy is None:
        return None
    if (
        entry.domain != DOMAIN
        or not isinstance(entry.entry_id, str)
        or not _ENTRY.fullmatch(entry.entry_id)
        or type(entry.options.get(CONF_T300_CONTROL_GUARD_CREATED, False)) is not bool
        or hass.is_stopping
    ):
        _fail("invalid_t300_control_entry")
    reference_control = _opted_in(entry, policy)
    locks = hass.data.setdefault(_LOCKS_KEY, {})
    lock = locks.setdefault(entry.entry_id, asyncio.Lock())
    async with lock:
        try:
            config = StrictPortConfig(
                entry.data[CONF_HOST].strip().lower(),
                entry.data[CONF_PORT],
                entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID),
                reference_control=reference_control,
                allowed_settings=policy.allowed_capabilities
                if reference_control == "combined"
                else None,
            )
            binding = _binding(entry, config)
            marker_path = Path(
                hass.config.path(
                    DOMAIN, f"t300-write-guard-created-{entry.entry_id}.json"
                )
            )
            ledger = Path(
                hass.config.path(DOMAIN, f"t300-writes-{entry.entry_id}.jsonl")
            )
            data = {
                "format": 1,
                "entry_id": entry.entry_id,
                "binding": copy.deepcopy(binding),
                "guard_created": True,
            }
            marker_present = await _finish(
                hass.async_add_executor_job(_marker, marker_path, data, True)
            )
            ledger_present = await _finish(hass.async_add_executor_job(_exists, ledger))
            if marker_present != ledger_present or (
                entry.options.get(CONF_T300_CONTROL_GUARD_CREATED) is True
                and not marker_present
            ):
                _fail("t300_control_history_missing")
            guard = T300WriteGuard(
                ledger,
                entry.entry_id,
                binding=binding,
                executor=hass.async_add_executor_job,
                require_existing=marker_present,
                marker_valid=partial(_marker, marker_path, data),
            )
            await guard.initialize()
            if not marker_present:
                await _finish(
                    hass.async_add_executor_job(_create_marker, marker_path, data)
                )
                if not await _finish(
                    hass.async_add_executor_job(_marker, marker_path, data, True)
                ):
                    _fail("t300_control_marker_missing")
            if entry.options.get(CONF_T300_CONTROL_GUARD_CREATED) is not True:
                hass.config_entries.async_update_entry(
                    entry,
                    options={**entry.options, CONF_T300_CONTROL_GUARD_CREATED: True},
                )
            return PreparedControlOwner(
                T300StrictPort(config),
                guard,
                policy,
                config,
                hass,
                entry,
                marker_path,
                data,
            )
        except ControlSetupError, WriteGuardError:
            raise
        except Exception:
            raise ControlSetupError("t300_control_setup_failed") from None
