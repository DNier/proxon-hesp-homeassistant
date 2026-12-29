"""Compare complete T300 recording sets in two independent offline copies.

Exit 0 for identical complete captures, 1 for matching bytes requiring
review, 2 for an invalid or different set. No paths or raw data are printed.
"""

import argparse
import json
import stat
from dataclasses import dataclass
from pathlib import Path

from tools.t300_journal import Journal, JournalError, load_journal, source_stamp
from tools.verify_t300_archive import _report


@dataclass(frozen=True)
class _Predecessor:
    """Keep only the bounds needed to validate an explicit replacement."""

    header: dict
    footer: dict | None
    recorded: int
    last_sequence: int
    last_monotonic_ns: int

    @classmethod
    def from_journal(cls, journal: Journal) -> _Predecessor:
        header, footer, receipts = journal.header, journal.footer, journal.receipts
        header_ns = header["started_monotonic_ns"] + round(
            header["elapsed_seconds"] * 1_000_000_000
        )
        last_end = max((r["request_end_monotonic_ns"] for r in receipts), default=0)
        stop = (footer or {}).get("stopped_monotonic_ns") or 0
        return cls(
            header,
            footer,
            len(receipts),
            receipts[-1]["sequence"] if receipts else header["first_sequence"] - 1,
            max(header_ns, last_end, stop),
        )

    def matches(self, current: dict) -> bool:
        previous = self.header
        records = current["replaced_capture"]["records"]
        first = current["first_sequence"]
        # A recorder's profile is fixed. UTC can step between recordings.
        if (
            current["replacements"] != previous["replacements"] + 1
            or current["unit_id"] != previous["unit_id"]
            or current.get("read_strategy") != previous.get("read_strategy")
            or current.get("control_mode") != previous.get("control_mode")
            or current["started_monotonic_ns"] < self.last_monotonic_ns
        ):
            return False
        # A missing footer may hide a tail. Rejected attempts consume sequence
        # numbers even though they are not included in the retained count.
        if (
            records < self.recorded
            or first <= self.last_sequence
            or first < previous["first_sequence"] + records
        ):
            return False
        return self.footer is None or (
            records == self.footer["record_count"]
            and first == self.footer["last_sequence"] + 1
        )


def _inventory(root: Path) -> dict[str, tuple[int, ...]]:
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise JournalError("invalid_directory")
    files = {}
    for path in root.iterdir():
        # A renamed last capture has no successor to expose its absence.
        # Match both families first, then require canonical capture names.
        name = path.name.casefold()
        if not (name.startswith("t300-") and name.endswith(".jsonl")):
            continue
        if name.startswith("t300-writes-"):
            continue
        if path.name != name:
            raise JournalError("wrong_filename")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise JournalError("invalid_file")
        files[name] = source_stamp(info)
    return files


def _compare(reference: Path, candidate: Path) -> dict:
    first, second = _inventory(reference), _inventory(candidate)
    if first.keys() != second.keys():
        raise JournalError("different_recordings")
    if not first:
        raise JournalError("no_recordings")
    identities = {stamp[:2] for files in (first, second) for stamp in files.values()}
    if len(identities) != 2 * len(first):
        raise JournalError("shared_files")

    captures, successors = {}, {}
    reasons, warnings = set(), set()
    partial = 0
    for name in sorted(first):
        # Parse one bounded journal at a time. Identical bytes need one report.
        digest = load_journal(
            reference / name, expected_stamp=first[name]
        ).source_sha256
        journal = load_journal(candidate / name, expected_stamp=second[name])
        if digest != journal.source_sha256:
            raise JournalError("different_contents")
        header = journal.header
        if name != header["journal_file"]:
            raise JournalError("wrong_filename")
        report = _report(journal)
        warnings.update(report["warnings"])
        if not report["ready"]:
            partial += 1
            reasons.add("partial_recordings")
        captures[header["capture_id"]] = _Predecessor.from_journal(journal)
        if previous := header["replaced_capture"]:
            key = previous["capture_id"]
            if key in successors:
                raise JournalError("multiple_successors")
            successors[key] = header
        del journal

    # Sequence numbers are local to one recorder instance. Independent
    # captures can legitimately start at 1 again after every restart.
    for key, current in successors.items():
        if key not in captures:
            reasons.add("missing_predecessor")
            continue
        if not captures[key].matches(current):
            raise JournalError("inconsistent_predecessor")
    if first != _inventory(reference) or second != _inventory(candidate):
        raise JournalError("snapshot_changed")
    return {
        "status": "review" if reasons else "identical",
        "recordings": len(first),
        "replacements": len(successors),
        "partial": partial,
        "warnings": sorted(warnings),
        "reasons": sorted(reasons),
    }


def verify(reference: Path, candidate: Path) -> dict:
    """Compare frozen directories without exposing any individual identifiers."""
    try:
        return _compare(reference, candidate)
    except JournalError as exc:
        reason = exc.code
    except OSError:
        reason = "file_error"
    except ValueError, OverflowError:
        reason = "invalid_data"
    return {"status": "invalid", "reasons": [reason]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error("Expected two directories")
    result = verify(args.reference, args.candidate)
    print(json.dumps(result, sort_keys=True))
    return {"identical": 0, "review": 1, "invalid": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
