"""Optional HA clock diagnostics on the synthetic read-only 0038 peer."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300_clock_action import calendar_entry as calendar_entry

KEYS = ("clock_observed_local", "clock_difference_at_check")
STARTUP = [(4, 81, 1), *REFERENCE_RANGES]
SNAPSHOT = (3, 200, 7)
CHECKED = datetime(2026, 1, 2, 15, 13, 30, tzinfo=UTC)


@pytest.fixture
def strategy():
    return c.T300_READ_ESPHOME_REFERENCE


@pytest.fixture
async def diagnostics(hass, calendar_entry):
    entry, calls, _, clock, mode = calendar_entry
    registry = er.async_get(hass)
    ids = []
    assert calls == STARTUP
    calls.clear()
    for key in KEYS:
        entity_id = registry.async_get_entity_id(
            "sensor", c.DOMAIN, f"{entry.unique_id}_{key}"
        )
        assert entity_id
        item = registry.async_get(entity_id)
        assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert item.entity_category == "diagnostic"
        assert hass.states.get(entity_id) is None
        registry.async_update_entity(entity_id, disabled_by=None)
        ids.append(entity_id)

    await hass.async_block_till_done()
    assert not calls
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.unit.reference_read_only
    assert not entry.runtime_data.control_capabilities
    assert calls == STARTUP
    calls.clear()
    for entity_id in ids:
        state = hass.states.get(entity_id)
        assert state.state in ("unknown", "unavailable")
        assert not state.attributes.get("checked_at_utc")
    return entry, calls, clock, mode, ids


async def _check(hass, entry):
    return await hass.services.async_call(
        c.DOMAIN,
        "read_t300_clock",
        {"config_entry_id": entry.entry_id},
        blocking=True,
        return_response=True,
    )


def _assert_observation(hass, ids, local, minutes, status, checked):
    observed, difference = (hass.states.get(entity_id) for entity_id in ids)
    assert observed.state == local
    assert float(difference.state) == minutes
    assert difference.attributes["unit_of_measurement"] == "min"
    for state in (observed, difference):
        assert state.attributes["assumed_timezone"] == "Europe/Berlin"
        assert state.attributes["last_check_status"] == status
        stamp = datetime.fromisoformat(state.attributes["checked_at_utc"])
        assert stamp.utcoffset() == timedelta(0)
        assert stamp == checked


async def test_manual_observations_are_signed_and_do_not_join_polling(
    hass, diagnostics, monkeypatch
):
    entry, calls, clock, _, ids = diagnostics
    runtime = entry.runtime_data
    for index, (minute, delta, status) in enumerate(
        [(10, -3, "device_behind"), (14, 0, "same_minute"), (17, 2, "device_ahead")]
    ):
        checked = CHECKED + timedelta(minutes=index)
        monkeypatch.setattr(t300, "_utcnow", lambda at=checked: at)
        clock[1] = minute
        poll = dict(runtime.last_poll)
        result = await _check(hass, entry)
        assert result["software"] == "0038"
        assert result["device_minus_ha_minutes"] == delta
        assert result["display_comparison"]["status"] == status
        assert calls == [SNAPSHOT]
        assert runtime.last_poll == poll
        local = f"2026-01-02T16:{minute:02}"
        _assert_observation(hass, ids, local, delta, status, checked)
        calls.clear()
        await runtime.async_refresh()
        assert calls == list(REFERENCE_RANGES)
        _assert_observation(hass, ids, local, delta, status, checked)
        calls.clear()


@pytest.mark.parametrize(
    ("reason", "status"),
    [
        ("invalid_clock_weekday", "invalid_clock_weekday"),
        ("clock_read_failed", "read_failed"),
    ],
)
async def test_failed_followup_preserves_both_values_and_success_time(
    hass, diagnostics, monkeypatch, reason, status
):
    entry, calls, clock, mode, ids = diagnostics
    clock[1] = 10
    await _check(hass, entry)
    _assert_observation(hass, ids, "2026-01-02T16:10", -3, "device_behind", CHECKED)
    monkeypatch.setattr(t300, "_utcnow", lambda: CHECKED + timedelta(minutes=5))
    clock[1] = 18
    if reason == "invalid_clock_weekday":
        clock[2] = 4
    else:
        mode[0] = "clock_timeout"
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, entry)
    assert error.value.translation_key == "t300_" + reason
    await hass.async_block_till_done()
    assert calls == [SNAPSHOT, SNAPSHOT]
    _assert_observation(hass, ids, "2026-01-02T16:10", -3, status, CHECKED)


async def test_valid_tank_minute_during_repeated_ha_hour_cannot_replace_comparison(
    hass, diagnostics, monkeypatch
):
    entry, calls, clock, _, ids = diagnostics
    await _check(hass, entry)
    repeated = datetime(2026, 10, 25, 1, 30, 30, tzinfo=UTC)
    monkeypatch.setattr(t300, "_utcnow", lambda: repeated)
    clock[:] = [3, 30, 7, 25, 10, 26, 1]
    result = await _check(hass, entry)
    assert result["device_minus_ha_minutes"] is None
    assert calls == [SNAPSHOT, SNAPSHOT]
    _assert_observation(
        hass, ids, "2026-01-02T16:13", 0, "ambiguous_host_minute", CHECKED
    )
