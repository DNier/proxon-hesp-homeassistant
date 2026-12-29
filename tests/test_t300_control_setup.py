"""Private synthetic guard storage and fake lifecycle ports; no network I/O."""

import asyncio
import json
import os
import stat
import threading
from dataclasses import FrozenInstanceError

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300_control_setup as module
from custom_components.proxon_hesp.const import (
    CONF_T300_CONTROL_GUARD_CREATED as CREATED,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_LEGIONELLA_CONTROL as D04,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_STOPPED,
    T300_READ_ESPHOME_TARGET,
)
from custom_components.proxon_hesp.endpoint_history import async_foreign_history
from custom_components.proxon_hesp.t300_commands import WritePolicy
from custom_components.proxon_hesp.t300_write_guard import WriteGuardError
from custom_components.proxon_hesp.t300_write_plan import WriteRange

POLICY = WritePolicy(True, frozenset({"legionella_config"}))
INTENT = {
    "capability": "legionella_config",
    "address": 25,
    "requested_raw": 1,
    "before_raw": 0,
    "source_id": "synthetic-offline-test",
}


class Port:
    """Only a lifecycle test double; the real SDK has separate loopback tests."""

    def __init__(self, config):
        self.config = config
        self.started = self.closed = 0
        self.open = False
        self.entered = asyncio.Event()
        self.release = None

    async def start(self):
        self.started += 1
        self.open = True
        self.entered.set()
        if self.release is not None:
            await self.release.wait()

    async def close(self):
        self.closed += 1
        self.open = False


@pytest.fixture
def context(hass, tmp_path, monkeypatch):
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(
        domain="proxon_hesp",
        unique_id="synthetic-t300-identity",
        data={
            "profile": "t300_v38_modbus",
            "host": "SYNTHETIC.test",
            "port": 4196,
            "unit_id": 20,
        },
        options={D04: True, "unrelated": "retained"},
    )
    entry.add_to_hass(hass)
    monkeypatch.setattr(module, "T300StrictPort", Port)
    ledger = tmp_path / "proxon_hesp" / f"t300-writes-{entry.entry_id}.jsonl"
    marker = (
        tmp_path / "proxon_hesp" / f"t300-write-guard-created-{entry.entry_id}.json"
    )
    return hass, entry, ledger, marker


async def prepare(context, policy=POLICY):
    hass, entry, _ledger, _marker = context
    return await module.async_prepare_control_owner(hass, entry, policy)


async def test_default_disabled_does_not_touch_storage_or_construct_a_port(
    context, monkeypatch
):
    hass, entry, ledger, marker = context

    def forbidden(*args):
        pytest.fail("disabled setup performed storage or port work")

    monkeypatch.setattr(module, "T300StrictPort", forbidden)
    monkeypatch.setattr(module, "_marker", forbidden)
    assert await prepare(context, WritePolicy()) is None
    assert not ledger.exists() and not marker.exists()
    assert CREATED not in entry.options
    assert "proxon_hesp.t300_control_setup_locks" not in hass.data


async def test_first_prepare_is_local_private_frozen_and_explicit_start_only(context):
    hass, entry, ledger, marker = context
    owner = await prepare(context)
    assert owner.port.started == 0
    assert owner.guard.ready and owner.guard.pending is None
    assert owner.config.host == "synthetic.test"
    assert owner.guard.binding["unit_id"] == 20
    assert entry.options == {D04: True, CREATED: True, "unrelated": "retained"}
    saved = json.loads(marker.read_bytes())
    assert saved == {
        "format": 1,
        "entry_id": entry.entry_id,
        "guard_created": True,
        "binding": owner.guard.binding,
    }
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in (ledger, marker))
    with pytest.raises(FrozenInstanceError):
        owner.config = None
    with pytest.raises(FrozenInstanceError):
        owner.config.host = "changed.test"
    original = ledger.read_bytes(), marker.read_bytes()
    await owner.async_start()
    assert owner.port.started == 1 and owner.port.open
    await owner.async_close()
    assert owner.port.closed == 1 and not owner.port.open
    assert original == (ledger.read_bytes(), marker.read_bytes())


async def test_reload_and_disabled_mode_retain_pending_and_every_original_byte(context):
    hass, entry, ledger, marker = context
    owner = await prepare(context)
    token = await owner.guard.arm(INTENT)
    original = ledger.read_bytes(), marker.read_bytes()
    hass.config_entries.async_update_entry(entry, options={**entry.options, D04: False})
    assert await prepare(context, WritePolicy()) is None
    assert entry.options[CREATED] is True
    hass.config_entries.async_update_entry(entry, options={**entry.options, D04: True})
    reloaded = await prepare(context)
    assert reloaded.guard.pending["operation_id"] == token
    assert reloaded.guard.pending["intent"] == INTENT
    assert original == (ledger.read_bytes(), marker.read_bytes())
    assert reloaded.port.started == 0


@pytest.mark.parametrize("renamed", ["marker", "ledger", "both"])
async def test_renamed_history_is_not_a_fresh_owner(context, renamed):
    hass, entry, ledger, marker = context
    owner = await prepare(context)
    await owner.guard.arm(INTENT)
    # Simulate the crash between creating the files and saving the entry flag.
    hass.config_entries.async_update_entry(entry, options={D04: True})
    for kind, path in (("marker", marker), ("ledger", ledger)):
        if renamed in (kind, "both"):
            path.rename(path.with_suffix(path.suffix.upper()))
    root = ledger.parent
    saved = {p.name: p.read_bytes() for p in root.iterdir()}
    assert not await async_foreign_history(hass, ("other.test", 4197), None)
    with pytest.raises(module.ControlSetupError, match="invalid_t300_control_marker"):
        await module.async_load_control_guard(hass, entry)
    with pytest.raises(module.ControlSetupError, match="invalid_t300_control_marker"):
        await prepare(context)
    assert CREATED not in entry.options
    await hass.config_entries.async_remove(entry.entry_id)
    assert await async_foreign_history(hass, ("synthetic.test", 4196), None)
    assert {p.name: p.read_bytes() for p in root.iterdir()} == saved


async def test_saved_marker_is_authoritative_if_entry_flag_save_was_interrupted(
    context,
):
    hass, entry, ledger, marker = context
    await prepare(context)
    original = ledger.read_bytes(), marker.read_bytes()
    hass.config_entries.async_update_entry(entry, options={D04: True})
    assert (await prepare(context)).guard.ready
    assert entry.options[CREATED] is True
    assert original == (ledger.read_bytes(), marker.read_bytes())


@pytest.mark.parametrize("missing", ["ledger", "marker", "both"])
async def test_missing_history_with_monotonic_flag_is_never_recreated(context, missing):
    _hass, _entry, ledger, marker = context
    await prepare(context)
    for path in (
        (ledger, marker)
        if missing == "both"
        else (ledger if missing == "ledger" else marker,)
    ):
        path.unlink()
    before = {path: path.read_bytes() for path in (ledger, marker) if path.exists()}
    with pytest.raises(module.ControlSetupError, match="history_missing"):
        await prepare(context)
    assert before == {
        path: path.read_bytes() for path in (ledger, marker) if path.exists()
    }


async def test_orphan_ledger_without_marker_or_flag_is_not_adopted(context):
    hass, entry, ledger, marker = context
    await prepare(context)
    marker.unlink()
    hass.config_entries.async_update_entry(entry, options={D04: True})
    before = ledger.read_bytes()
    with pytest.raises(module.ControlSetupError, match="history_missing"):
        await prepare(context)
    assert ledger.read_bytes() == before and not marker.exists()
    assert CREATED not in entry.options


@pytest.mark.parametrize("fault", ["torn", "duplicate", "binding", "bool_format"])
async def test_marker_corruption_is_preserved_and_never_renamed(context, fault):
    _hass, _entry, ledger, marker = context
    await prepare(context)
    value = json.loads(marker.read_bytes())
    if fault == "torn":
        raw = b'{"format":'
    elif fault == "duplicate":
        raw = marker.read_bytes().replace(b'"format":1', b'"format":1,"format":1')
    else:
        if fault == "binding":
            value["binding"]["unit_id"] = 21
        else:
            value["format"] = True
        raw = json.dumps(value).encode()
    marker.write_bytes(raw)
    original_ledger = ledger.read_bytes()
    with pytest.raises(module.ControlSetupError):
        await prepare(context)
    assert marker.read_bytes() == raw and ledger.read_bytes() == original_ledger
    assert len(list(marker.parent.iterdir())) == 2


async def test_corrupt_ledger_cannot_be_reset_by_preparation(context):
    _hass, _entry, ledger, marker = context
    await prepare(context)
    ledger.write_bytes(ledger.read_bytes() + b'{"torn":')
    before = ledger.read_bytes(), marker.read_bytes()
    with pytest.raises(WriteGuardError):
        await prepare(context)
    assert before == (ledger.read_bytes(), marker.read_bytes())


@pytest.mark.parametrize("change", [{"host": "changed.test"}, {"unit_id": 21}])
async def test_new_endpoint_cannot_adopt_existing_control_history(context, change):
    hass, entry, ledger, marker = context
    await prepare(context)
    before = ledger.read_bytes(), marker.read_bytes()
    hass.config_entries.async_update_entry(entry, data={**entry.data, **change})
    with pytest.raises(module.ControlSetupError, match="marker_mismatch"):
        await prepare(context)
    assert before == (ledger.read_bytes(), marker.read_bytes())


@pytest.mark.parametrize("when", ["before", "after"])
async def test_marker_fsync_failure_does_not_release_a_prepared_owner(
    context, monkeypatch, when
):
    _hass, entry, ledger, marker = context
    real_create = module._create_marker
    real_sync = os.fsync

    def fail_create(path, data):
        def fail_sync(fd):
            if when == "after":
                real_sync(fd)
            raise OSError("private filesystem detail")

        with monkeypatch.context() as patch:
            patch.setattr(module.os, "fsync", fail_sync)
            real_create(path, data)

    monkeypatch.setattr(module, "_create_marker", fail_create)
    with pytest.raises(module.ControlSetupError, match="setup_failed") as caught:
        await prepare(context)
    assert "private" not in str(caught.value)
    assert ledger.exists() and marker.exists()
    assert CREATED not in entry.options


async def test_cancelled_marker_creation_drains_io_and_keeps_authoritative_history(
    context, monkeypatch
):
    _hass, entry, ledger, marker = context
    committed, release = threading.Event(), threading.Event()
    real_create = module._create_marker

    def held_create(path, data):
        real_create(path, data)
        committed.set()
        assert release.wait(5)

    monkeypatch.setattr(module, "_create_marker", held_create)
    task = asyncio.create_task(prepare(context))
    try:
        assert await asyncio.to_thread(committed.wait, 3)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    original = ledger.read_bytes(), marker.read_bytes()
    assert CREATED not in entry.options
    monkeypatch.setattr(module, "_create_marker", real_create)
    assert (await prepare(context)).guard.ready
    assert entry.options[CREATED] is True
    assert original == (ledger.read_bytes(), marker.read_bytes())


@pytest.mark.parametrize("change", ["opt_out", "endpoint"])
async def test_start_rechecks_explicit_opt_in_and_frozen_endpoint(context, change):
    hass, entry, _ledger, _marker = context
    owner = await prepare(context)
    if change == "opt_out":
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, D04: False}
        )
    else:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "host": "changed.test"}
        )
    with pytest.raises(module.ControlSetupError):
        await owner.async_start()
    assert owner.port.started == 0


async def test_legacy_stop_after_preparation_keeps_pending_journal(context):
    """A later stop must supersede a prepared legacy D04 grant before connect."""
    hass, entry, ledger, marker = context
    pending = await prepare(context)
    token = await pending.guard.arm(INTENT)
    await pending.async_close()
    original = ledger.read_bytes(), marker.read_bytes()
    reloaded = await prepare(context)
    assert reloaded.guard.pending["operation_id"] == token
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_T300_REFERENCE_STOPPED: True}
    )
    with pytest.raises(module.ControlSetupError, match="invalid_t300_control_policy"):
        await reloaded.async_start()
    with pytest.raises(module.ControlSetupError, match="invalid_t300_control_policy"):
        await reloaded.async_reconnect_for_read(lambda: True)
    assert reloaded.port.started == 0
    assert (ledger.read_bytes(), marker.read_bytes()) == original
    assert entry.options[CONF_T300_REFERENCE_STOPPED] is True


async def test_start_cancellation_closes_only_the_prepared_port(context):
    _hass, _entry, ledger, marker = context
    owner = await prepare(context)
    before = ledger.read_bytes(), marker.read_bytes()
    owner.port.release = asyncio.Event()
    task = asyncio.create_task(owner.async_start())
    await asyncio.wait_for(owner.port.entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert owner.port.closed == 1 and not owner.port.open
    assert before == (ledger.read_bytes(), marker.read_bytes())


async def test_cancelled_close_waits_for_owned_cleanup(context, monkeypatch):
    _hass, _entry, ledger, marker = context
    owner = await prepare(context)
    await owner.async_start()
    before = ledger.read_bytes(), marker.read_bytes()
    entered, release = asyncio.Event(), asyncio.Event()
    real_close = owner.port.close

    async def held_close():
        entered.set()
        await release.wait()
        await real_close()

    monkeypatch.setattr(owner.port, "close", held_close)
    task = asyncio.create_task(owner.async_close())
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert owner.port.closed == 1 and not owner.port.open
    assert before == (ledger.read_bytes(), marker.read_bytes())


@pytest.mark.parametrize("change", ["opt_out", "endpoint"])
async def test_start_revalidates_changes_while_marker_verification_is_awaited(
    context, monkeypatch, change
):
    hass, entry, _ledger, _marker = context
    owner = await prepare(context)
    entered, release = threading.Event(), threading.Event()
    real_marker = module._marker

    def held_marker(*args):
        result = real_marker(*args)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(module, "_marker", held_marker)
    task = asyncio.create_task(owner.async_start())
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        if change == "opt_out":
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, D04: False}
            )
        else:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "host": "changed.test"}
            )
    finally:
        release.set()
    with pytest.raises(module.ControlSetupError):
        await task
    assert owner.port.started == 0


async def test_explicit_d04_opt_in_is_required_before_any_storage_work(context):
    hass, entry, ledger, marker = context
    hass.config_entries.async_update_entry(entry, options={D04: False})
    with pytest.raises(module.ControlSetupError, match="opt_in_required"):
        await prepare(context)
    assert not ledger.exists() and not marker.exists()


async def test_optional_target_requires_a_separately_sourced_bounded_range(context):
    missing = WritePolicy(True, frozenset({"target_temperature"}))
    with pytest.raises(
        module.ControlSetupError, match="accepted_t300_temperature_range"
    ):
        await prepare(context, missing)
    policy = WritePolicy(
        True,
        frozenset({"target_temperature"}),
        WriteRange(25, 55, 0.5, "synthetic-explicit-device-acceptance"),
    )
    with pytest.raises(module.ControlSetupError, match="opt_in_required"):
        await prepare(context, policy)
    hass, entry, _, _ = context
    hass.config_entries.async_update_entry(
        entry, options={CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_TARGET}
    )
    owner = await prepare(context, policy)
    assert owner.policy == policy
    assert "device_datetime" not in owner.policy.allowed_capabilities
    assert owner.port.started == 0
