"""Offline rollback checks against independent copies of real guard files."""

import fcntl
import json
import shutil
import stat

import pytest

from custom_components.proxon_hesp.t300_control_setup import _create_marker
from custom_components.proxon_hesp.t300_settings import SETTINGS
from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard
from tests.test_t300_clock_qualification import WORDS, seed_clock
from tests.test_t300_guard_continuity import BINDING, D04, rewrite_prefix
from tools import verify_t300_continuity as check

ENTRY = "synthetic-tank-a"
MARKER = f"t300-write-guard-created-{ENTRY}.json"
LEDGER = f"t300-writes-{ENTRY}.jsonl"
VERIFIED = {"acknowledged": True, "error_code": None, "after_raw": 1}


async def initialize(root, name=ENTRY):
    history = T300WriteGuard(root / f"t300-writes-{name}.jsonl", name, binding=BINDING)
    await history.initialize()
    _create_marker(
        root / f"t300-write-guard-created-{name}.json",
        {"format": 1, "entry_id": name, "guard_created": True, "binding": BINDING},
    )
    return history


@pytest.fixture
async def copies(tmp_path):
    trusted = tmp_path / "trusted-private"
    owner = await initialize(trusted)
    copy = shutil.copytree(trusted, tmp_path / "rollback-private")
    return trusted, copy, owner


def snapshot(*roots):
    return {
        path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode)
        for root in roots
        for path in root.iterdir()
    }


def run(trusted, copy, capsys, code):
    before = snapshot(trusted, copy)
    assert check.main([str(trusted), str(copy)]) == code
    logged = capsys.readouterr()
    assert not logged.err
    for private in (ENTRY, BINDING["entry_unique_id"], str(trusted), str(copy)):
        assert private not in logged.out
    assert snapshot(trusted, copy) == before
    report = json.loads(logged.out)
    assert report["ready"] is (code == 0)
    return report


async def test_two_unchanged_closed_ledgers_and_unrelated_files(copies, capsys):
    trusted, copy, owner = copies
    await owner.resolve(await owner.arm(D04), VERIFIED)
    await seed_clock(await initialize(trusted, "second"), verified=True)
    shutil.copytree(trusted, copy, dirs_exist_ok=True)
    (trusted / "t300-acquisition.jsonl").write_text("ignored")
    report = run(trusted, copy, capsys, 0)
    assert report["status"] == "identical" and report["entries"] == 2
    assert not report["reasons"] and not report["added_events"]


@pytest.mark.parametrize("kind", ["d04", "clock", "d01_tenths", "already_closed"])
async def test_valid_but_older_prefix_must_stop(copies, kind, capsys):
    trusted, copy, owner = copies
    if kind == "clock":
        await seed_clock(owner)
    elif kind == "d01_tenths":
        setting = SETTINGS["heat_rod_target"]
        await owner.arm(
            {
                "capability": "heat_rod_target",
                "address": setting.address,
                "requested_raw": 501,
                "before_raw": 500,
                "source_id": setting.source_id,
            }
        )
    else:
        token = await owner.arm(D04)
        if kind == "already_closed":
            await owner.resolve(token, VERIFIED)
    # A fresh integration would load this complete but stale copy as unlocked.
    fresh = T300WriteGuard(copy / LEDGER, ENTRY, binding=BINDING, require_existing=True)
    await fresh.initialize()
    assert fresh.ready and fresh.pending is None
    assert run(trusted, copy, capsys, 2)["reasons"] == ["older_history"]


@pytest.mark.parametrize("pending", [False, True])
async def test_independently_valid_same_size_divergence(copies, pending, capsys):
    trusted, copy, owner = copies
    if pending:
        await owner.arm(D04)
        shutil.copy2(trusted / LEDGER, copy / LEDGER)
    rewrite_prefix(copy / LEDGER)
    assert run(trusted, copy, capsys, 2)["reasons"] == ["divergent_history"]


@pytest.mark.parametrize("clock", [False, True])
async def test_pending_requires_review_even_if_byte_identical(copies, capsys, clock):
    trusted, copy, owner = copies
    token = await seed_clock(owner) if clock else await owner.arm(D04)
    shutil.copy2(trusted / LEDGER, copy / LEDGER)
    report = run(trusted, copy, capsys, 1)
    assert report["status"] == "review" and report["reasons"] == ["pending"]
    assert report["pending_before"] == report["pending_after"] == 1
    assert token not in str(report)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("clock", "pending_reconciled"),
        ("manual", "pending_reconciled"),
        ("unsent", "pending_not_sent"),
        ("verified", "pending_verified"),
        ("another", "pending_verified"),
    ],
)
async def test_explicit_suffix_after_pending_requires_review(
    copies, capsys, case, reason
):
    trusted, copy, owner = copies
    token = await seed_clock(owner) if case == "clock" else await owner.arm(D04)
    shutil.copy2(trusted / LEDGER, copy / LEDGER)
    newer = T300WriteGuard(copy / LEDGER, ENTRY, binding=BINDING, require_existing=True)
    await newer.initialize()
    if case in {"verified", "another"}:
        await newer.resolve(token, VERIFIED)
        if case == "another":
            await newer.arm(D04)
    else:
        result = {"after_words": WORDS} if case == "clock" else {"after_raw": 0}
        result["acknowledged"] = False
        result["error_code"] = (
            "not_sent_preflight" if case == "unsent" else "explicit_read_reconciliation"
        )
        await newer.resolve(token, result, kind="reconciled")
    report = run(trusted, copy, capsys, 1)
    assert set(report["reasons"]) == {"history_extended", reason} | (
        {"pending"} if case == "another" else set()
    )
    assert report["pending_before"] == report["resolved"] == 1
    assert report["pending_after"] == (case == "another")
    assert report["added_events"] == (2 if case == "another" else 1)


@pytest.mark.parametrize("closed", [True, False])
async def test_new_order_after_reference_is_not_a_clean_rollback(
    copies, capsys, closed
):
    trusted, copy, owner = copies
    token = await owner.arm(D04)
    if closed:
        await owner.resolve(token, VERIFIED)
    report = run(copy, trusted, capsys, 1)
    assert "history_extended" in report["reasons"]
    assert ("pending" in report["reasons"]) is (not closed)
    assert report["resolved"] == report["pending_before"] == 0


@pytest.mark.parametrize("key", ["operation_id", "error_code", "acknowledged", "value"])
async def test_malformed_resolution_never_releases_the_old_lock(copies, capsys, key):
    trusted, copy, owner = copies
    token = await owner.arm(D04)
    shutil.copy2(trusted / LEDGER, copy / LEDGER)
    await owner.resolve(token, VERIFIED)
    lines = (trusted / LEDGER).read_bytes().splitlines(keepends=True)
    event = json.loads(lines[-1])
    if key == "operation_id":
        event["operation_id"] = "1" * 32
    elif key == "value":
        event["result"]["after_raw"] = 0
    else:
        event["kind"] = "reconciled"
        event["result"]["acknowledged"] = key == "acknowledged"
        event["result"]["error_code"] = (
            "explicit_read_reconciliation" if key == "acknowledged" else "invented"
        )
    with (copy / LEDGER).open("a") as out:
        print(json.dumps(event), file=out)
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize("source", ["trusted", "copy"])
@pytest.mark.parametrize("fault", ["marker", "ledger", "binding", "mode", "partial"])
async def test_each_copy_is_validated(copies, source, fault, capsys):
    trusted, copy, _ = copies
    side = trusted if source == "trusted" else copy
    if fault == "marker":
        (side / MARKER).unlink()
    elif fault == "ledger":
        (side / LEDGER).unlink()
    elif fault == "mode":
        (side / MARKER).chmod(stat.S_IRUSR)
    elif fault == "binding":
        path = side / MARKER
        marker = json.loads(path.read_bytes())
        marker["binding"]["unit_id"] += 1
        path.write_text(json.dumps(marker))
    else:
        with (side / LEDGER).open("ab") as out:
            out.write(b'{"private":')
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


async def test_empty_missing_extra_or_shared_files_are_rejected(copies, tmp_path):
    trusted, copy, _ = copies
    empty = tmp_path / "empty"
    empty.mkdir()
    assert check.verify(trusted, empty)["reasons"] == ["no_history"]
    assert check.verify(trusted, empty / "absent")["reasons"] == ["file_error"]
    assert check.verify(trusted, trusted)["reasons"] == ["shared_files"]
    marker = copy / MARKER
    marker.unlink()
    marker.symlink_to(trusted / MARKER)
    assert check.verify(trusted, copy)["reasons"] == ["invalid_file"]
    marker.unlink()
    marker.hardlink_to(trusted / MARKER)
    assert check.verify(trusted, copy)["reasons"] == ["shared_files"]
    await initialize(copy, "extra")
    assert check.verify(trusted, copy)["reasons"] == ["different_entries"]


async def test_valid_reformatted_marker_requires_investigation(copies, capsys):
    trusted, copy, _ = copies
    with (copy / MARKER).open("ab") as out:
        out.write(b"\n")
    assert run(trusted, copy, capsys, 2)["reasons"] == ["marker_changed"]


async def test_locked_or_changing_source_is_not_a_snapshot(copies, monkeypatch):
    trusted, copy, _ = copies
    with (trusted / LEDGER).open("rb") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert check.verify(trusted, copy)["reasons"] == ["file_error"]
    read = check._snapshot

    def change(root, entry):
        result = read(root, entry)
        if root == copy:
            with (trusted / LEDGER).open("ab") as out:
                out.write(b"more")
        return result

    monkeypatch.setattr(check, "_snapshot", change)
    assert check.verify(trusted, copy)["reasons"] == ["snapshot_changed"]
