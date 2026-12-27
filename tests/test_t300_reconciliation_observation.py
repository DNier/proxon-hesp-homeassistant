"""A fresh T300 observation is separate from releasing a pending write."""

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_commands import (
    CommandRejected,
    CommandUnconfirmed,
)
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_t300_control_runtime import prepared as prepared
from tests.test_t300_individual_setup import (
    CHANGES,
    _change,
    _check_reload,
    _controls,
    _select,
)
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer
from tests.test_t300_invalid_preflight import _replace_words


@pytest.mark.parametrize("key", CHANGES)
@pytest.mark.parametrize("lost_echo", [False, True], ids=["readback", "lost_echo"])
async def test_display_changes_between_poll_and_explicit_reconciliation(
    hass, entry, peer, monkeypatch, key, lost_echo
):
    runtime = entry.runtime_data
    setting = SETTINGS[key]
    address, requested, target = CHANGES[key]
    block = (3, *setting.block)
    sensor = er.async_get(hass).async_get_entity_id(
        "binary_sensor" if setting.kind == "flag" else "sensor",
        c.DOMAIN,
        f"{entry.unique_id}_{setting.data_key}",
    )
    initial = hass.states.get(sensor).state
    old = setting.encode(runtime.reported_values[setting.data_key])
    assert old != requested
    peer.lose_echo = lost_echo
    with monkeypatch.context() as local:
        _replace_words(runtime, local, {address: old})
        with pytest.raises(HomeAssistantError) as error:
            await _change(hass, key, _controls(hass, entry)[key])
    assert error.value.translation_key == "t300_register_pending"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), block, (6, address, requested)] + (
        [] if lost_echo else [block]
    )
    pending = runtime.reference_guard.pending
    assert not _controls(hass, entry)
    assert hass.states.is_state(sensor, "unavailable")

    # A regular poll sees the request take effect but cannot settle the write.
    peer.calls.clear()
    if lost_echo:
        peer.lose_echo = False
        _select(hass, entry, [key])
        await _check_reload(hass, entry, peer, [key])
        runtime = entry.runtime_data
    else:
        await runtime.async_refresh()
        assert peer.calls == list(REFERENCE_RANGES)
        peer.calls.clear()
    assert runtime.reported_values[setting.data_key] == target
    assert hass.states.get(sensor).state not in ("unknown", "unavailable", initial)
    cache = dict(runtime.reported_values)
    poll = runtime.published_poll
    previous = runtime.commands.last_result

    async def check(expected):
        return await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_command",
            {
                "config_entry_id": entry.entry_id,
                "operation_id": pending["operation_id"],
                "expected_raw": expected,
            },
            blocking=True,
            return_response=True,
        )

    # The display changes back before the deliberate read. HA must not
    # report the previous poll as current or clear the pending operation.
    observed = {address: old}
    _replace_words(runtime, monkeypatch, observed)
    for word, expected, state, value in (
        (old, requested, initial, setting.decode(old)),
        (0xFFFF, old, "unavailable", None),
    ):
        observed[address] = word
        with pytest.raises(HomeAssistantError) as rejected:
            await check(expected)
        assert rejected.value.translation_key == "t300_reconciliation_failed"
        assert peer.calls == [(4, 81, 1), block]
        assert runtime.reference_guard.pending == pending
        assert runtime.commands.last_result == previous
        assert runtime.commands.inhibited and not _controls(hass, entry)
        assert runtime.published_poll is poll
        assert hass.states.get(sensor).state == state
        assert runtime.reported_values == {**cache, setting.data_key: value}
        peer.calls.clear()
    observed[address] = old
    result = await check(old)
    assert result["status"] == "explicitly_reconciled"
    assert result["after_raw"] == old and not result["write_attempted"]
    assert peer.calls == [(4, 81, 1), block]
    assert runtime.reference_guard.pending is None
    assert key in _controls(hass, entry)
    assert hass.states.get(sensor).state == initial


@pytest.mark.parametrize("retire", [False, True])
async def test_failed_journal_save_can_only_report_to_current_owner(
    prepared, monkeypatch, retire
):
    _, runtime, port, guard = prepared
    port.mode = "lost_ack"
    with pytest.raises(CommandUnconfirmed):
        await runtime.async_set_target_temperature(50)
    pending = guard.pending
    await runtime.async_refresh()
    assert runtime.reported_values["target_temperature"] == 50
    port.calls.clear()
    port.words[3, 0] = 490

    async def failed_save(*args, **kwargs):
        if retire:
            runtime.commands.close()
        raise OSError("simulated storage failure")

    monkeypatch.setattr(guard, "resolve", failed_save)
    code = "owner_unavailable" if retire else "reconciliation_not_saved"
    with pytest.raises(CommandRejected, match=code):
        await runtime.async_reconcile_command(
            operation_id=pending["operation_id"], expected_raw=490
        )
    assert runtime.reported_values["target_temperature"] == (50 if retire else 49)
    assert port.calls == [(4, 81), (3, 0)] and port.writes == 1
    assert guard.pending == pending and runtime.commands.inhibited
