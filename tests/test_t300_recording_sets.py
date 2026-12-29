"""Preserve entire T300 recording sets, including replaced and partial captures."""

import json
import os
import shutil
import uuid
from datetime import datetime, timedelta

import pytest

from tests.test_t300_acquisition import acquisition_owner as acquisition_owner
from tests.test_t300_reference_evidence import journal, record, write_rows
from tools.t300_journal import REFERENCE_RANGES
from tools.verify_t300_archive import verify as check_file
from tools.verify_t300_recordings import main, verify


async def _pair(owner, tmp_path, *, rejected=False):
    paths = []
    for replace in (False, True):
        status = await owner.acquisition.start(3600, [], replace=replace)
        await owner._async_update_data()
        if rejected and not replace:
            with pytest.raises(ValueError, match="invalid_count"):
                record(owner.acquisition.recorder, count=4)
        await owner.acquisition.stop()
        paths.append(tmp_path / "proxon_hesp" / status["journal_file"])
    return paths


def _read_rows(path):
    return [json.loads(row) for row in path.read_text().splitlines()]


def _compare_copies(path, tmp_path):
    return verify(path.parent, shutil.copytree(path.parent, tmp_path / "copy"))


@pytest.mark.parametrize("changed", [False, True])
async def test_replacement_retains_historical_block_profile(hass, tmp_path, changed):
    acquisition, old = await journal(hass, tmp_path)
    status = await acquisition.start(60, [], replace=True)
    for function, address, count in REFERENCE_RANGES:
        assert record(acquisition.recorder, function, address, count)
    await acquisition.stop()
    latest = old.with_name(status["journal_file"])

    # Recreate archived H201 metadata without enabling the legacy writer.
    for path in (old, latest):
        rows = _read_rows(path)
        if path == latest and changed:
            profile = ("esphome_reference_combined", "combined")
        else:
            profile = ("esphome_reference_clock", "h201")
        for row in (rows[0], rows[-1]):
            row.update(read_strategy=profile[0], control_mode=profile[1])
        write_rows(path, rows)
        assert check_file(path)["ready"]
    result = _compare_copies(old, tmp_path)
    if changed:
        assert result["reasons"] == ["inconsistent_predecessor"]
    else:
        assert result["status"] == "identical"


@pytest.mark.parametrize("overlap_ns", [0, 1])
async def test_replacement_uses_monotonic_order_despite_utc_step(
    acquisition_owner, tmp_path, overlap_ns
):
    old, latest = await _pair(acquisition_owner[1], tmp_path)
    rows = _read_rows(old)
    following = _read_rows(latest)
    stop_ns = following[0]["started_monotonic_ns"] + overlap_ns
    elapsed = (stop_ns - rows[0]["started_monotonic_ns"]) / 1_000_000_000
    rows[-1].update(
        stopped_monotonic_ns=stop_ns,
        elapsed_seconds=elapsed,
        stopped_utc=(
            datetime.fromisoformat(rows[0]["started_utc"]) + timedelta(seconds=elapsed)
        ).isoformat(),
    )
    write_rows(old, rows)
    # The host clock was corrected backwards between the two captures.
    for row in following:
        for key, value in row.items():
            if key.endswith("_utc") and value:
                corrected = datetime.fromisoformat(value) - timedelta(hours=1)
                row[key] = corrected.isoformat()
    write_rows(latest, following)
    assert check_file(old)["ready"] and check_file(latest)["ready"]
    result = _compare_copies(old, tmp_path)
    if overlap_ns:
        assert result["reasons"] == ["inconsistent_predecessor"]
    else:
        assert result["status"] == "identical"


async def test_partial_predecessor_may_have_rejected_a_final_attempt(
    acquisition_owner, tmp_path
):
    old, latest = await _pair(acquisition_owner[1], tmp_path, rejected=True)
    rows = _read_rows(old)
    assert rows[-1]["rejected_records"] == 1
    assert _read_rows(latest)[0]["first_sequence"] == rows[-2]["sequence"] + 2
    write_rows(old, rows[:-1])
    assert _compare_copies(old, tmp_path)["status"] == "review"


@pytest.mark.parametrize(
    "case", ["missing_tail", "count", "sequence", "time", "header"]
)
async def test_partial_predecessor_still_bounds_successor(
    acquisition_owner, tmp_path, case
):
    old, latest = await _pair(acquisition_owner[1], tmp_path)
    rows = _read_rows(old)[:-1]
    following = _read_rows(latest)
    if case == "missing_tail":
        rows.pop()
    elif case == "count":
        for row in (following[0], following[-1]):
            row["replaced_capture"]["records"] -= 1
        write_rows(latest, following)
    elif case == "sequence":
        rows[-1]["sequence"] = following[0]["first_sequence"]
    elif case == "header":
        rows = rows[:1]
        elapsed = following[0]["started_monotonic_ns"] - rows[0]["started_monotonic_ns"]
        rows[0]["elapsed_seconds"] = (elapsed + 1) / 1_000_000_000
    else:
        end_ns = following[0]["started_monotonic_ns"] + 1
        delta = end_ns - rows[-1]["request_end_monotonic_ns"]
        rows[-1]["request_end_monotonic_ns"] = end_ns
        rows[-1]["duration_ns"] += delta
        rows[-1]["utc_minus_monotonic_duration_ns"] -= delta
    write_rows(old, rows)
    assert not check_file(old)["ready"] and check_file(latest)["ready"]
    result = _compare_copies(old, tmp_path)
    if case == "missing_tail":
        assert result["status"] == "review"
    else:
        assert result["reasons"] == ["inconsistent_predecessor"]


async def test_partial_replacement_starts_after_prior_sequence_budget(
    acquisition_owner, tmp_path
):
    owner = acquisition_owner[1]
    _, middle = await _pair(owner, tmp_path)
    status = await owner.acquisition.start(3600, [], replace=True)
    await owner._async_update_data()
    await owner.acquisition.stop()
    latest = middle.with_name(status["journal_file"])
    write_rows(middle, _read_rows(middle)[:1])
    following = _read_rows(latest)
    for row in (following[0], following[-1]):
        row["replaced_capture"]["records"] += 1
    write_rows(latest, following)
    assert not check_file(middle)["ready"] and check_file(latest)["ready"]
    assert _compare_copies(middle, tmp_path)["reasons"] == ["inconsistent_predecessor"]


async def test_last_capture_alone_cannot_prove_retention(acquisition_owner, tmp_path):
    old, latest = await _pair(acquisition_owner[1], tmp_path)
    assert check_file(latest)["ready"]
    copy = shutil.copytree(old.parent, tmp_path / "copy")
    (copy / old.name).unlink()
    assert check_file(copy / latest.name)["ready"]

    assert verify(old.parent, copy)["reasons"] == ["different_recordings"]
    old.unlink()
    assert verify(old.parent, copy)["reasons"] == ["missing_predecessor"]


@pytest.mark.parametrize("side", ["reference", "candidate"])
@pytest.mark.parametrize("changed", ["prefix", "suffix", "both"])
async def test_renamed_last_capture_cannot_disappear_from_both_inventories(
    acquisition_owner, tmp_path, side, changed
):
    old, latest = await _pair(acquisition_owner[1], tmp_path)
    copy = shutil.copytree(old.parent, tmp_path / "copy")
    retained, missing = latest, copy / latest.name
    if side == "candidate":
        retained, missing = missing, retained
    missing.unlink()
    prefix = "t300-" if changed == "suffix" else "T300-"
    suffix = ".jsonl" if changed == "prefix" else ".JSONL"
    renamed = retained.with_name(prefix + retained.stem.removeprefix("t300-") + suffix)
    retained.rename(renamed)
    assert verify(old.parent, copy)["reasons"] == ["wrong_filename"]


async def test_independent_mixed_sets_are_read_only(
    acquisition_owner, hass, tmp_path, capsys
):

    old, latest = await _pair(acquisition_owner[1], tmp_path)
    _, block = await journal(hass, tmp_path)
    trusted = old.parent
    files = {path.name: path.read_bytes() for path in (old, latest, block)}
    copy = shutil.copytree(trusted, tmp_path / "other")
    (copy / "t300-writes-private.jsonl").write_text("private")
    (copy / "T300-WRITES-alt.JSONL").write_text("private")
    (trusted / "t300-Writes-Other.jsonl").write_text("private")
    assert main([str(trusted), str(copy)]) == 0
    out = capsys.readouterr().out
    assert all(key not in out for key in (*files, str(tmp_path), "private", "words"))
    assert json.loads(out) == {
        "status": "identical",
        "recordings": 3,
        "replacements": 1,
        "partial": 0,
        "warnings": [],
        "reasons": [],
    }
    for directory in (trusted, copy):
        assert {k: (directory / k).read_bytes() for k in files} == files


@pytest.mark.parametrize(
    "damage", ["content", "renamed", "symlink", "hardlink", "older_count", "fork"]
)
async def test_wrong_bytes_names_and_lineage_are_rejected(
    acquisition_owner, tmp_path, damage
):

    old, latest = await _pair(acquisition_owner[1], tmp_path)
    copy = shutil.copytree(old.parent, tmp_path / "other")
    target = copy / old.name
    if damage == "content":
        target.write_bytes(old.read_bytes().replace(b"{", b"{ ", 1))
        assert check_file(target)["ready"]
    elif damage == "renamed":
        for path in (old, target):
            path.rename(path.with_name("t300-wrong.jsonl"))
    elif damage in {"symlink", "hardlink"}:
        target.unlink()
        (target.symlink_to if damage == "symlink" else target.hardlink_to)(old)
    else:
        rows = _read_rows(latest)
        path = latest
        if damage == "older_count":
            for row in (rows[0], rows[-1]):
                row["replaced_capture"]["records"] -= 1
        else:
            uid = uuid.uuid4().hex
            path = latest.with_name(f"t300-{uid}.jsonl")
            for row in rows:
                row["capture_id"] = uid
            for row in (rows[0], rows[-1]):
                row["journal_file"] = path.name
        write_rows(path, rows)
        assert check_file(path)["ready"]
        shutil.copy2(path, copy)
    assert verify(old.parent, copy)["status"] == "invalid"


async def test_partial_bytes_survive_without_becoming_a_full_poll(
    hass, tmp_path, capsys
):

    _, path = await journal(hass, tmp_path, failed=True)
    copy = shutil.copytree(path.parent, tmp_path / "other")
    args = [str(path.parent), str(copy)]
    assert main(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["partial"] == 1 and result["reasons"] == ["partial_recordings"]
    path.write_text("private")
    assert main(args) == 2
    assert "private" not in capsys.readouterr().out


async def test_reject_swapped_source_during_open(hass, tmp_path, monkeypatch):

    _, path = await journal(hass, tmp_path)
    copy = shutil.copytree(path.parent, tmp_path / "copy")
    third = shutil.copy2(path, tmp_path / "replacement")
    original = os.open

    def redirect(name, *args, **kwargs):
        return original(third if name == path else name, *args, **kwargs)

    monkeypatch.setattr(os, "open", redirect)
    assert verify(path.parent, copy)["reasons"] == ["snapshot_changed"]


def test_empty_directories_are_no_evidence(tmp_path):

    assert verify(tmp_path, tmp_path)["reasons"] == ["no_recordings"]
