"""A failed journal closure cannot hide a valid T300 panel edit."""

import asyncio

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_t300_individual_setup import CHANGES, _controls, _request
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_invalid_preflight import _replace_words


@pytest.mark.parametrize("key", CHANGES)
@pytest.mark.parametrize("failure", ["storage", "cancel_pending", "cancel_saved"])
async def test_panel_edit_survives_interrupted_unsent_closure(
    hass, entry, peer, monkeypatch, key, failure
):
    runtime = entry.runtime_data
    guard = runtime.reference_guard
    resolve = guard.resolve
    setting = SETTINGS[key]
    address, target, value = CHANGES[key]
    observed = target if type(value) is bool else target + 1
    old = dict(runtime.reported_values)
    sample = runtime.published_poll
    sensor = er.async_get(hass).async_get_entity_id(
        "binary_sensor" if setting.kind == "flag" else "sensor",
        c.DOMAIN,
        f"{entry.unique_id}_{setting.data_key}",
    )
    initial = hass.states.get(sensor).state
    _replace_words(runtime, monkeypatch, {address: observed})

    async def interrupted(token, result, *, kind):
        assert kind == "reconciled" and result["error_code"] == "not_sent_preflight"
        assert result["after_raw"] == observed and not result["acknowledged"]
        if failure == "storage":
            raise OSError
        if failure == "cancel_saved":
            await resolve(token, result, kind=kind)
        raise asyncio.CancelledError

    monkeypatch.setattr(guard, "resolve", interrupted)
    if failure == "storage":
        with pytest.raises(CommandRejected, match="t300_reconciliation_not_saved"):
            await _request(runtime, key)
    else:
        with pytest.raises(asyncio.CancelledError):
            await _request(runtime, key)
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, *setting.block)]
    assert runtime.commands.last_result is None and runtime.published_poll is sample
    assert runtime.reported_values == {
        **old,
        setting.data_key: setting.decode(observed),
    }
    assert hass.states.get(sensor).state not in (initial, "unknown", "unavailable")
    pending = guard.pending
    assert (pending is None) == (failure == "cancel_saved")
    assert _controls(hass, entry).keys() == (
        CHANGES.keys() if pending is None else set()
    )
    await guard.reload()
    assert guard.pending == pending


@pytest.mark.parametrize("failure", [OSError, asyncio.CancelledError])
async def test_interrupted_closure_cannot_publish_to_retired_owner(
    entry, peer, monkeypatch, failure
):
    runtime = entry.runtime_data
    initial = dict(runtime.reported_values)
    _replace_words(runtime, monkeypatch, {9: 11})

    async def retired(*args, **kwargs):
        runtime.commands.close()
        raise failure

    monkeypatch.setattr(runtime.reference_guard, "resolve", retired)
    with pytest.raises(CommandRejected if failure is OSError else failure):
        await _request(runtime, "display_standby")
    assert runtime.reported_values == initial
    assert runtime.reference_guard.pending
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2)]
