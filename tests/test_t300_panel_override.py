"""Protect T300 panel edits seen while an HA operation is waiting, without I/O."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import t300_commands
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_t300_individual_setup import CHANGES, _change, _controls, _request
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer


async def _queue_during_poll(runtime, key, monkeypatch, replacements):
    """Change one regular poll only. Any subsequent preflight sees the original."""
    read = runtime.unit.read_holding_registers
    request = None

    async def panel_edit(start, count):
        nonlocal request
        words = await read(start, count)
        if request is None:
            assert runtime.operation_lock.locked()
            request = asyncio.create_task(_request(runtime, key))
            await asyncio.sleep(0)
            assert not request.done()
        return [replacements.get(start + i, value) for i, value in enumerate(words)]

    with monkeypatch.context() as local:
        local.setattr(runtime.unit, "read_holding_registers", panel_edit)
        await runtime.async_refresh()
    assert request is not None
    return request


@pytest.mark.parametrize("key", CHANGES)
@pytest.mark.parametrize("invalid", [False, True])
async def test_panel_edit_seen_by_poll_cancels_waiting_request(
    entry, peer, monkeypatch, key, invalid
):
    """A later return to A cannot silently restore the old HA request."""
    runtime = entry.runtime_data
    address, target, _ = CHANGES[key]
    setting = SETTINGS[key]
    previous = runtime.reported_values[setting.data_key]
    assert previous != setting.decode(target)
    request = await _queue_during_poll(
        runtime, key, monkeypatch, {address: 0xFFFF if invalid else target}
    )
    with pytest.raises(CommandRejected, match="t300_before_value_changed"):
        await request
    assert runtime.reported_values[setting.data_key] == (
        None if invalid else setting.decode(target)
    )
    assert peer.calls == list(REFERENCE_RANGES)
    assert not runtime.reference_guard.pending and not runtime.commands.inhibited


@pytest.mark.parametrize("key", CHANGES)
async def test_panel_change_and_return_invalidate_only_older_requests(entry, peer, key):
    """Even when both changes were observed, comparing just the last value fails."""
    runtime = entry.runtime_data
    setting = SETTINGS[key]
    previous = setting.encode(runtime.reported_values[setting.data_key])
    address, target, _ = CHANGES[key]
    async with runtime.operation_lock:
        request = asyncio.create_task(_request(runtime, key))
        await asyncio.sleep(0)
        assert not request.done()
        runtime._observe_setting(key, target)
        runtime._observe_setting(key, previous)
    with pytest.raises(CommandRejected, match="t300_before_value_changed"):
        await request
    assert not peer.calls and not runtime.reference_guard.pending

    result = await _request(runtime, key)
    assert result.status == "readback_verified"
    assert [call for call in peer.calls if call[0] == 6] == [(6, address, target)]


@pytest.mark.parametrize("replacements", [{}, {10: 1}, {10: 0xFFFF}])
async def test_same_value_or_unrelated_edit_allows_queued_request(
    entry, peer, monkeypatch, replacements
):
    """H10 shares a block with H9 but is not part of the D03 command."""
    runtime = entry.runtime_data
    request = await _queue_during_poll(
        runtime, "display_standby", monkeypatch, replacements
    )
    assert (await request).status == "readback_verified"
    assert peer.calls == [
        *REFERENCE_RANGES,
        (4, 81, 1),
        (3, 39, 1),
        (3, 9, 2),
        (6, 9, 12),
        (3, 9, 2),
    ]


async def test_revocation_takes_priority_over_changed_setting(hass, entry, peer):
    runtime = entry.runtime_data
    key = "display_standby"
    entity_id = _controls(hass, entry)[key]
    async with runtime.operation_lock:
        request = asyncio.create_task(_request(runtime, key))
        await asyncio.sleep(0)
        assert not request.done()
        runtime._observe_setting(key, 11)
        er.async_get(hass).async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
    with pytest.raises(CommandRejected, match="t300_command_intent_revoked"):
        await request
    assert not peer.calls and not runtime.reference_guard.pending
    assert runtime.reported_values[key] == 11


SHARED_BLOCKS = (
    ("target_temperature", "boost_configured", "operation_enabled", "heat_rod_target"),
    ("display_standby", "pv_priority_configured"),
)
PAIRS = [
    (first, queued)
    for block in SHARED_BLOCKS
    for first in block
    for queued in block
    if first != queued
]


def _edit_one_reply(monkeypatch, runtime, key, read_number, replacement):
    """Only alter the simulated panel in one complete multi-register reply."""
    setting = SETTINGS[key]
    read = runtime.unit.read_holding_registers
    seen = 0

    async def edited(start, count):
        nonlocal seen
        words = await read(start, count)
        if (start, count) == setting.block:
            seen += 1
            if seen == read_number:
                words[setting.address - start] = replacement
        return words

    monkeypatch.setattr(runtime.unit, "read_holding_registers", edited)


@pytest.mark.parametrize(("first", "queued"), PAIRS)
@pytest.mark.parametrize("read_number", [1, 2], ids=["preflight", "readback"])
@pytest.mark.parametrize("invalid", [False, True], ids=["edit", "invalid"])
async def test_block_seen_during_another_command_revokes_only_older_request(
    entry, peer, monkeypatch, first, queued, read_number, invalid
):
    runtime = entry.runtime_data
    raw = 0xFFFF if invalid else CHANGES[queued][1]
    original = dict(runtime.reported_values)
    sample = dict(runtime.published_poll)
    _edit_one_reply(monkeypatch, runtime, queued, read_number, raw)
    async with runtime.operation_lock:
        active = asyncio.create_task(_request(runtime, first))
        waiting = asyncio.create_task(_request(runtime, queued))
        await asyncio.sleep(0)
        assert not active.done() and not waiting.done()

    result, refusal = await asyncio.gather(active, waiting, return_exceptions=True)
    assert result.status == "readback_verified"
    address, target, _ = CHANGES[first]
    block = (3, *SETTINGS[first].block)
    assert peer.calls == [(4, 81, 1), (3, 39, 1), block, (6, address, target), block]
    assert isinstance(refusal, CommandRejected)
    assert str(refusal) == "t300_before_value_changed"
    assert not runtime.reference_guard.pending and not runtime.commands.inhibited
    expected = {**original, SETTINGS[first].data_key: CHANGES[first][2]}
    if read_number == 2:
        expected[SETTINGS[queued].data_key] = None if invalid else CHANGES[queued][2]
    assert runtime.reported_values == expected
    assert runtime.published_poll == sample


@pytest.mark.parametrize(
    ("first", "queued"),
    [
        ("heat_rod_target", "target_temperature"),
        ("operation_enabled", "boost_configured"),
        ("display_standby", "pv_priority_configured"),
        ("legionella_config", "operation_enabled"),
    ],
)
async def test_unchanged_shared_value_keeps_the_other_request(
    entry, peer, first, queued
):
    runtime = entry.runtime_data
    async with runtime.operation_lock:
        requests = [
            asyncio.create_task(_request(runtime, key)) for key in (first, queued)
        ]
        await asyncio.sleep(0)
        assert not any(task.done() for task in requests)
    results = await asyncio.gather(*requests)
    assert all(result.status == "readback_verified" for result in results)
    assert [call for call in peer.calls if call[0] == 6] == [
        (6, *CHANGES[first][:2]),
        (6, *CHANGES[queued][:2]),
    ]


async def test_ha_service_keeps_the_latest_complete_block_without_extra_poll(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    ids = _controls(hass, entry)
    key = "target_temperature"
    first = "heat_rod_target"
    _edit_one_reply(monkeypatch, runtime, key, 2, 503)
    await _change(hass, first, ids[first])
    assert float(hass.states.get(ids[key]).state) == 50.3
    assert runtime.reported_values[key] == 50.3
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 0, 4), (6, 3, 431), (3, 0, 4)]
    # A subsequent request has to use the new baseline. A return to 49.5
    # at the next preflight must not cause another write.
    peer.calls.clear()
    with pytest.raises(HomeAssistantError) as error:
        await _change(hass, key, ids[key])
    assert error.value.translation_key == "t300_before_value_changed"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 0, 4)]
    assert float(hass.states.get(ids[key]).state) == 49.5
    assert not runtime.reference_guard.pending


@pytest.mark.parametrize(("word", "state"), [(1, "on"), (0xFFFF, "unavailable")])
async def test_other_word_reaches_ha_even_if_active_command_expires(
    hass, entry, peer, monkeypatch, word, state
):
    runtime = entry.runtime_data
    ids = _controls(hass, entry)
    pv = ids["pv_priority_configured"]
    assert hass.states.is_state(pv, "off")
    read = runtime.unit.read_holding_registers
    now = 0

    async def delayed(start, count):
        nonlocal now
        words = await read(start, count)
        if (start, count) == (9, 2):
            now += 2_000_000_000
            words[1] = word
        return words

    monkeypatch.setattr(runtime.unit, "read_holding_registers", delayed)
    monkeypatch.setattr(
        t300_commands, "time", SimpleNamespace(monotonic_ns=lambda: now)
    )
    with pytest.raises(HomeAssistantError) as error:
        await _change(hass, "display_standby", ids["display_standby"])
    assert error.value.translation_key == "t300_preflight_expired"
    assert not runtime.reference_guard.pending
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2)]
    assert hass.states.is_state(pv, state)


@pytest.mark.parametrize("key", CHANGES)
async def test_ha_service_reports_intervening_change_even_after_return(
    hass, entry, peer, key, monkeypatch
):
    runtime = entry.runtime_data
    entity_id = _controls(hass, entry)[key]
    original = hass.states.get(entity_id).state
    setting = SETTINGS[key]
    previous = setting.encode(runtime.reported_values[setting.data_key])
    waiting = asyncio.Event()
    apply = runtime.commands.apply

    async def entering_queue(*args, **kwargs):
        waiting.set()
        return await apply(*args, **kwargs)

    monkeypatch.setattr(runtime.commands, "apply", entering_queue)
    async with runtime.operation_lock:
        request = asyncio.create_task(_change(hass, key, entity_id))
        async with asyncio.timeout(2):
            await waiting.wait()
        assert not request.done()
        runtime._observe_setting(key, CHANGES[key][1])
        assert hass.states.get(entity_id).state != original
        runtime._observe_setting(key, previous)
    with pytest.raises(HomeAssistantError) as error:
        await request
    assert error.value.translation_key == "t300_before_value_changed"
    assert hass.states.get(entity_id).state == original
    assert not peer.calls and not runtime.reference_guard.pending
