"""Compare two offline copies of the proxon_hesp directory before a rollback.

Exit 0 for identical T300 write histories with no pending intent, 1 for
pending work or validated additions requiring review, 2 if continuity
cannot be established. The first copy must be the latest trusted snapshot.
No device access, repairs, permission changes or creation of journal files.
"""

import argparse
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from custom_components.proxon_hesp import t300_control_setup as setup
from custom_components.proxon_hesp import t300_write_guard as guard


class _Stop(Exception):
    """Fixed public reason only. Never pass through paths or file contents."""


def _inventory(root: Path) -> dict:
    """Require both files for every owner and detect changes while comparing."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise _Stop("invalid_directory")
    files = {}
    for path in root.iterdir():
        for prefix, suffix in (
            ("t300-write-guard-created-", ".json"),
            ("t300-writes-", ".jsonl"),
        ):
            if not (path.name.startswith(prefix) and path.name.endswith(suffix)):
                continue
            entry = path.name[len(prefix) : -len(suffix)]
            if not setup._ENTRY.fullmatch(entry):
                raise _Stop("invalid_entry")
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise _Stop("invalid_file")
            files.setdefault(entry, {})[suffix] = (
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
    if not files:
        raise _Stop("no_history")
    if any(len(pair) != 2 for pair in files.values()):
        raise _Stop("incomplete_pair")
    return files


@dataclass(frozen=True)
class _Snapshot:
    marker: bytes
    ledger: bytes
    state: guard._State


def _snapshot(root: Path, entry: str) -> _Snapshot:
    # Validate exactly as the integration would, including file permissions,
    # typed legacy H201 events, identity, sequence and matching operation IDs.
    marker = root / f"t300-write-guard-created-{entry}.json"
    binding = setup.stored_binding(marker, entry)
    with os.fdopen(os.open(marker, setup._flags(os.O_RDONLY)), "rb") as handle:
        raw = handle.read(setup._MAX_MARKER_BYTES + 1)
    ledger = root / f"t300-writes-{entry}.jsonl"
    with guard._locked_snapshot(ledger) as (data, identity):
        state = guard._replay(data, entry, binding, identity)
    # Older generic parsers accept arbitrary reconciliation codes. Only
    # these two outcomes are produced by the actual command paths.
    for line in data.splitlines():
        event = json.loads(line)
        if event["kind"] == "reconciled":
            result = event["result"]
            if result["acknowledged"] or result["error_code"] not in (
                "explicit_read_reconciliation",
                "not_sent_preflight",
            ):
                raise _Stop("invalid_resolution")
    return _Snapshot(raw, data, state)


def _compare(reference: Path, candidate: Path) -> dict:
    first = _inventory(reference)
    second = _inventory(candidate)
    if first.keys() != second.keys():
        raise _Stop("different_entries")
    identities = {
        stamp[:2]
        for files in (first, second)
        for pair in files.values()
        for stamp in pair.values()
    }
    if len(identities) != 4 * len(first):
        raise _Stop("shared_files")

    reasons = set()
    added = before = after = resolved = 0
    for entry in sorted(first):
        old = _snapshot(reference, entry)
        new = _snapshot(candidate, entry)
        if old.marker != new.marker:
            raise _Stop("marker_changed")
        if not new.ledger.startswith(old.ledger):
            if old.ledger.startswith(new.ledger):
                raise _Stop("older_history")
            raise _Stop("divergent_history")
        before += old.state.pending is not None
        after += new.state.pending is not None
        if new.ledger != old.ledger:
            reasons.add("history_extended")
            added += new.state.sequence - old.state.sequence
            if old.state.pending is not None:
                # Replay of the entire candidate guarantees that the first
                # suffix event closes this very intent before another can open.
                event = json.loads(new.ledger[len(old.ledger) :].splitlines()[0])
                resolved += 1
                if event["kind"] == "verified":
                    reasons.add("pending_verified")
                elif event["result"]["error_code"] == "not_sent_preflight":
                    reasons.add("pending_not_sent")
                else:
                    reasons.add("pending_reconciled")
    if first != _inventory(reference) or second != _inventory(candidate):
        raise _Stop("snapshot_changed")
    if after:
        reasons.add("pending")
    return {
        "ready": not reasons,
        "status": "review" if reasons else "identical",
        "reasons": sorted(reasons),
        "entries": len(first),
        "added_events": added,
        "pending_before": before,
        "pending_after": after,
        "resolved": resolved,
    }


def verify(reference: Path, candidate: Path) -> dict:
    """Return counts and stable reason codes without private identifiers."""
    try:
        return _compare(reference, candidate)
    except _Stop as exc:
        reason = str(exc)
    except OSError:
        reason = "file_error"
    except ValueError, TypeError, RecursionError, OverflowError, guard.WriteGuardError:
        reason = "invalid_history"
    return {"ready": False, "status": "invalid", "reasons": [reason]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.verify_t300_continuity", description=__doc__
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
