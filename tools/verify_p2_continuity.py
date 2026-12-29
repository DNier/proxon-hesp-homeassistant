"""Compare two independent offline copies of P2 command and clock journals.

Use the latest trusted proxon_hesp copy first. Exit 0 for identical, closed
records, 1 for manual review and 2 when continuity cannot be established.
The files store only the latest operation. Different IDs cannot be ordered.
"""

import argparse
import json
import os
import re
import stat
from dataclasses import replace
from pathlib import Path

from custom_components.proxon_hesp import bde_journal, clock_journal, p2_journal
from custom_components.proxon_hesp.endpoint import endpoint_key, unambiguous

_DIRECTORY = re.compile(r"(bde|clock)-([A-Za-z0-9_-]{1,128})")
type _Record = bde_journal.Intent | clock_journal.ClockRecord


class _Stop(Exception):
    """Fixed public reason only. Never include a path or a device identifier."""


def _stamp(info: os.stat_result, *, marker: bool = False) -> tuple:
    if (
        not stat.S_ISREG(info.st_mode)
        or not 1 <= info.st_size <= p2_journal._MAX_BYTES
        or (marker and info.st_size != 32)
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise _Stop("marker_mismatch" if marker else "invalid_file")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _inventory(root: Path) -> tuple[dict, dict]:
    """Track both independent first-use directories, including orphaned ones."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise _Stop("invalid_directory")
    records = {}
    markers = {}
    for folder in root.iterdir():
        # Backups may cross case-sensitive and case-insensitive filesystems.
        # Detect potential journals broadly, then require their exact names.
        name = folder.name.lower()
        if name.startswith(("p2-bde-", "p2-clock-")):
            match = p2_journal.MARKER.fullmatch(folder.name)
            if not match:
                raise _Stop("marker_mismatch")
            markers[match.groups()] = _stamp(folder.lstat(), marker=True)
            continue
        if not name.startswith(("bde-", "clock-")):
            continue
        match = _DIRECTORY.fullmatch(folder.name)
        if not match or not stat.S_ISDIR(folder.lstat().st_mode):
            raise _Stop("invalid_directory")
        latest = [p.name for p in folder.iterdir() if p.name.lower() == "latest.json"]
        if latest != ["latest.json"]:
            raise _Stop("invalid_file")
        records[match.groups()] = _stamp((folder / "latest.json").lstat())
    # BDE and clock share one HA entry. A case-only variant can hide the
    # other journal after a restore to a case-insensitive filesystem.
    owners = {owner for _, owner in records.keys() | markers.keys()}
    if len({owner.casefold() for owner in owners}) != len(owners):
        raise _Stop("ambiguous_entry")
    if markers.keys() - records.keys():
        raise _Stop("orphan_marker")
    if not records:
        raise _Stop("no_history")
    return records, markers


def _read_snapshot(path: Path, expected: tuple) -> bytes:
    """Bind the bounded read to the inventory even across directory rotation."""
    if not hasattr(os, "O_NOFOLLOW"):
        raise _Stop("unsupported_filesystem")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    try:
        before = os.fstat(fd)
        if _stamp(before) != expected or before.st_nlink != 1:
            raise _Stop("snapshot_changed")
        raw = os.read(fd, before.st_size + 1)
        if len(raw) != before.st_size or _stamp(os.fstat(fd)) != expected:
            raise _Stop("snapshot_changed")
        return raw
    finally:
        os.close(fd)


def _snapshot(
    root: Path, kind: str, owner: str, expected: tuple, marker: tuple | None
) -> tuple[bytes, _Record]:
    """Use the integration's typed parsers and check identity without HA."""
    path = root / f"{kind}-{owner}" / "latest.json"
    raw = _read_snapshot(path, expected)
    saved = _read_snapshot(p2_journal.marker_path(path), marker) if marker else None
    try:
        data = p2_journal.decode_record(raw, saved)
    except p2_journal.MarkerMismatch:
        raise _Stop("marker_mismatch") from None
    module = bde_journal if kind == "bde" else clock_journal
    record = module.parse_record(data)
    if (
        record.entry_id != owner
        or not isinstance(record.unique_id, str)
        or not record.unique_id.strip()
    ):
        raise _Stop("invalid_binding")
    return raw, record


def _reconciled(old: _Record, new: _Record) -> bool:
    """A later observation can settle a lock but cannot rewrite its outcome."""
    if not old.unresolved or new.unresolved:
        return False
    if isinstance(new, clock_journal.ClockRecord):
        return new == replace(old, resolved=True)
    return new.resolution is not None and new == replace(
        old, resolution=new.resolution, observed=new.observed
    )


def _clock_rearmed(old: _Record, new: _Record) -> bool:
    """Alignment can release the pause now or after an earlier resolution."""
    if not isinstance(old, clock_journal.ClockRecord) or not old.automatic_paused:
        return False
    return new == replace(
        old, resolved=old.status == "unconfirmed", automatic_paused=False
    )


def _compare(reference: Path, candidate: Path) -> dict:
    first, first_markers = _inventory(reference)
    second, second_markers = _inventory(candidate)
    if first.keys() != second.keys():
        raise _Stop("different_journals")
    # Resolving an older intent can add a marker, but never remove one.
    if first_markers.keys() - second_markers.keys():
        raise _Stop("marker_mismatch")
    identities = {
        stamp[:2]
        for records in (first, second, first_markers, second_markers)
        for stamp in records.values()
    }
    if len(identities) != 2 * len(first) + len(first_markers) + len(second_markers):
        raise _Stop("shared_files")

    reasons = set()
    before = after = resolved = 0
    bindings = {}
    for kind, owner in sorted(first):
        key = kind, owner
        prior_bytes, prior = _snapshot(
            reference, kind, owner, first[key], first_markers.get(key)
        )
        new_bytes, new = _snapshot(
            candidate, kind, owner, second[key], second_markers.get(key)
        )
        binding = (prior.unique_id, prior.host, prior.port)
        if binding != (new.unique_id, new.host, new.port):
            raise _Stop("binding_changed")
        endpoint = endpoint_key({"host": prior.host, "port": prior.port})
        if endpoint is None:
            raise _Stop("invalid_binding")
        # A completed record may predate a move. Even identical spellings
        # can refer to different gateways when old numeric formats are used.
        if bindings.setdefault(owner, binding) != binding or not unambiguous(endpoint):
            reasons.add("binding_review")
        before += prior.unresolved
        after += new.unresolved
        if prior.operation_id != new.operation_id:
            raise _Stop("different_operation")
        if prior_bytes != new_bytes:
            if (
                kind == "clock"
                and "automatic_paused" in json.loads(prior_bytes)
                and "automatic_paused" not in json.loads(new_bytes)
            ):
                raise _Stop("record_changed")
            if _clock_rearmed(prior, new):
                reasons.add("clock_pause_lifted")
            elif not _reconciled(prior, new):
                raise _Stop("record_changed")
            if prior.unresolved:
                reasons.add("pending_reconciled")
                resolved += 1
    if (first, first_markers) != _inventory(reference) or (
        second,
        second_markers,
    ) != _inventory(candidate):
        raise _Stop("snapshot_changed")
    if after:
        reasons.add("pending")
    return {
        "ready": not reasons,
        "status": "review" if reasons else "identical",
        "reasons": sorted(reasons),
        "entries": len(bindings),
        "journals": len(first),
        "markers": len(second_markers),
        "pending_before": before,
        "pending_after": after,
        "resolved": resolved,
    }


def verify(reference: Path, candidate: Path) -> dict:
    """Report only fixed status codes and counts. Never modify a record."""
    try:
        return _compare(reference, candidate)
    except _Stop as exc:
        reason = str(exc)
    except OSError:
        reason = "file_error"
    except ValueError, TypeError, RecursionError, OverflowError:
        reason = "invalid_history"
    return {"ready": False, "status": "invalid", "reasons": [reason]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.verify_p2_continuity", description=__doc__
    )
    parser.add_argument("reference", type=Path, help="Latest trusted copy")
    parser.add_argument("candidate", type=Path, help="Proposed rollback copy")
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error("Expected two directories")
    report = verify(args.reference, args.candidate)
    print(json.dumps(report, sort_keys=True))
    return {"identical": 0, "review": 1, "invalid": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
