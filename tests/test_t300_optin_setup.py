"""Real HA entry lifecycles with synthetic owners and private local guards.

No sockets or physical device data are used. Marker-specific faults are covered
separately by the control-setup tests; this file exercises the integration wiring.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import async_remove_entry, t300
from custom_components.proxon_hesp.const import (
    CONF_PROFILE,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_UNIT_ID,
    DOMAIN,
    PROFILE_T300,
)
from custom_components.proxon_hesp.t300_acquisition import T300Acquisition
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
)
from custom_components.proxon_hesp.t300_connection import (
    async_unload_t300_entry,
    async_update_t300_entry,
    command_guard_binding,
)
from custom_components.proxon_hesp.t300_strict_port import StrictPortConfig
from custom_components.proxon_hesp.t300_write_guard import T300WriteGuard
from tests.test_t300 import WORDS
from tests.test_t300_commands import Port


class SyntheticPort(Port):
    """Keep the peer state across replacement owners, without any transport."""

    def __init__(self, state, *, strict):
        super().__init__()
        self.state = state
        self.strict = strict
        self.config = StrictPortConfig("synthetic.test", 4196, 20)
        self.words = state.words
        self.connected = not strict
        self.single_frame_writes_verified = strict
        self.disconnect_calls = 0
        state.ports.append(self)

    def require_timeout(self, _seconds):
        pass

    def set_message_spacing(self, _seconds):
        pass

    async def start(self):
        assert not any(port.connected for port in self.state.ports if port is not self)
        self.state.events.append("strict_start")
        self.connected = True

    async def disconnect(self):
        self.disconnect_calls += 1
        if not self.strict:
            self.state.events.append("native_disconnect_started")
            self.state.disconnect_started.set()
            await self.state.disconnect_release.wait()
        self.connected = False
        self.state.events.append("strict_closed" if self.strict else "native_closed")

    async def close(self):
        await self.disconnect()


@pytest.fixture
async def setup_state(hass, tmp_path, monkeypatch):
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    state = SimpleNamespace(
        words={**WORDS, (3, 25): 0},
        ports=[],
        guards=[],
        ledger_paths={},
        events=[],
        entries=[],
        disconnect_started=asyncio.Event(),
        disconnect_release=asyncio.Event(),
    )
    state.disconnect_release.set()

    def native(*_args):
        return SyntheticPort(state, strict=False)

    async def prepare(_hass, entry, policy):
        if not policy.enabled:
            return None
        path = tmp_path / f"guard-{entry.entry_id}.jsonl"
        state.ledger_paths[entry.entry_id] = path
        guard = T300WriteGuard(
            path,
            entry.entry_id,
            binding=command_guard_binding(entry),
            require_existing=path.exists(),
        )
        await guard.initialize()
        state.guards.append(guard)
        port = SyntheticPort(state, strict=True)
        return SimpleNamespace(
            port=port,
            guard=guard,
            policy=policy,
            async_start=port.start,
            async_close=port.close,
        )

    async def load_readonly(_hass, entry):
        path = state.ledger_paths.get(entry.entry_id)
        if path is None:
            return None
        guard = T300WriteGuard(
            path,
            entry.entry_id,
            binding=command_guard_binding(entry),
            require_existing=True,
        )
        await guard.initialize()
        state.guards.append(guard)
        return guard

    def entry(*, enabled=True):
        item = MockConfigEntry(
            domain=DOMAIN,
            title="Synthetic T300",
            unique_id="synthetic-t300-optin",
            data={
                CONF_PROFILE: PROFILE_T300,
                "host": "synthetic.test",
                "port": 4196,
                CONF_UNIT_ID: 20,
            },
            options={CONF_T300_LEGIONELLA_CONTROL: enabled},
        )
        item.add_to_hass(hass)
        state.entries.append(item)
        return item

    state.entry = entry
    with (
        patch(
            "custom_components.proxon_hesp.t300_connection.async_get_unit",
            side_effect=native,
        ),
        patch(
            "custom_components.proxon_hesp.t300_control_setup.async_prepare_control_owner",
            side_effect=prepare,
        ),
        patch(
            "custom_components.proxon_hesp.t300_control_setup.async_load_control_guard",
            side_effect=load_readonly,
        ),
    ):
        yield state
        state.disconnect_release.set()
        for item in state.entries:
            if item.state is ConfigEntryState.LOADED:
                await hass.config_entries.async_unload(item.entry_id)
        await hass.async_block_till_done()


async def test_optin_adds_only_d04_and_uses_one_owner_for_all_reads(hass, setup_state):
    entry = setup_state.entry()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    port = runtime.unit
    assert port.strict and port.connected
    assert len(setup_state.ports) == 1
    assert len(port.calls) == 18
    assert port.calls[-1] == (3, 25)
    assert runtime.control_capabilities == frozenset({"legionella_config"})
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(entities) == 19
    assert sum(item.domain == "switch" for item in entities) == 1
    assert {item.domain for item in entities} == {"sensor", "binary_sensor", "switch"}
    assert len({item.device_id for item in entities}) == 1
    assert port.writes == 0
    assert setup_state.guards[0].pending is None


@pytest.mark.parametrize("enabled", [False, True])
async def test_title_only_reconfigure_preserves_running_acquisition(
    hass, setup_state, enabled
):
    entry = setup_state.entry(enabled=enabled)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.acquisition.start(60, [])
    capture_id = runtime.acquisition.recorder.status()["capture_id"]
    with (
        patch(
            "custom_components.proxon_hesp.t300_connection.async_probe_t300"
        ) as probe,
        patch.object(hass.config_entries, "async_reload") as reload_entry,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
            data={**entry.data, "name": "Renamed T300"},
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "t300_acquisition_active"}
    assert entry.title == "Synthetic T300"
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is runtime
    assert runtime.closing is False
    assert runtime.acquisition.recording
    assert runtime.acquisition.recorder.status()["capture_id"] == capture_id
    assert runtime.unit.connected
    assert runtime.unit.writes == 0
    probe.assert_not_called()
    reload_entry.assert_not_called()


@pytest.mark.parametrize("enabled", [False, True])
async def test_failed_recording_survives_reload_for_paged_recovery(
    hass, setup_state, tmp_path, enabled
):
    hass.config.config_dir = str(tmp_path)
    entry = setup_state.entry(enabled=enabled)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    acquired = runtime.acquisition
    summary = await acquired.start(60, [])
    journal = tmp_path / DOMAIN / summary["journal_file"]
    journal.rename(tmp_path / "original-header")
    await runtime.async_refresh()
    assert acquired.summary()["journal_error"] == "journal_append_failed"
    expected = acquired.recorder.export()["records"]
    assert len(expected) >= 17
    for _ in range(2):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        active = entry.runtime_data
        assert active is not runtime
        assert active.acquisition.summary()["journal_error"] == "journal_append_failed"
        assert not active.acquisition.recording
        reads = len(active.unit.calls)
        recovered = []
        cursor = 0
        while len(recovered) < len(expected):
            page = await hass.services.async_call(
                DOMAIN,
                "read_t300_acquisition",
                {
                    "config_entry_id": entry.entry_id,
                    "capture_id": summary["capture_id"],
                    "after_sequence": cursor,
                    "limit": 4,
                },
                blocking=True,
                return_response=True,
            )
            assert page["next_sequence"] > cursor
            cursor = page["next_sequence"]
            recovered.extend(page["records"])
        assert recovered == expected
        assert not page["has_more"]
        assert len(active.unit.calls) == reads
        assert not journal.exists()
        with pytest.raises(ValueError, match="t300_journal_failed"):
            await active.acquisition.start(60, [], replace=True)
    assert not any(port.writes for port in setup_state.ports)


async def test_closed_recording_removed_before_reload_is_bound_to_original_device(
    hass, setup_state, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    entry = setup_state.entry(enabled=False)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    acquired = runtime.acquisition
    info = await acquired.start(60, [])
    await runtime.async_refresh()
    assert (await acquired.stop())["journal_error"] is None
    expected = acquired.recorder.export()["records"]
    assert expected
    moved = (tmp_path / DOMAIN / info["journal_file"]).rename(tmp_path / "saved")
    original = moved.read_bytes()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    recovered = entry.runtime_data.acquisition
    assert recovered.summary()["journal_error"] == "journal_changed"
    assert recovered.recorder.export()["records"] == expected
    assert not recovered.recording and not recovered.due()
    binding = command_guard_binding(entry)
    for key in ("entry_unique_id", "endpoint_sha256", "unit_id", "entry_id"):
        other = T300Acquisition(hass)
        if key == "entry_id":
            other.bind("another-entry", binding)
        else:
            other.bind(entry.entry_id, {**binding, key: "different"})
        assert other.summary()["status"] == "idle"
        assert not other.recorder.export()["records"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await async_remove_entry(hass, entry)
    fresh = T300Acquisition(hass)
    fresh.bind(entry.entry_id, binding)
    assert fresh.summary()["status"] == "idle"
    assert not fresh.recorder.export()["records"]
    assert moved.read_bytes() == original
    assert not any(port.writes for port in setup_state.ports)


async def test_reload_waits_for_native_disconnect_before_starting_strict(
    hass, setup_state
):
    entry = setup_state.entry(enabled=False)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    old_runtime = entry.runtime_data
    setup_state.disconnect_release.clear()
    hass.config_entries.async_update_entry(
        entry, options={CONF_T300_LEGIONELLA_CONTROL: True}
    )
    await asyncio.wait_for(setup_state.disconnect_started.wait(), 2)
    assert old_runtime.closing
    assert old_runtime.unit.connected
    assert "strict_start" not in setup_state.events
    assert len(setup_state.ports) == 1
    setup_state.disconnect_release.set()
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not old_runtime
    assert setup_state.events.index("native_closed") < setup_state.events.index(
        "strict_start"
    )
    assert sum(port.connected for port in setup_state.ports) == 1
    assert sum(port.writes for port in setup_state.ports) == 0


async def test_cancelled_unload_waits_for_native_disconnect_to_finish(
    hass, setup_state
):
    entry = setup_state.entry(enabled=False)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    setup_state.disconnect_release.clear()
    unloading = asyncio.create_task(async_unload_t300_entry(hass, entry))
    await asyncio.wait_for(setup_state.disconnect_started.wait(), 2)
    for _ in range(2):
        unloading.cancel()
        await asyncio.sleep(0)
        assert not unloading.done()
        assert runtime.unit.connected
    setup_state.disconnect_release.set()
    with pytest.raises(asyncio.CancelledError):
        await unloading
    assert not runtime.unit.connected
    assert runtime.unit.disconnect_calls == 1
    assert runtime.closing
    assert "strict_start" not in setup_state.events
    assert runtime.unit.writes == 0


@pytest.mark.parametrize("phase", ["first_refresh", "platform_forward"])
@pytest.mark.parametrize("enabled", [False, True])
async def test_setup_failure_closes_the_acquired_owner(
    hass, setup_state, phase, enabled
):
    entry = setup_state.entry(enabled=enabled)
    if phase == "first_refresh":
        setup_state.words[4, 13] = OSError("synthetic failed core read")
        context = patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            wraps=hass.config_entries.async_forward_entry_setups,
        )
    else:
        context = patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            side_effect=RuntimeError("synthetic platform setup failure"),
        )
    with context as forward:
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert len(setup_state.ports) == 1
    port = setup_state.ports[0]
    assert not port.connected
    assert port.disconnect_calls == 1
    assert port.writes == 0
    assert all(guard.pending is None for guard in setup_state.guards)
    if phase == "first_refresh":
        forward.assert_not_called()


async def test_disable_revokes_a_queued_write_before_reload_listener_runs(
    hass, setup_state
):
    entry = setup_state.entry()
    listener_started = asyncio.Event()
    listener_release = asyncio.Event()

    async def delayed_listener(hass, entry):
        listener_started.set()
        await listener_release.wait()
        await async_update_t300_entry(hass, entry)

    with patch(
        "custom_components.proxon_hesp.t300_connection.async_update_t300_entry",
        new=delayed_listener,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.operation_lock.acquire()
    queued = asyncio.create_task(runtime.async_set_legionella(True))
    try:
        await asyncio.sleep(0)
        assert not queued.done()
        hass.config_entries.async_update_entry(
            entry, options={CONF_T300_LEGIONELLA_CONTROL: False}
        )
        await asyncio.wait_for(listener_started.wait(), 2)
        assert not runtime.closing
        runtime.operation_lock.release()
        with pytest.raises(CommandRejected, match="owner_unavailable"):
            await queued
        assert runtime.unit.writes == 0
        assert runtime.control_owner.guard.pending is None
    finally:
        if runtime.operation_lock.locked():
            runtime.operation_lock.release()
        listener_release.set()
        if not queued.done():
            queued.cancel()
    await hass.async_block_till_done()
    assert not entry.runtime_data.commands.policy.enabled
    assert not entry.runtime_data.control_capabilities
    assert entry.runtime_data.unit.writes == 0


async def test_pending_survives_disable_and_reenable_without_replay(hass, setup_state):
    entry = setup_state.entry()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    original = entry.runtime_data
    original.unit.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await original.async_set_legionella(True)
    pending = original.control_owner.guard.pending
    ledger = setup_state.ledger_paths[entry.entry_id]
    after_uncertain = ledger.read_bytes()
    assert original.unit.writes == 1

    hass.config_entries.async_update_entry(
        entry, options={CONF_T300_LEGIONELLA_CONTROL: False}
    )
    await hass.async_block_till_done()
    assert not entry.runtime_data.commands.policy.enabled
    assert not entry.runtime_data.control_capabilities
    assert entry.runtime_data.commands.write_guard.pending == pending
    assert entry.runtime_data.unit.writes == 0
    assert not entry.runtime_data.unit.strict
    assert ledger.read_bytes() == after_uncertain
    assert not original.unit.connected

    hass.config_entries.async_update_entry(
        entry, options={CONF_T300_LEGIONELLA_CONTROL: True}
    )
    await hass.async_block_till_done()
    reopened = entry.runtime_data
    assert reopened.control_owner.guard.pending == pending
    assert reopened.commands.inhibited
    assert ledger.read_bytes() == after_uncertain
    with pytest.raises(CommandRejected, match="outcome_unconfirmed"):
        await reopened.async_set_legionella(False)
    assert sum(port.writes for port in setup_state.ports) == 1
    assert ledger.read_bytes() == after_uncertain

    result = await reopened.commands.reconcile(
        expected_raw=1, expected_operation_id=pending["operation_id"]
    )
    assert result.write_attempted is False
    assert reopened.control_owner.guard.pending is None
    assert sum(port.writes for port in setup_state.ports) == 1
    assert ledger.read_bytes().startswith(after_uncertain)
    assert ledger.read_bytes() != after_uncertain


async def test_refused_unload_keeps_owner_and_revokes_queued_commands(
    hass, setup_state
):
    entry = setup_state.entry()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    with patch.object(
        hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)
    ):
        assert not await async_unload_t300_entry(hass, entry)
    assert runtime.unit.connected
    assert not runtime.closing
    assert runtime.commands.inhibited
    assert runtime.unit.disconnect_calls == 0
    assert runtime.unit.writes == 0
