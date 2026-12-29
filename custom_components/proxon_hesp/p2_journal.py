"""Persist the P2 operation ID independently of its per-command directory.

Only a complete pair allows a new command. A partial write or restore can
stop control, never make an old operation available for replay. Restoring
both files from the same old snapshot still requires an external comparison.
"""

import json
import re
import stat
from dataclasses import asdict
from pathlib import Path

from homeassistant.util.file import write_utf8_file_atomic

from .journal_names import has_alias

_MAX_BYTES = 8192
MARKER = re.compile(r"p2-(bde|clock)-([A-Za-z0-9_-]{1,128})\.operation")


class MarkerMismatch(ValueError):
    """The operation identifier does not match the journal snapshot."""


def marker_path(path: Path) -> Path:
    return path.parent.parent / f"p2-{path.parent.name}.operation"


def _pairs(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate P2 journal field")
    return data


def _read(path: Path, limit: int) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
        raise ValueError("Invalid P2 journal file")
    return path.read_bytes()


def load_record(path: Path) -> dict | None:
    """Verify ownership and the first-use marker without repairing anything."""
    marker = marker_path(path)
    directory = marker.parent
    if has_alias(directory.parent, directory.name):
        raise ValueError("Ambiguous P2 journal root")
    try:
        root = directory.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(root.st_mode):
        raise ValueError("Invalid P2 journal root")
    if has_alias(directory, marker.name, path.parent.name):
        raise ValueError("Ambiguous P2 journal path")
    try:
        saved = _read(marker, 32)
    except FileNotFoundError:
        saved = None
    try:
        folder = path.parent.lstat()
    except FileNotFoundError:
        if saved is not None:
            raise ValueError("Missing P2 journal directory") from None
        return None
    if not stat.S_ISDIR(folder.st_mode) or has_alias(path.parent, path.name):
        raise ValueError("Invalid P2 journal directory")
    return decode_record(_read(path, _MAX_BYTES), saved)


def decode_record(raw: bytes, saved: bytes | None) -> dict:
    """Validate the exact bytes supplied by the live or offline reader."""
    data = json.loads(raw, object_pairs_hook=_pairs)
    if not isinstance(data, dict):
        raise ValueError("Invalid P2 journal record")
    if "operation_marker" in data:
        version = data.pop("operation_marker")
        if (
            type(version) is not int
            or version != 1
            or saved is None
            or (
                not re.fullmatch(rb"[0-9a-f]{32}", saved)
                or saved.decode("ascii") != data.get("operation_id")
            )
        ):
            raise MarkerMismatch("P2 operation marker does not match")
    elif saved is not None:
        raise MarkerMismatch("P2 journal predates its operation marker")
    return data


def save_record(path: Path, previous, record) -> None:
    """Reserve before sending. A crash between replacements leaves a mismatch."""
    payload = json.dumps({**asdict(record), "operation_marker": 1})
    if len(payload) > _MAX_BYTES:
        raise ValueError("P2 journal record too large")
    if previous is None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=False)
    marker = marker_path(path)
    # Finishing or resolving an operation preserves its existing marker.
    # A legacy record gets the pair on the next explicit journal update.
    replace_marker = (
        previous is None
        or previous.operation_id != record.operation_id
        or not marker.exists()
    )
    write_utf8_file_atomic(str(path), payload, private=True)
    if replace_marker:
        write_utf8_file_atomic(str(marker), record.operation_id, private=True)
