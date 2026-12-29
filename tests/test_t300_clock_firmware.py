"""A later firmware observation supersedes the cached setup identity for D06."""

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_observation import _check


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
async def test_live_software_follows_explicit_checks_without_changing_poll_history(
    hass, calendar_entry
):
    entry, calls, words, _, _ = calendar_entry
    registry = er.async_get(hass)
    software = registry.async_get_entity_id(
        "sensor", c.DOMAIN, f"{entry.unique_id}_software"
    )
    registry.async_update_entity(software, disabled_by=None)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    calls.clear()
    runtime = entry.runtime_data
    initial = runtime.read_diagnostics["reference"]["initial_firmware_check"]
    before = dict(runtime.published_poll)
    assert hass.states.is_state(software, "0038")
    words[4, 81] = 37
    with pytest.raises(CommandRejected, match="unsupported_t300_firmware"):
        await runtime.async_set_legionella(False)
    assert calls == [(4, 81, 1)]
    assert hass.states.is_state(software, "unavailable")
    assert runtime.published_poll == before and runtime.data["software"] == "0038"
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["values"]["software"] is None
    assert report["read_diagnostics"]["reference"]["initial_firmware_check"] == initial
    calls.clear()
    await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES)
    assert hass.states.is_state(software, "unavailable")

    # A new explicit preflight can restore the firmware observation even
    # when the write itself remains disabled by F17.
    calls.clear()
    words[4, 81] = 38
    words[3, 39] = 0
    with pytest.raises(CommandRejected, match="t300_modbus_write_not_enabled"):
        await runtime.async_set_legionella(False)
    assert calls == [(4, 81, 1), (3, 39, 1)]
    assert hass.states.is_state(software, "0038")
    assert runtime.reported_values["software"] == "0038"


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
async def test_conflicting_firmware_blocks_new_comparison(hass, calendar_entry):
    entry, calls, words, clock, _ = calendar_entry
    runtime = entry.runtime_data
    await _check(hass, entry)
    last = dict(runtime.last_clock_comparison)
    calls.clear()
    words[4, 81] = 37
    with pytest.raises(CommandRejected, match="unsupported_t300_firmware"):
        await runtime.async_set_legionella(False)
    assert calls == [(4, 81, 1)]
    calls.clear()
    await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES)
    calls.clear()
    clock[1] = 11
    with pytest.raises(ServiceValidationError) as err:
        await _check(hass, entry)
    assert err.value.translation_key == "t300_clock_read_unavailable"
    assert not calls
    assert runtime.last_clock_comparison == last
    assert runtime.last_clock_status == "read_failed"
    assert runtime.read_diagnostics["reference"]["last_manual_clock_pair"] is None


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
@pytest.mark.parametrize("conflict", [True, False])
async def test_firmware_reconfirmation_starts_new_pair_only_after_conflict(
    hass, calendar_entry, conflict
):
    entry, calls, words, _, _ = calendar_entry
    runtime = entry.runtime_data
    first = await _check(hass, entry)
    calls.clear()
    if conflict:
        words[4, 81] = 37
        with pytest.raises(CommandRejected, match="unsupported_t300_firmware"):
            await runtime.async_set_legionella(False)
        assert calls == [(4, 81, 1)]
        calls.clear()
    words[4, 81] = 38
    words[3, 39] = 0
    with pytest.raises(CommandRejected, match="t300_modbus_write_not_enabled"):
        await runtime.async_set_legionella(False)
    assert calls == [(4, 81, 1), (3, 39, 1)]
    calls.clear()
    result = await _check(hass, entry)
    assert calls == [(3, 200, 7)]
    assert result["comparison_pair"]["previous_at_utc"] == (
        None if conflict else first["observed_until_utc"]
    )
    if conflict:
        assert result["comparison_pair"]["status"] == "first_observation"
