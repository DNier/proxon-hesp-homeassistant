"""Do not let a recreated HA entry bypass another entry's unresolved work."""

import hashlib
import re
from ipaddress import IPv4Address, IPv6Address
from pathlib import Path

from homeassistant.helpers import issue_registry as ir

from . import bde_journal, clock_journal
from .const import CONF_PROFILE, DOMAIN, PROFILE, PROFILE_T300
from .endpoint import _HISTORY_BLOCKED, Endpoint, endpoint_key, overlaps
from .journal_names import has_alias
from .p2_journal import MARKER as PANEL_MARKER

_PANEL = re.compile(r"(bde|clock)-([A-Za-z0-9_-]{1,128})")
_MARKER = re.compile(r"t300-write-guard-created-([A-Za-z0-9_-]{1,128})\.json")
_LEDGER = re.compile(r"t300-writes-([A-Za-z0-9_-]{1,128})\.jsonl")
_INVALID = (OSError, ValueError, TypeError, RuntimeError, OverflowError)
_ALTERNATE_NAMES = tuple(
    (re.compile(pattern.pattern, re.IGNORECASE | re.ASCII), profile)
    for pattern, profile in (
        (_PANEL, PROFILE),
        (PANEL_MARKER, PROFILE),
        (_MARKER, PROFILE_T300),
        (_LEDGER, PROFILE_T300),
    )
)


def _tank_hashes(endpoint: Endpoint) -> set[str]:
    """Match the exact serial URLs used by command_guard_binding, without DNS."""
    host, port = endpoint
    if ":" in host:
        names = {f"[{host}]"}
    else:
        names = {host}
        try:
            address = IPv4Address(host)
        except ValueError:
            pass
        else:
            names.add(f"[{IPv6Address(f'::ffff:{address}')}]")
    return {
        hashlib.sha256(f"socket://{name}:{port}".encode("ascii")).hexdigest()
        for name in names
    }


def _tank_pending(root, owner, endpoint):
    from .t300_control_setup import stored_binding
    from .t300_write_guard import inspect_history

    marker = root / f"t300-write-guard-created-{owner}.json"
    ledger = root / f"t300-writes-{owner}.jsonl"
    targets = _tank_hashes(endpoint)
    try:
        marked = stored_binding(marker, owner)
    except _INVALID:
        marked = None
    try:
        binding, pending = inspect_history(ledger, owner)
    except _INVALID:
        if marked is None:
            raise
        return marked["endpoint_sha256"] in targets
    # A missing partner is a fault for the identifiable endpoint. If a
    # partial restore paired two devices, neither assignment is safe.
    if binding != marked:
        return binding["endpoint_sha256"] in targets or (
            marked is not None and marked["endpoint_sha256"] in targets
        )
    # Reserve the gateway even if someone changes the profile or Modbus unit.
    return pending and binding["endpoint_sha256"] in targets


def _panel_pending(path, kind, owner, endpoint):
    loader = bde_journal if kind == "bde" else clock_journal
    record = loader._load(path / "latest.json")
    if record is None or record.entry_id != owner:
        raise ValueError("Unexpected panel history")
    bound = endpoint_key({"host": record.host, "port": record.port})
    if bound is None:
        raise ValueError("Unknown panel binding")
    return record.unresolved and overlaps(endpoint, bound)


def _conflict(root: Path, endpoint: Endpoint, own, registered: set) -> bool:
    """Inspect known journal names only. Never adopt, rewrite or remove a file."""
    try:
        if has_alias(root.parent, root.name):
            return True
        try:
            root.lstat()
        except FileNotFoundError:
            return False
        if root.is_symlink() or not root.is_dir():
            return True
        tanks = set()
        for path in root.iterdir():
            # A partial restore may have lost the entire operation directory.
            # Let the same owner check its own marker, even after re-creation.
            if marker := PANEL_MARKER.fullmatch(path.name):
                if (marker[2], PROFILE) not in registered and not (
                    root / f"{marker[1]}-{marker[2]}"
                ).is_dir():
                    return True
                continue
            panel = _PANEL.fullmatch(path.name)
            tank = _MARKER.fullmatch(path.name) or _LEDGER.fullmatch(path.name)
            if not panel and not tank:
                # The owner's own loader rejects noncanonical names. Orphans
                # have no registered device left to enforce that interlock.
                for pattern, profile in _ALTERNATE_NAMES:
                    if alias := pattern.fullmatch(path.name):
                        if (alias.groups()[-1], profile) not in registered:
                            return True
                        break
                continue
            owner = panel[2] if panel else tank[1]
            profile = PROFILE if panel else PROFILE_T300
            if (owner, profile) == own:
                continue  # The entry's own loaders handle its lock and recovery.
            try:
                if panel:
                    if _panel_pending(path, panel[1], owner, endpoint):
                        return True
                elif owner not in tanks:
                    tanks.add(owner)
                    if _tank_pending(root, owner, endpoint):
                        return True
            except _INVALID:
                # If an entry still exists its configured endpoint is already
                # reserved. Do not disable other devices for its storage fault.
                # An unreadable orphan has no such independent assignment.
                if (owner, profile) not in registered:
                    return True
        return False
    except OSError:
        return True


async def async_foreign_history(hass, endpoint: Endpoint, entry) -> bool:
    registered = {
        (e.entry_id, e.data.get(CONF_PROFILE))
        for e in hass.config_entries.async_entries(DOMAIN, include_ignore=False)
    }
    return await hass.async_add_executor_job(
        _conflict,
        Path(hass.config.path(DOMAIN)),
        endpoint,
        (entry.entry_id, entry.data.get(CONF_PROFILE)) if entry else None,
        registered,
    )


def clear_history_warning(hass, entry) -> None:
    """Forget the entry-specific warning only. Preserve every device record."""
    hass.data.get(_HISTORY_BLOCKED, set()).discard(entry.entry_id)
    ir.async_delete_issue(hass, DOMAIN, f"endpoint_history_{entry.entry_id}")


async def async_check_history(hass, entry) -> None:
    """Restored entries can skip the setup form. Retain normal telemetry."""
    blocked = hass.data.setdefault(_HISTORY_BLOCKED, set())
    issue = f"endpoint_history_{entry.entry_id}"
    endpoint = endpoint_key(entry.data)
    if endpoint and await async_foreign_history(hass, endpoint, entry):
        blocked.add(entry.entry_id)
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="endpoint_history",
            translation_placeholders={"name": entry.title},
        )
    else:
        clear_history_warning(hass, entry)
