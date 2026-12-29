"""Run the actual release shell with no GitHub client, repository or credentials."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
JOBS = yaml.safe_load((WORKFLOWS / "release.yml").read_text())["jobs"]
(PUBLISH,) = [
    step
    for step in JOBS["release"]["steps"]
    if step.get("name") == "Publish matching version"
]
REVIEWED = "1" * 40
MERGE = "2" * 40
TREE = "3" * 40

# Only bash builtins and jq are available. The archive comparison and the
# content checker have separate tests against real local Git object databases.
STUBS = r"""
git() {
    case "$*" in
        'rev-parse HEAD') echo "$GITHUB_SHA" ;;
        'rev-parse HEAD^{tree}') echo "$LOCAL_TREE" ;;
        *) return 1 ;;
    esac
}
python() {
    [[ "$1 $2 $3 $4" == "-m tools.check_release_archive --tree $LOCAL_TREE" ]] ||
        return 1
    [[ "$5 $6" == "--archive $RUNNER_TEMP/source.zip" ]] || return 1
    read -r source < "$RUNNER_TEMP/source.zip"
    echo "verify $source" >>trace
    [[ "$source" != "$FAIL" ]] || return 1
    if [[ "$source" == candidate ]]; then
        [[ "$*" == *" --notes $RUNNER_TEMP/release-notes.md" ]] || return 1
        printf '## Release\n\nNotes\n' > "$RUNNER_TEMP/release-notes.md"
    fi
    echo "$TEST_VERSION"
}
gh() {
    if [[ "$1 $2" == "release create" ]]; then
        printf '%s\n' "$@" >args
        echo release >>trace
        return 0
    fi
    [[ "$1" == api ]] || return 1
    shift
    case "$1" in
        repos/test/local/commits/main)
            if [[ "$FAIL" == stale ]]; then echo old; else echo "$GITHUB_SHA"; fi ;;
        repos/test/local/commits/"$SIGNED")
            [[ "$3" == *'.commit.verification.verified == true'* ]] || return 1
            case "$FAIL" in
                unsigned) echo "" ;;
                changed) echo another-tree ;;
                *) echo "$LOCAL_TREE" ;;
            esac ;;
        repos/test/local/zipball/"$GITHUB_SHA") echo candidate ;;
        repos/test/local/git/refs)
            [[ "$2 $3 $4 $5" == "--method POST -f ref=refs/tags/v$TEST_VERSION" ]] ||
                return 1
            [[ "$6 $7 $8" == "-f sha=$GITHUB_SHA --silent" ]] || return 1
            echo create-ref >>trace
            [[ "$FAIL" != collision ]] || return 1 ;;
        repos/test/local/git/ref/tags/v"$TEST_VERSION")
            echo check-ref >>trace
            if [[ "$FAIL" == tag ]]; then echo wrong; else echo "$GITHUB_SHA"; fi ;;
        repos/test/local/releases/tags/v"$TEST_VERSION")
            echo metadata >>trace
            jq -n --arg name "$EXPECTED_TITLE" --arg tag "v$TEST_VERSION" \
               --argjson pre "$EXPECTED_PRE" --arg fail "$FAIL" '
                {name:$name, tag_name:$tag, draft:($fail=="draft"),
                 prerelease:(if $fail=="channel" then ($pre|not) else $pre end),
                 body:(if $fail=="notes" then "old"
                       else "## Release\r\n\r\nNotes" end)}' ;;
        repos/test/local/zipball/refs/tags/v"$TEST_VERSION") echo published ;;
        *) return 1 ;;
    esac
}
"""


def test_release_requires_all_checks_on_the_same_revision():
    release = JOBS["release"]
    assert release["if"] == "github.ref == 'refs/heads/main'"
    assert set(release["needs"]) == {"checks", "validation"}
    for job, file in (("checks", "tests.yml"), ("validation", "validate.yml")):
        assert JOBS[job]["uses"] == f"./.github/workflows/{file}"
        workflow = yaml.safe_load((WORKFLOWS / file).read_text())
        # PyYAML loads the unquoted 'on' key as True.
        assert "workflow_call" in workflow[True]
        assert {"contents": "write"} != workflow["permissions"]
    steps = release["steps"]
    assert (
        steps[-2]["run"] == 'python tools/public_content_check.py --tree "$GITHUB_SHA"'
    )
    assert steps[-1] == PUBLISH
    assert PUBLISH["env"]["EXPERIMENTAL"] == "${{ inputs.experimental }}"
    assert PUBLISH["env"]["REVIEWED_COMMIT"] == "${{ inputs.reviewed_commit }}"


def run_release(
    tmp_path,
    version="0.20.0",
    experimental=False,
    label=True,
    prerelease=True,
    failure="",
):
    title = f"PROXON HESP {version}" + (" (experimentell)" if label else "")
    os.symlink(shutil.which("jq"), tmp_path / "jq")
    result = subprocess.run(
        ["/bin/bash", "-eu", "-c", STUBS + PUBLISH["run"]],
        cwd=tmp_path,
        env={
            "PATH": str(tmp_path),
            "SIGNED": REVIEWED,
            "REVIEWED_COMMIT": "main" if failure == "short" else REVIEWED,
            "GITHUB_SHA": MERGE,
            "GITHUB_REPOSITORY": "test/local",
            "LOCAL_TREE": TREE,
            "TEST_VERSION": version,
            "EXPERIMENTAL": str(experimental).lower(),
            "EXPECTED_TITLE": title,
            "EXPECTED_PRE": str(prerelease).lower(),
            "RUNNER_TEMP": str(tmp_path),
            "FAIL": failure,
        },
        capture_output=True,
        text=True,
    )
    assert (result.returncode == 0) == (not failure), result.stderr
    log = tmp_path / "trace"
    return log.read_text().splitlines() if log.exists() else []


@pytest.mark.parametrize(
    ("version", "experimental", "label", "prerelease"),
    [
        *((f"0.{minor}.0", False, True, True) for minor in range(19, 25)),
        ("0.19.1", False, True, True),
        ("0.19.12", False, True, True),
        ("0.24.13", False, True, True),
        ("0.190.1", False, False, False),
        ("1.0.0rc1", False, False, True),
        ("1.0.0.dev1", False, False, True),
        ("1.0.0", True, True, True),
        ("1.0.0", False, False, False),
    ],
)
def test_release_channel(tmp_path, version, experimental, label, prerelease):
    trace = run_release(tmp_path, version, experimental, label, prerelease)
    assert trace == [
        "verify candidate",
        "create-ref",
        "check-ref",
        "release",
        "metadata",
        "verify published",
        "check-ref",
    ]
    assert (tmp_path / "args").read_text().splitlines() == [
        "release",
        "create",
        f"v{version}",
        "--verify-tag",
        "--title",
        f"PROXON HESP {version}" + (" (experimentell)" if label else ""),
        "--notes-file",
        str(tmp_path / "release-notes.md"),
        *(["--prerelease", "--latest=false"] if prerelease else ["--latest"]),
    ]


@pytest.mark.parametrize(
    "reason", ["unsigned", "changed", "stale", "short", "candidate"]
)
def test_failed_review_never_creates_tag(tmp_path, reason):
    trace = run_release(tmp_path, failure=reason)
    assert "create-ref" not in trace and "release" not in trace


@pytest.mark.parametrize("reason", ["collision", "tag"])
def test_existing_or_moved_tag_stops_release(tmp_path, reason):
    trace = run_release(tmp_path, failure=reason)
    assert trace.count("create-ref") == 1
    assert "release" not in trace


@pytest.mark.parametrize("reason", ["draft", "notes", "channel", "published"])
def test_failed_release_readback_stops_without_retry(tmp_path, reason):
    trace = run_release(tmp_path, failure=reason)
    assert trace.count("create-ref") == trace.count("release") == 1
    assert trace[-1] == ("verify published" if reason == "published" else "metadata")
