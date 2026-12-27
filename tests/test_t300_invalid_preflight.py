"""Hide only the failed T300 observation while preserving the original sample."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_t300_control_runtime import prepared as prepared
from tests.test_t300_individual_setup import (
    CHANGES,
    STARTUP,
    _change,
    _controls,
    _select,
)
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer


def _replace_words(runtime, monkeypatch, replacements):
    read = runtime.unit.read_holding_registers

    async def override(start, count):
        words = await read(start, count)
        return [replacements.get(start + i, value) for i, value in enumerate(words)]

    monkeypatch.setattr(runtime.unit, "read_holding_registers", override)


@pytest.mark.parametrize(
    ("key", "invalid"),
    [(key, 0xFFFF) for key in CHANGES]
    + [("legionella_config", 2), ("legionella_config", 0x8000)],
)
async def test_invalid_target_word_hides_only_its_sensor_and_keeps_reservation(
    hass, entry, peer, monkeypatch, key, invalid
):
    runtime = entry.runtime_data
    setting = SETTINGS[key]
    value = setting.data_key
    cache = dict(runtime.data)
    sample = dict(runtime.published_poll)
    domain = "binary_sensor" if setting.kind == "flag" else "sensor"
    sensor = er.async_get(hass).async_get_entity_id(
        domain, c.DOMAIN, f"{entry.unique_id}_{value}"
    )
    initial = hass.states.get(sensor).state
    assert initial not in ("unknown", "unavailable")
    words = {setting.address: invalid}
    _replace_words(runtime, monkeypatch, words)
    with pytest.raises(HomeAssistantError) as error:
        await _change(hass, key, _controls(hass, entry)[key])
    assert error.value.translation_key == "t300_register_pending"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, *setting.block)]
    pending = runtime.reference_guard.pending
    assert pending["intent"]["capability"] == key
    assert runtime.data == cache and runtime.published_poll == sample
    assert runtime.reported_values == {**cache, value: None}
    assert hass.states.is_state(sensor, "unavailable")
    assert not _controls(hass, entry)

    # A good sample restores the reading only. No implicit reconciliation.
    words.clear()
    peer.calls.clear()
    await runtime.async_refresh()
    assert peer.calls == list(REFERENCE_RANGES)
    assert hass.states.is_state(sensor, initial)
    assert runtime.reference_guard.pending == pending
    assert not _controls(hass, entry)


async def test_invalid_unchanged_requests_stay_hidden_independently_until_fresh(
    hass, entry, peer, monkeypatch
):
    runtime = entry.runtime_data
    cache = dict(runtime.data)
    words = {25: 2, 0: 0xFFFE}
    _replace_words(runtime, monkeypatch, words)
    with pytest.raises(CommandRejected, match="preflight_read_failed"):
        await runtime.async_set_legionella(False)
    with pytest.raises(CommandRejected, match="preflight_read_failed"):
        await runtime.async_set_target_temperature(cache["target_temperature"])
    assert not runtime.reference_guard.pending
    assert not runtime.commands.inhibited
    peer.calls.clear()
    result = await runtime.async_set_setting(
        "display_standby", cache["display_standby"]
    )
    assert result.status == "unchanged"
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 9, 2)]
    assert _controls(hass, entry).keys() == CHANGES.keys() - {
        "legionella_config",
        "target_temperature",
    }
    assert runtime.reported_values == {
        **cache,
        "legionella_configured": None,
        "target_temperature": None,
    }
    peer.calls.clear()
    with pytest.raises(CommandRejected, match="configuration_not_observed"):
        await runtime.async_set_legionella(True)
    with pytest.raises(CommandRejected, match="configuration_not_observed"):
        await runtime.async_set_target_temperature(51)
    assert not peer.calls
    del words[0]
    await runtime.async_refresh()
    assert runtime.reported_values == {**cache, "legionella_configured": None}
    assert _controls(hass, entry).keys() == CHANGES.keys() - {"legionella_config"}
    words.clear()
    await runtime.async_refresh()
    assert _controls(hass, entry).keys() == CHANGES.keys()
    assert peer.calls == [*REFERENCE_RANGES, *REFERENCE_RANGES]


async def test_legacy_h25_invalid_noop_clears_the_separate_display_value(prepared):
    _, owner, port, guard = prepared
    port.words[3, 25] = 2
    with pytest.raises(CommandRejected, match="preflight_read_failed"):
        await owner.async_set_legionella(False)
    assert owner.control_state["legionella_config"] is None
    assert not guard.pending and not port.writes
    port.words[3, 25] = 1
    await owner.async_refresh()
    assert owner.control_state["legionella_config"] is True
    assert "legionella_configured" not in owner.reported_values


@pytest.mark.parametrize(
    ("register", "raw", "reason"),
    [
        ((4, 81), 37, "unsupported_t300_firmware"),
        ((3, 39), 0, "t300_modbus_write_not_enabled"),
    ],
)
async def test_refusal_before_reading_the_setting_preserves_its_observation(
    prepared, register, raw, reason
):
    _, owner, port, guard = prepared
    before = len(port.calls)
    port.words[register] = raw
    with pytest.raises(CommandRejected, match=reason):
        await owner.async_set_legionella(True)
    assert (3, 25) not in port.calls[before:]
    assert owner.control_state["legionella_config"] is False
    assert not guard.pending and not port.writes


@pytest.mark.parametrize("failure", [OSError, asyncio.CancelledError])
async def test_interrupted_target_read_keeps_reservation_without_a_write(
    prepared, failure
):
    _, owner, port, guard = prepared
    port.words[3, 25] = failure()
    expected = CommandRejected if failure is OSError else failure
    with pytest.raises(expected):
        await owner.async_set_legionella(True)
    assert owner.control_state["legionella_config"] is None
    assert guard.pending["intent"]["capability"] == "legionella_config"
    assert not port.writes


async def test_retired_receiver_cannot_publish_an_invalid_preflight(
    hass, entry, peer, monkeypatch
):
    old = entry.runtime_data
    read = old.unit.read_holding_registers

    async def retire(start, count):
        words = await read(start, count)
        if start == 25:
            _select(hass, entry, ["boost_configured"])
            return [2]
        return words

    monkeypatch.setattr(old.unit, "read_holding_registers", retire)
    with pytest.raises(CommandRejected, match="preflight_read_failed"):
        await old.async_set_legionella(True)
    await hass.async_block_till_done()
    assert peer.calls == [(4, 81, 1), (3, 39, 1), (3, 25, 1), *STARTUP]
    assert entry.runtime_data is not old
    assert old.reported_values["legionella_configured"] is False
    assert entry.runtime_data.reported_values["legionella_configured"] is False
    assert entry.runtime_data.reference_guard.pending == old.reference_guard.pending
