"""HA lifecycle with an actual file guard, fake port and delayed listener."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp import t300_control_setup as setup
from custom_components.proxon_hesp.const import (
    CONF_PROFILE,
    DOMAIN,
    PROFILE_T300,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_CONTROL_GUARD_CREATED as MARKED,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_LEGIONELLA_CONTROL as D04,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_READ_STRATEGY as STRATEGY,
)
from custom_components.proxon_hesp.const import (
    CONF_T300_REFERENCE_STOPPED as STOP,
)
from custom_components.proxon_hesp.const import (
    T300_READ_ESPHOME_REFERENCE as REFERENCE,
)
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
    WritePolicy,
)
from custom_components.proxon_hesp.t300_write_guard import WriteGuardError
from tests.test_t300 import WORDS
from tests.test_t300_optin_setup import SyntheticPort


@pytest.fixture
async def site(hass, tmp_path, monkeypatch):
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="synthetic-t300-guard",
        data={CONF_PROFILE: PROFILE_T300, "host": "synthetic.test", "port": 4196},
        options={D04: True},
    )
    entry.add_to_hass(hass)
    state = SimpleNamespace(
        entry=entry,
        words={**WORDS, (3, 25): 0},
        events=[],
        ports=[],
        started=asyncio.Event(),
        release=asyncio.Event(),
        ledger=tmp_path / DOMAIN / f"t300-writes-{entry.entry_id}.jsonl",
        marker=tmp_path / DOMAIN / f"t300-write-guard-created-{entry.entry_id}.json",
    )

    def strict(config):
        port = SyntheticPort(state, strict=True)
        assert config == port.config
        return port

    async def hold_listener(_hass, _entry):
        state.started.set()
        await state.release.wait()

    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    monkeypatch.setattr(setup, "T300StrictPort", strict)
    monkeypatch.setattr(
        "custom_components.proxon_hesp.t300_connection.async_update_t300_entry",
        hold_listener,
    )
    try:
        yield state
    finally:
        state.release.set()
        await hass.async_block_till_done()
        if entry.state is ConfigEntryState.LOADED:
            assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.fixture
async def active(hass, site):
    assert await hass.config_entries.async_setup(site.entry.entry_id)
    await hass.async_block_till_done()
    assert site.entry.options[MARKED] is True
    site.runtime = site.entry.runtime_data
    site.guard = site.runtime.commands.write_guard
    site.port = site.runtime.unit
    assert site.port.connected and site.port is site.runtime.control_owner.port
    assert site.guard is site.runtime.control_owner.guard
    assert site.runtime._control_owner_current()
    return site


async def test_normal_d04_owner_uses_one_port_and_resolves_once(active):
    before = len(active.port.calls)
    result = await active.runtime.async_set_legionella(True)
    assert result.status == "readback_verified"
    assert active.port.calls[before:] == [
        (4, 81),
        (3, 39),
        (3, 25),
        (6, 25, 1),
        (3, 25),
    ]
    assert active.ports == [active.port]
    assert active.port.writes == 1 and active.guard.pending is None


@pytest.mark.parametrize(
    "event", ["strategy", "stop", "unmark", "off_on", "endpoint_back"]
)
async def test_listener_delay_cannot_release_an_obsolete_owner(hass, active, event):
    entry = active.entry
    old = dict(entry.options)
    previous = active.ledger.read_bytes()
    calls = list(active.port.calls)
    update = hass.config_entries.async_update_entry
    async with active.runtime.operation_lock:
        queued = asyncio.create_task(active.runtime.async_set_legionella(True))
        await asyncio.sleep(0)
        if event == "strategy":
            update(entry, options={**old, STRATEGY: REFERENCE})
        elif event == "stop":
            update(entry, options={**old, STOP: True})
        elif event == "unmark":
            update(entry, options={D04: True})
        elif event == "off_on":
            update(entry, options={**old, D04: False})
            update(entry, options=old)
        else:
            data = dict(entry.data)
            update(entry, data={**data, "host": "changed.invalid"})
            update(entry, data=data)
        await asyncio.wait_for(active.started.wait(), 2)
        assert not queued.done() and not active.runtime.closing
    with pytest.raises(CommandRejected, match="owner_unavailable"):
        await queued
    assert not active.guard.pending and active.ledger.read_bytes() == previous
    assert not active.port.writes and active.port.calls == calls


@pytest.mark.parametrize(
    "event",
    [
        "disabled",
        "unloading",
        "not_loaded",
        "superseded",
        "replaced",
        "detached",
        "swapped_port",
    ],
)
async def test_inactive_or_replaced_entry_cannot_authorize(hass, active, event):
    entry = active.entry
    runtime = active.runtime
    calls = list(active.port.calls)
    with pytest.MonkeyPatch.context() as mp:
        try:
            if event == "disabled":
                mp.setattr(entry, "disabled_by", ConfigEntryDisabler.USER)
            elif event == "unloading":
                entry.mock_state(hass, ConfigEntryState.UNLOAD_IN_PROGRESS)
            elif event == "not_loaded":
                entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
            elif event == "superseded":
                mp.setattr(entry, "runtime_data", object())
            elif event == "replaced":
                mp.setattr(
                    hass.config_entries, "async_get_entry", lambda _key: object()
                )
            elif event == "detached":
                mp.setattr(runtime, "control_owner", None)
            else:
                mp.setattr(
                    runtime,
                    "unit",
                    SimpleNamespace(config=active.port.config, connected=True),
                )
            with pytest.raises(CommandRejected, match="owner_unavailable"):
                await runtime.async_set_legionella(True)
        finally:
            if entry.state is not ConfigEntryState.LOADED:
                entry.mock_state(hass, ConfigEntryState.LOADED)
    assert active.port.calls == calls and not active.guard.pending


async def test_reversed_permission_at_dispatch_keeps_the_pending_intent(hass, active):
    real = active.port.write_register_once

    async def change(*args, **kwargs):
        original = dict(active.entry.options)
        hass.config_entries.async_update_entry(
            active.entry, options={**original, D04: False}
        )
        hass.config_entries.async_update_entry(active.entry, options=original)
        assert active.guard.pending
        return await real(*args, **kwargs)

    with patch.object(active.port, "write_register_once", change):
        with pytest.raises(CommandRejected, match="owner_unavailable"):
            await active.runtime.async_set_legionella(True)
    assert active.port.writes == 0 and active.guard.pending
    data = active.ledger.read_bytes()
    reloaded = await setup.async_load_control_guard(hass, active.entry)
    assert reloaded.pending == active.guard.pending
    assert data == active.ledger.read_bytes()


@pytest.mark.parametrize("missing", ["ledger", "marker"])
async def test_guard_lost_between_prepare_and_start(hass, site, missing):
    owner = await setup.async_prepare_control_owner(
        hass, site.entry, WritePolicy(True, frozenset({"legionella_config"}))
    )
    path = getattr(site, missing)
    path.unlink()
    with pytest.raises((setup.ControlSetupError, WriteGuardError)):
        await owner.async_start()
    assert not path.exists() and not site.events


@pytest.mark.parametrize("missing", ["ledger", "marker", "corrupt_marker"])
async def test_missing_history_after_load_prevents_write(active, missing):
    if missing == "corrupt_marker":
        active.marker.write_bytes(b"{")
    else:
        getattr(active, missing).unlink()
    snapshot = {p: p.read_bytes() for p in (active.marker, active.ledger) if p.exists()}
    with pytest.raises(CommandRejected, match="durable_intent_not_saved"):
        await active.runtime.async_set_legionella(True)
    assert active.port.writes == 0 and not active.guard.ready
    assert snapshot == {
        p: p.read_bytes() for p in (active.marker, active.ledger) if p.exists()
    }


async def test_missing_marker_after_attempt_keeps_uncertain_intent(active):
    write = active.port.write_register_once

    async def remove_after_send(*args, **kwargs):
        await write(*args, **kwargs)
        active.marker.unlink()

    with patch.object(active.port, "write_register_once", remove_after_send):
        with pytest.raises(CommandUnconfirmed):
            await active.runtime.async_set_legionella(True)
    assert active.port.writes == 1 and not active.guard.ready and active.guard.pending
    assert not active.marker.exists()
    assert b'"kind":"verified"' not in active.ledger.read_bytes()
