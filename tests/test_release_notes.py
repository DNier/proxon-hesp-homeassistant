"""Prevent cumulative or mismatched GitHub release descriptions."""

import json
import tomllib
from pathlib import Path

import pytest

from tools.check_t300_native import VERSIONS
from tools.release_notes import release_notes

ROOT = Path(__file__).resolve().parents[1]


def test_release_metadata_matches_the_shipped_component():
    """Keep the version used for card caches, tags and release notes in sync."""
    component = ROOT / "custom_components" / "proxon_hesp"
    manifest = json.loads((component / "manifest.json").read_bytes())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    (local,) = [p for p in lock["package"] if p["name"] == project["name"]]
    version = manifest["version"]
    assert local["version"] == project["version"] == version
    assert project["requires-python"] == lock["requires-python"]
    release_notes((ROOT / "RELEASE_NOTES.md").read_text(), version)

    hacs = json.loads((ROOT / "hacs.json").read_bytes())
    assert hacs["homeassistant"] == VERSIONS["homeassistant"]
    assert hacs["name"] == manifest["name"]
    assert manifest["domain"] == component.name
    assert "modbus" in manifest["dependencies"] and not manifest["requirements"]
    for readme in ("README.md", "README.en.md"):
        assert hacs["homeassistant"] in (ROOT / readme).read_text()
    assert {p.name for p in (component / "frontend").glob("*.js")} == {
        "proxon-airflow-card.js",
        "proxon-t300-card.js",
    }


@pytest.mark.parametrize("version", ["0.10.0", "0.9.1", "0.9.0"])
def test_exact_section_preserves_subheadings(version):
    sections = {
        v: f"## {v} — Release\n\nChanges {v}.\n\n### Upgrade\n\nInstructions.\n"
        for v in ("0.10.0", "0.9.1", "0.9.0")
    }
    assert release_notes("\n".join(sections.values()), version) == sections[version]


@pytest.mark.parametrize(
    "text",
    [
        "## 0.10.0 — Release\n\nChanges.",
        "## 0.1 — Release\n\n## Older\n\nChanges.",
        "## 0.1 — Release\n\nChanges.\n\n## 0.1 — Duplicate\n\nChanges.",
    ],
)
def test_missing_empty_or_duplicate_fails(text):
    with pytest.raises(ValueError):
        release_notes(text, "0.1")
