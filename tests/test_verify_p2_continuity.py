"""Independent local copies of P2 panel and clock reservations."""

import asyncio
import json
import os
import shutil
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import bde_journal, clock_journal
from custom_components.proxon_hesp.const import CONF_PROFILE, DOMAIN, PROFILE
from tests.test_clock_journal import WHEN
from tools import verify_p2_continuity as check

OWNER = "synthetic-entry"
HOST = "private-gateway.test"
UNIQUE = "private-panel"
PANEL = f"bde-{OWNER}/latest.json"
CLOCK = f"clock-{OWNER}/latest.json"


def entry(owner=OWNER):
    return SimpleNamespace(
        entry_id=owner,
        unique_id=UNIQUE,
        data={"host": HOST, "port": 4196, CONF_PROFILE: PROFILE},
    )


async def open_journal(root, key, item):
    hass = SimpleNamespace(
        config=SimpleNamespace(path=lambda *parts: root.parent.joinpath(*parts)),
        data={},
        async_add_executor_job=lambda f, *args: asyncio.create_task(
            asyncio.to_thread(f, *args)
        ),
    )
    journal = (
        clock_journal.ClockJournal() if key == "clock" else bde_journal.BdeJournal()
    )
    await journal.open(hass, item)
    assert not journal.error
    return journal


async def reserve(root, key, *, yesterday=False, owner=OWNER):
    item = entry(owner)
    journal = await open_journal(root, key, item)
    if key == "clock":
        await journal.reserve(item, WHEN - timedelta(days=int(yesterday)), "dst")
    elif key == "eco_level":
        await journal.reserve(item, key, 2, 3)
    else:
        await journal.reserve(item, "target", 20.5, 21.0)
    return journal


@pytest.fixture
async def copies(tmp_path):
    trusted = tmp_path / "trusted-private" / DOMAIN
    copy = tmp_path / "rollback-private" / DOMAIN
    await (await reserve(trusted, "clock", yesterday=True)).finish("confirmed")
    await (await reserve(trusted, "target")).finish("aborted", None)
    shutil.copytree(trusted, copy)
    return trusted, copy


def snapshot(*roots):
    return {
        path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode)
        for root in roots
        for path in (*root.glob("*/latest.json"), *root.glob("p2-*.operation"))
    }


def run(trusted, copy, capsys, code):
    before = snapshot(trusted, copy)
    assert check.main([str(trusted), str(copy)]) == code
    logged = capsys.readouterr()
    assert not logged.err
    for private in (OWNER, HOST, UNIQUE, str(trusted), str(copy), WHEN.isoformat()):
        assert private not in logged.out
    assert snapshot(trusted, copy) == before
    report = json.loads(logged.out)
    assert report["ready"] is (code == 0)
    return report


def edit(path, **values):
    path.write_text(json.dumps({**json.loads(path.read_bytes()), **values}))


async def test_multiple_owners_are_read_without_rewriting(copies, capsys):
    trusted, copy = copies
    await (await reserve(trusted, "target", owner="second")).finish("confirmed", None)
    shutil.copytree(trusted, copy, dirs_exist_ok=True)
    (trusted / "t300-writes-private.jsonl").write_text("unrelated")
    report = run(trusted, copy, capsys, 0)
    assert report["status"] == "identical" and not report["reasons"]
    assert report["entries"] == 2 and report["journals"] == 3
    assert report["markers"] == 3
    assert report["pending_before"] == report["pending_after"] == 0
    assert report["resolved"] == 0


def legacy_record(tmp_path, kind, *, pending=False):
    trusted = tmp_path / "trusted" / DOMAIN
    path = trusted / f"{kind}-{OWNER}" / "latest.json"
    path.parent.mkdir(parents=True)
    record = {
        "operation_id": "1" * 32,
        "entry_id": OWNER,
        "unique_id": UNIQUE,
        "host": HOST,
        "port": 4196,
        "status": "unconfirmed" if pending else "confirmed",
    }
    if kind == "bde":
        record.update(
            key="boost",
            requested=True,
            previous=False,
            missing_confirmation="unknown" if pending else None,
            resolution=None,
            observed=None,
        )
    else:
        record.update(
            target=WHEN.isoformat(), source="manual", automatic_day=None, resolved=False
        )
    path.write_text(json.dumps(record))
    path.chmod(0o600)
    return trusted, shutil.copytree(trusted, tmp_path / "copy" / DOMAIN)


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("source", ["trusted", "copy"])
async def test_entry_collision_in_one_inventory(
    tmp_path, monkeypatch, capsys, kind, source
):
    trusted, copy = legacy_record(tmp_path, kind)
    side = trusted if source == "trusted" else copy
    extra = tmp_path / "extra" / DOMAIN
    await reserve(extra, kind, owner=OWNER.upper())
    # Present distinct entries from a case-sensitive backup even on macOS.
    original = type(side).iterdir

    def combined(path):
        yield from original(path)
        if path == side:
            yield from original(extra)

    monkeypatch.setattr(type(side), "iterdir", combined)
    assert run(trusted, copy, capsys, 2)["reasons"] == ["ambiguous_entry"]


async def test_identical_copies_cannot_split_ownership_by_case(tmp_path, capsys):
    trusted, copy = legacy_record(tmp_path, "bde")
    clock = await reserve(trusted, "clock", owner=OWNER.upper())
    await clock.finish("confirmed")
    shutil.copytree(trusted, copy, dirs_exist_ok=True)
    assert run(trusted, copy, capsys, 2)["reasons"] == ["ambiguous_entry"]


@pytest.mark.parametrize("kind", ["bde", "clock"])
def test_legacy_record_does_not_accept_a_stray_marker(tmp_path, capsys, kind):
    trusted, copy = legacy_record(tmp_path, kind)
    assert run(trusted, copy, capsys, 0)["markers"] == 0
    for root in (trusted, copy):
        marker = root / f"p2-{kind}-{OWNER}.operation"
        marker.write_text("1" * 32)
        marker.chmod(0o600)
    assert run(trusted, copy, capsys, 2)["reasons"] == ["marker_mismatch"]


@pytest.mark.parametrize("kind", ["bde", "clock"])
async def test_resolving_a_legacy_intent_can_add_its_marker(tmp_path, capsys, kind):
    trusted, copy = legacy_record(tmp_path, kind, pending=True)
    journal = await open_journal(copy, kind, entry())
    if kind == "bde":
        await journal.resolve("passive", False)
    else:
        await journal.resolve()
    report = run(trusted, copy, capsys, 1)
    assert report["reasons"] == ["pending_reconciled"]
    assert report["markers"] == report["resolved"] == 1
    assert run(copy, trusted, capsys, 2)["reasons"] == ["marker_mismatch"]


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize(
    "fault",
    ["wrong", "missing", "both", "hardlink", "symlink", "orphan", "wrong_version"],
)
async def test_marker_pair_is_required_and_independent(copies, capsys, kind, fault):
    trusted, copy = copies
    name = f"p2-{kind}-{OWNER}.operation"
    folder = copy / f"{kind}-{OWNER}"
    marker = copy / name
    if fault == "wrong":
        marker.write_text("0" * 32)
    elif fault == "wrong_version":
        edit(folder / "latest.json", operation_marker=True)
    elif fault == "orphan":
        shutil.rmtree(folder)
    else:
        marker.unlink()
        if fault == "both":
            (trusted / name).unlink()
        if fault == "hardlink":
            marker.hardlink_to(trusted / name)
        if fault == "symlink":
            marker.symlink_to(trusted / name)
    assert run(trusted, copy, capsys, 2)["reasons"] == [
        {"hardlink": "shared_files", "orphan": "orphan_marker"}.get(
            fault, "marker_mismatch"
        )
    ]


@pytest.mark.parametrize("key", ["clock", "eco_level"])
async def test_valid_preceding_record_loses_a_lock_on_fresh_load(copies, capsys, key):
    trusted, copy = copies
    latest = await reserve(trusted, key)
    assert latest.blocked
    old = await open_journal(copy, key, entry())
    assert old.record.operation_id != latest.record.operation_id
    if key == "clock":
        assert latest.automatic_attempted(WHEN) and not old.automatic_attempted(WHEN)
    for left, right in ((trusted, copy), (copy, trusted)):
        assert run(left, right, capsys, 2)["reasons"] == ["different_operation"]


@pytest.mark.parametrize("name", [CLOCK, PANEL])
@pytest.mark.parametrize("missing", ["file", "directory"])
async def test_partial_restore_or_entire_missing_marker(copies, capsys, name, missing):
    trusted, copy = copies
    path = copy / name
    path.unlink()
    if missing == "directory":
        path.parent.rmdir()
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize("kind", ["bde", "clock"])
async def test_case_changed_names_cannot_hide_a_pending_command(tmp_path, capsys, kind):
    # One closed record remains in both copies. The rollback lost a second,
    # pending operation whose files were renamed during transfer.
    trusted, copy = legacy_record(tmp_path, "clock" if kind == "bde" else "bde")
    pending = await reserve(trusted, kind)
    assert pending.blocked
    for name in (f"{kind}-{OWNER}", f"p2-{kind}-{OWNER}.operation"):
        (trusted / name).rename(trusted / name.upper())
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize("name", [CLOCK, PANEL])
async def test_rollback_requires_exact_record_name_on_every_filesystem(
    copies, capsys, name
):
    trusted, copy = copies
    path = copy / name
    path.rename(path.with_name("LATEST.JSON"))
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize(
    ("key", "method"),
    [
        ("clock", None),
        ("eco_level", "manual"),
        ("eco_level", "panel"),
        ("target", "passive"),
    ],
)
async def test_resolved_pending_is_for_review_only(copies, capsys, key, method):
    trusted, copy = copies
    journal = await reserve(trusted, key)
    if key != "clock":
        await journal.finish("unconfirmed", "readback", conflict="room")
    shutil.copytree(trusted, copy, dirs_exist_ok=True)
    report = run(trusted, copy, capsys, 1)
    assert report["reasons"] == ["pending"]
    assert report["pending_before"] == report["pending_after"] == 1
    assert journal.record.operation_id not in str(report)
    settled = await open_journal(copy, key, entry())
    if key == "clock":
        await settled.resolve()
    elif key == "eco_level":
        await settled.resolve(method, 3)
    else:
        await settled.resolve("passive", 21.0)
    report = run(trusted, copy, capsys, 1)
    assert report["status"] == "review"
    assert report["reasons"] == ["pending_reconciled"]
    assert report["resolved"] == 1 and not report["pending_after"]
    assert run(copy, trusted, capsys, 2)["reasons"] == ["record_changed"]


@pytest.mark.parametrize(
    ("key", "changes"),
    [
        ("clock", {"status": "confirmed"}),
        ("clock", {"source": "initial", "resolved": True}),
        ("clock", {"source": "manual", "resolved": True, "automatic_day": None}),
        ("target", {"missing_confirmation": None, "status": "confirmed"}),
        ("target", {"missing_confirmation": None, "status": "aborted"}),
        ("target", {"resolution": "passive", "observed": 21.0, "conflict": "room"}),
        (
            "target",
            {
                "resolution": "passive",
                "observed": 21.0,
                "requested": 21.0,
                "previous": 20.5,
            },
        ),
        (
            "target",
            {
                "resolution": "passive",
                "observed": 21.0,
                "missing_confirmation": "cyclic_values",
            },
        ),
        ("eco_level", {"resolution": "passive", "observed": 2}),
        ("target", {"resolution": "panel", "observed": 21.0}),
    ],
)
async def test_even_the_same_id_cannot_overwrite_a_result(copies, capsys, key, changes):
    trusted, copy = copies
    await reserve(trusted, key)
    shutil.copytree(trusted, copy, dirs_exist_ok=True)
    edit(copy / (CLOCK if key == "clock" else PANEL), **changes)
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize("name", [PANEL, CLOCK])
@pytest.mark.parametrize(
    "bad", ["owner", "host", "empty_dns", "bad_ipv6", "port", "id", "duplicate", "mode"]
)
async def test_invalid_snapshots_cannot_validate_each_other(copies, capsys, name, bad):
    trusted, copy = copies
    path = trusted / name
    if bad == "duplicate":
        path.write_text('{"status":"confirmed",' + path.read_text()[1:])
    elif bad == "mode":
        path.chmod(0o644)
    else:
        edit(
            path,
            **{
                "owner": {"entry_id": "other"},
                "host": {"host": " "},
                "empty_dns": {"host": "."},
                "bad_ipv6": {"host": "[bad:ip]"},
                "port": {"port": 0},
                "id": {"unique_id": []},
            }[bad],
        )
    shutil.copy2(path, copy / name)
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


async def test_mixed_historical_endpoint_is_for_review(copies, capsys):
    trusted, copy = copies
    edit(copy / PANEL, host="previous-gateway.test")
    assert run(trusted, copy, capsys, 2)["reasons"] == ["binding_changed"]
    shutil.copy2(copy / PANEL, trusted / PANEL)
    assert run(trusted, copy, capsys, 1)["reasons"] == ["binding_review"]


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("host", ["192.0.2.015", "0xc000020f", "192\u30020.2.015"])
def test_identical_legacy_gateways_still_need_a_clear_binding(
    tmp_path, capsys, kind, host
):
    trusted, copy = legacy_record(tmp_path, kind)
    name = PANEL if kind == "bde" else CLOCK
    for root in (trusted, copy):
        edit(root / name, host=host)
    assert run(trusted, copy, capsys, 1)["reasons"] == ["binding_review"]
    # Never choose one interpretation on behalf of the user.
    edit(copy / name, host="192.0.2.15")
    assert run(trusted, copy, capsys, 2)["reasons"] == ["binding_changed"]
    edit(trusted / name, host="192.0.2.15")
    assert run(trusted, copy, capsys, 0)["status"] == "identical"


async def test_empty_shared_changed_and_aliased_files_fail(
    copies, tmp_path, monkeypatch
):
    trusted, copy = copies
    empty = tmp_path / "empty"
    empty.mkdir()
    assert check.verify(trusted, empty)["reasons"] == ["no_history"]
    assert check.verify(trusted, trusted)["reasons"] == ["shared_files"]
    path = copy / CLOCK
    path.unlink()
    path.hardlink_to(trusted / CLOCK)
    assert check.verify(trusted, copy)["reasons"] == ["shared_files"]
    path.unlink()
    path.symlink_to(trusted / CLOCK)
    assert check.verify(trusted, copy)["reasons"] == ["invalid_file"]
    path.unlink()
    shutil.copy2(trusted / CLOCK, path)
    read = check._snapshot

    def change(root, kind, owner, *stamps):
        result = read(root, kind, owner, *stamps)
        if root == copy and kind == "clock":
            with path.open("ab") as out:
                out.write(b" ")
        return result

    monkeypatch.setattr(check, "_snapshot", change)
    assert check.verify(trusted, copy)["reasons"] == ["snapshot_changed"]


@pytest.mark.parametrize("key", ["clock", "target"])
@pytest.mark.parametrize("source", ["trusted", "copy"])
async def test_rotation_cannot_hide_a_pending_command(
    copies, tmp_path, capsys, monkeypatch, key, source
):
    trusted, copy = copies
    changing = trusted if source == "trusted" else copy
    older = shutil.copytree(changing, tmp_path / "old")
    saved = tmp_path / "saved"
    await reserve(changing, key)
    read = check._snapshot

    def rotate(root, kind, owner, *stamps):
        if root != changing or kind != ("clock" if key == "clock" else "bde"):
            return read(root, kind, owner, *stamps)
        # Both inventories see the new operation. Only the read sees the
        # older but internally consistent journal and its matching marker.
        changing.rename(saved)
        older.rename(changing)
        try:
            return read(root, kind, owner, *stamps)
        finally:
            changing.rename(older)
            saved.rename(changing)

    monkeypatch.setattr(check, "_snapshot", rotate)
    assert run(trusted, copy, capsys, 2)["reasons"] == ["snapshot_changed"]


@pytest.mark.parametrize("kind", ["bde", "clock"])
@pytest.mark.parametrize("marker", [False, True])
async def test_descriptor_must_belong_to_inventoried_snapshot(
    copies, tmp_path, monkeypatch, capsys, kind, marker
):
    trusted, copy = copies
    name = f"p2-{kind}-{OWNER}.operation" if marker else f"{kind}-{OWNER}/latest.json"
    target = copy / name
    other = shutil.copy2(target, tmp_path / "different-file")
    original = os.open

    def redirect(path, *args, **kwargs):
        return original(other if path == target else path, *args, **kwargs)

    monkeypatch.setattr(os, "open", redirect)
    assert run(trusted, copy, capsys, 2)["reasons"] == ["snapshot_changed"]


@pytest.mark.parametrize("stage", ["open", "resolved", "manual_aborted"])
async def test_alignment_is_for_review_and_does_not_confirm_the_write(
    copies, capsys, stage
):
    trusted, copy = copies
    journal = await reserve(trusted, "clock")
    if stage != "open":
        await journal.resolve()
    if stage == "manual_aborted":
        item = entry()
        journal = await open_journal(trusted, "clock", item)
        await journal.reserve(item, WHEN + timedelta(minutes=5), "manual")
        await journal.finish("aborted")
    assert journal.automatic_paused
    shutil.copytree(trusted, copy, dirs_exist_ok=True)
    observed = await open_journal(copy, "clock", entry())
    await observed.resolve(aligned=True)
    report = run(trusted, copy, capsys, 1)
    assert report["reasons"] == (
        ["clock_pause_lifted", "pending_reconciled"]
        if stage == "open"
        else ["clock_pause_lifted"]
    )
    assert report["resolved"] == report["pending_before"] == int(stage == "open")
    assert report["pending_after"] == 0
    assert run(copy, trusted, capsys, 2)["reasons"] == ["record_changed"]
    edit(copy / CLOCK, source="initial")
    assert run(trusted, copy, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize("resolved", [False, True])
async def test_legacy_observation_does_not_release_the_pause(
    tmp_path, capsys, resolved
):
    trusted, copy = legacy_record(tmp_path, "clock", pending=True)
    for root in (trusted, copy):
        edit(root / CLOCK, resolved=resolved)
    before = snapshot(trusted, copy)
    item = entry()
    journal = await open_journal(copy, "clock", item)
    assert journal.blocked is not resolved and journal.automatic_paused
    with pytest.raises(ValueError):
        await journal.reserve(item, WHEN + timedelta(days=1), "reconnect")
    assert snapshot(trusted, copy) == before
    await journal.resolve(aligned=True)
    report = run(trusted, copy, capsys, 1)
    assert "clock_pause_lifted" in report["reasons"]
    assert report["resolved"] == int(not resolved)


async def test_removing_pause_field_cannot_count_as_clock_alignment(copies, capsys):
    trusted, copy = copies
    await (await reserve(trusted, "clock")).resolve()
    item = entry()
    journal = await open_journal(trusted, "clock", item)
    await journal.reserve(item, WHEN + timedelta(minutes=5), "manual")
    await journal.finish("aborted")
    assert journal.automatic_paused
    shutil.copytree(trusted, copy, dirs_exist_ok=True)
    path = copy / CLOCK
    data = json.loads(path.read_bytes())
    del data["automatic_paused"]
    path.write_text(json.dumps(data))
    assert run(trusted, copy, capsys, 2)["reasons"] == ["record_changed"]
