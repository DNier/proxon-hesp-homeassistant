"""A later firmware observation supersedes the cached setup identity for D06."""

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_observation import _check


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
