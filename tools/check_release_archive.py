"""Compare a local GitHub source ZIP with a reviewed Git tree without extraction."""

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tomllib
import zipfile
import zlib
from pathlib import Path

from tools.release_notes import release_notes

COMPONENT = "custom_components/proxon_hesp/"
METADATA = {
    COMPONENT + "manifest.json",
    "hacs.json",
    "pyproject.toml",
    "uv.lock",
    "RELEASE_NOTES.md",
}
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:(?:a|b|rc|\.dev){NUMBER})?")


class _Rejected(ValueError):
    """Fixed explanations that never include data from the archive."""


def _tree_files(tree):
    if not re.fullmatch("[0-9a-f]{40}", tree):
        raise _Rejected("Expected a complete Git tree ID")
    result = subprocess.check_output(
        ["git", "--no-replace-objects", "ls-tree", "-rlz", "--full-tree", tree],
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
        stderr=subprocess.PIPE,
    )
    files = {}
    for entry in result.rstrip(b"\0").split(b"\0"):
        meta, name = entry.decode().split("\t", 1)
        mode, kind, oid, size = meta.split()
        if mode not in {"100644", "100755"} or kind != "blob":
            raise _Rejected("Only regular tracked files can be released")
        files[name] = (oid, int(size), mode == "100755")
    return files


def _check_layout(names):
    required = METADATA | {
        COMPONENT + suffix
        for suffix in (
            "__init__.py",
            "config_flow.py",
            "services.yaml",
            "strings.json",
            "translations/de.json",
            "translations/en.json",
            "brand/icon.png",
            "brand/logo.png",
            "frontend/proxon-airflow-card.js",
            "frontend/proxon-t300-card.js",
        )
    }
    if not required <= names:
        raise _Rejected("Missing release files")
    for name in names:
        if name.startswith("custom_components/") and name not in required:
            if not name.startswith(COMPONENT) or not name.endswith(".py"):
                raise _Rejected("Unexpected integration or packaged file")


def _contents(tree, path):
    files = _tree_files(tree)
    _check_layout(files.keys())
    # The wrapper directory varies with the repository, ref and archive API.
    dirs = {""}
    for name in files:
        parts = name.split("/")
        dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
    prefix = None
    metadata = {}
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            root, sep, name = info.filename.partition("/")
            if prefix is None:
                prefix = root
            if (
                not sep
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or root != prefix
                or root in ("", ".", "..")
                or "\\" in info.filename
                or ":" in info.filename
                or info.orig_filename != info.filename
                or any(
                    p in {"", ".", ".."} for p in name.rstrip("/").split("/") if name
                )
            ):
                raise _Rejected("Invalid archive path or compression")
            mode = info.external_attr >> 16
            if info.is_dir():
                directory = name.removesuffix("/")
                if (
                    directory not in dirs
                    or info.file_size
                    or (mode and not stat.S_ISDIR(mode))
                ):
                    raise _Rejected("Unexpected ZIP directory")
                dirs.remove(directory)
                continue
            if name not in files or (mode and not stat.S_ISREG(mode)):
                raise _Rejected("Unexpected, duplicate or non-regular file")
            oid, size, executable = files.pop(name)
            if info.file_size != size or bool(mode & 0o111) != executable:
                raise _Rejected("File length or executable flag changed")
            data = archive.read(info)
            blob = hashlib.sha1(f"blob {size}\0".encode(), usedforsecurity=False)
            blob.update(data)
            if blob.hexdigest() != oid:
                raise _Rejected("Content differs from reviewed Git object")
            if name in METADATA:
                metadata[name] = data
    if files:
        raise _Rejected("Incomplete source archive")
    return metadata


def verify(tree: str, archive: Path) -> tuple[str, str]:
    """Return a single safe version and its notes from the verified bytes."""
    data = _contents(tree, archive)
    manifest = json.loads(data[COMPONENT + "manifest.json"])
    hacs = json.loads(data["hacs.json"])
    project = tomllib.loads(data["pyproject.toml"].decode())["project"]
    lock = tomllib.loads(data["uv.lock"].decode())
    version = manifest["version"]
    if (
        not VERSION.fullmatch(version)
        or project["version"] != version
        or [p["version"] for p in lock["package"] if p["name"] == project["name"]]
        != [version]
        or project["requires-python"] != lock["requires-python"]
    ):
        raise _Rejected("Unsupported or mismatched release version")
    if (
        manifest["domain"] != "proxon_hesp"
        or manifest["config_flow"] is not True
        or sorted(manifest["after_dependencies"]) != ["frontend", "http"]
        or hacs["name"] != manifest["name"]
        or not isinstance(hacs.get("homeassistant"), str)
        or not VERSION.fullmatch(hacs["homeassistant"])
        or hacs.get("zip_release")
        or hacs.get("content_in_root")
        or manifest["dependencies"] != ["modbus"]
        or manifest["requirements"] != []
    ):
        raise _Rejected("Unexpected HACS layout or dependencies")
    text = data["RELEASE_NOTES.md"].decode()
    notes = release_notes(text, version)
    first = re.search(r"^## .+$", text, re.MULTILINE)
    if not first or first[0] != notes.splitlines()[0]:
        raise _Rejected("Release notes do not start with the packaged version")
    return version, notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--notes", type=Path)
    args = parser.parse_args()
    try:
        version, notes = verify(args.tree, args.archive)
        if args.notes:
            with args.notes.open("x", encoding="utf-8") as output:
                output.write(notes)
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        RuntimeError,
        zipfile.BadZipFile,
        zlib.error,
        subprocess.CalledProcessError,
    ) as err:
        # Never echo filenames, file data or free-form notes from a rejected ZIP.
        reason = str(err) if isinstance(err, _Rejected) else type(err).__name__
        print(f"Release archive rejected ({reason})", file=sys.stderr)
        return 1
    print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
