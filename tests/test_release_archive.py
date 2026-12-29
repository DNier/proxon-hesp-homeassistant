"""Validate complete source archives against an isolated, uncommitted Git tree."""

import json
import os
import stat
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tools import check_release_archive as release

COMPONENT = "custom_components/proxon_hesp/"
NOTES = "## 0.19.1 — Test\n\nÄnderungen.\n"
PACKAGE = 'name = "proxon-hesp-homeassistant"\nversion = "0.19.1"\n'
PYTHON = 'requires-python = ">=3.14.2"\n'


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # A caller's alternate index must never be used by this fixture.
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.chdir(tmp_path)
    git("init", "--quiet", "--object-format=sha1")
    files = {
        "hacs.json": '{"name":"PROXON HESP","homeassistant":"2026.12.0"}',
        "pyproject.toml": "[project]\n" + PACKAGE + PYTHON,
        "uv.lock": PYTHON + "[[package]]\n" + PACKAGE,
        "RELEASE_NOTES.md": "# Versions\n\n" + NOTES + "\n## 0.19.0\n\nPrevious.\n",
        COMPONENT + "manifest.json": json.dumps(
            dict(
                name="PROXON HESP",
                domain="proxon_hesp",
                version="0.19.1",
                config_flow=True,
                after_dependencies=["frontend", "http"],
                dependencies=["modbus"],
                requirements=[],
            )
        ),
    }
    for path in (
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
    ):
        files[COMPONENT + path] = "{}\n"
    return files


def build(files, prefix="project/"):
    for name, body in files.items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    git("add", "--", *files)
    tree = git("write-tree")
    path = Path("synthetic-private.zip")
    git("archive", "--format=zip", f"--prefix={prefix}", "-o", str(path), tree)
    return tree, path


@pytest.mark.parametrize("prefix", ["project-v0.19.1/", "owner-project-123abcd/"])
def test_accepts_reviewed_tree_independently_of_checkout(repo, prefix):
    tree, archive = build(repo, prefix)
    Path("RELEASE_NOTES.md").write_text("unreviewed")
    git("add", "RELEASE_NOTES.md")
    assert release.verify(tree, archive) == ("0.19.1", NOTES)


@pytest.mark.parametrize(
    "change",
    ["missing", "extra", "modified", "duplicate", "link", "execute", "root", "parent"],
)
def test_archive_must_match_every_tracked_file(repo, change):
    tree, original = build(repo)
    edited = Path("changed.zip")
    with zipfile.ZipFile(original) as src, zipfile.ZipFile(edited, "w") as dst:
        for entry in src.infolist():
            data = src.read(entry)
            if entry.filename == f"project/{COMPONENT}__init__.py":
                if change == "missing":
                    continue
                if change == "modified":
                    data = b"[]\n"  # Same length and a valid new CRC.
                if change == "link":
                    entry.external_attr = (stat.S_IFLNK | 0o644) << 16
                if change == "execute":
                    entry.external_attr = (stat.S_IFREG | 0o755) << 16
                if change == "root":
                    entry.filename = entry.filename.replace("project/", "other/")
                if change == "parent":
                    entry.filename = entry.filename.replace("project/", "project/../")
                if change == "extra":
                    dst.writestr("project/private.py", data)
                if change == "duplicate":
                    dst.writestr(entry, data)
                    with pytest.warns(UserWarning, match="Duplicate name"):
                        dst.writestr(entry, data)
                    continue
            dst.writestr(entry, data)
    with pytest.raises(ValueError):
        release.verify(tree, edited)


@pytest.mark.parametrize(
    ("name", "replacement"),
    [
        (COMPONENT + "frontend/proxon-t300-card.js", None),
        (COMPONENT + "frontend/debug.js", "extra"),
        ("custom_components/other/__init__.py", ""),
        ("hacs.json", '{"name":"PROXON HESP"}'),
        ("hacs.json", '{"name":"PROXON HESP","homeassistant":null}'),
        (
            "hacs.json",
            '{"name":"PROXON HESP","homeassistant":"2026.12.0","zip_release":true}',
        ),
        ("uv.lock", PYTHON + "[[package]]\n" + PACKAGE.replace("0.19.1", "0.19.0")),
        ("RELEASE_NOTES.md", "## 0.19.2\n\nOther.\n\n" + NOTES),
    ],
)
def test_matching_tree_can_still_be_an_invalid_package(repo, name, replacement):
    if replacement is None:
        del repo[name]
    else:
        repo[name] = replacement
    with pytest.raises(ValueError):
        release.verify(*build(repo))


@pytest.mark.parametrize(
    "change",
    [
        {"config_flow": False},
        {"after_dependencies": ["http"]},
        {"dependencies": ["modbus", "unexpected"]},
        {"requirements": ["unexpected"]},
    ],
)
def test_unreviewed_dependency_change(repo, change):
    name = COMPONENT + "manifest.json"
    repo[name] = json.dumps({**json.loads(repo[name]), **change})
    with pytest.raises(ValueError, match="dependencies"):
        release.verify(*build(repo))


@pytest.mark.parametrize("version", ["1.0.0-beta", "1.0.0rc", "0.019.1", "1.0.0+local"])
def test_unrecognized_version_never_defaults_to_stable(repo, version):
    for path, text in repo.items():
        repo[path] = text.replace("0.19.1", version)
    with pytest.raises(ValueError, match="release version"):
        release.verify(*build(repo))


def test_cli_writes_one_section_once(repo, monkeypatch, capfd):
    tree, archive = build(repo)
    args = ["check", "--tree", tree, "--archive", str(archive), "--notes", "out.md"]
    monkeypatch.setattr(sys, "argv", args)
    assert release.main() == 0
    assert capfd.readouterr() == ("0.19.1\n", "")
    assert Path("out.md").read_text() == NOTES
    assert release.main() == 1
    assert not capfd.readouterr().out
    assert Path("out.md").read_text() == NOTES


@pytest.mark.parametrize("case", ["missing_tree", "notes", "invalid_deflate"])
def test_rejected_archive_has_no_public_output_or_notes(repo, monkeypatch, capfd, case):
    if case == "notes":
        repo["RELEASE_NOTES.md"] = "## 0.19.0\n\nPrivate notes.\n"
    if case == "invalid_deflate":
        repo["README.md"] = "synthetic release\n" * 256
    tree, archive = build(repo)
    if case == "missing_tree":
        tree = "a" * 40
    if case == "invalid_deflate":
        # Set the reserved Deflate block type while keeping the ZIP index valid.
        with zipfile.ZipFile(archive) as src:
            offset = next(
                e.header_offset
                for e in src.infolist()
                if e.compress_type == zipfile.ZIP_DEFLATED
            )
        blob = bytearray(archive.read_bytes())
        lengths = struct.unpack_from("<HH", blob, offset + 26)
        blob[offset + 30 + sum(lengths)] |= 6
        archive.write_bytes(blob)
    args = ["check", "--tree", tree, "--archive", str(archive), "--notes", "out.md"]
    monkeypatch.setattr(sys, "argv", args)
    assert release.main() == 1
    out, err = capfd.readouterr()
    assert out == "" and not Path("out.md").exists()
    assert err.startswith("Release archive rejected (") and len(err.splitlines()) == 1
    assert "private" not in err.lower() and tree not in err
