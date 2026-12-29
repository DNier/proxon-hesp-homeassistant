"""Optional HA clock diagnostics on the synthetic read-only 0038 peer."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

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
    for key in (*KEYS, "clock_check_status"):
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
    status_id = ids.pop()
    assert hass.states.is_state(status_id, "not_checked")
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


def _assert_status(hass, entry, status, attempted, compared):
    status_id = er.async_get(hass).async_get_entity_id(
        "sensor", c.DOMAIN, f"{entry.unique_id}_clock_check_status"
    )
    state = hass.states.get(status_id)
    assert state.state == status
    assert state.attributes["last_attempt_utc"] == (attempted and attempted.isoformat())
    assert state.attributes["last_comparison_utc"] == (
        compared and compared.isoformat()
    )
    if compared is None:
        assert state.attributes["last_device_local"] is None
        assert state.attributes["last_device_minus_ha_minutes"] is None
        assert state.attributes["assumed_timezone"] is None
    return status_id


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


@pytest.mark.parametrize(
    "strategy", [c.T300_READ_ESPHOME_REFERENCE, c.T300_READ_ESPHOME_CLOCK]
)
@pytest.mark.parametrize(
    ("readings", "status"),
    [
        ([(0, 14), (20, 14), (60, 14)], "stalled_calendar"),
        (
            [(0, 12), (6, 12), (12, 13), (37, 13), (58, 13), (66, 14)],
            "inconsistent_samples",
        ),
    ],
)
async def test_impossible_progress_cannot_look_like_a_successful_clock_match(
    hass, diagnostics, monkeypatch, readings, status
):
    entry, calls, clock, _, ids = diagnostics
    runtime = entry.runtime_data

    async def observe(stamp, minute):
        monkeypatch.setattr(t300, "_snapshot_time", lambda: stamp)
        monkeypatch.setattr(t300, "_utcnow", lambda: CHECKED + timedelta(seconds=stamp))
        clock[1] = minute
        response = await _check(hass, entry)
        assert calls == [SNAPSHOT]
        calls.clear()
        return response

    for stamp, minute in readings[:-1]:
        await observe(stamp, minute)
    last = dict(runtime.last_clock_comparison)
    previous = datetime.fromisoformat(last["checked_at_utc"])
    assert previous == CHECKED + timedelta(seconds=readings[-2][0])
    assert last["clock_difference_at_check"] != 0

    # The two displays now agree, but this sequence cannot come from a
    # continuously advancing clock. A repeated stale answer must not clear it.
    for stamp in (readings[-1][0], readings[-1][0] + 5):
        result = await observe(stamp, 14)
        assert result["comparison_pair"]["status"] == status
        assert result["display_comparison"]["status"] == "same_minute"
        assert result["device_minus_ha_minutes"] == 0
        assert (
            runtime.read_diagnostics["reference"]["last_manual_clock_reply"]["words"]
            == clock
        )
        _assert_status(
            hass, entry, status, CHECKED + timedelta(seconds=stamp), previous
        )
        _assert_observation(
            hass,
            ids,
            last["clock_observed_local"],
            last["clock_difference_at_check"],
            status,
            previous,
        )
        assert runtime.last_clock_comparison == last

    # A new displayed minute starts a separate comparison. A second fresh
    # observation is still required for direction or confirmation.
    assert (await observe(95, 15))["comparison_pair"]["status"] == "first_observation"
    assert (await observe(101, 15))["comparison_pair"]["status"] == "already_current"
    checked = CHECKED + timedelta(seconds=101)
    _assert_status(hass, entry, "same_minute", checked, checked)
    _assert_observation(hass, ids, "2026-01-02T16:15", 0, "same_minute", checked)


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
        _assert_status(hass, entry, status, checked, checked)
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
    _assert_status(hass, entry, status, CHECKED + timedelta(minutes=5), CHECKED)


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
    _assert_status(hass, entry, "ambiguous_host_minute", repeated, CHECKED)


@pytest.mark.parametrize(
    ("words", "status"),
    [
        ([16, 13, 4, 2, 1, 26, 1], "invalid_clock_weekday"),
        ([16, 13, 5, 31, 2, 26, 1], "invalid_clock_calendar"),
        ([16, 13, 5, 2, 1, 26, 2], "invalid_clock_format"),
        ([4, 13, 5, 2, 1, 26, 0], "ambiguous_12h_clock"),
        ([2, 13, 7, 29, 3, 26, 1], "nonexistent_local_minute"),
        ([2, 13, 7, 25, 10, 26, 1], "ambiguous_local_minute"),
        (None, "read_failed"),
    ],
)
async def test_first_failure_has_a_reason_without_inventing_a_value(
    hass, diagnostics, words, status
):
    entry, calls, clock, mode, ids = diagnostics
    _assert_status(hass, entry, "not_checked", None, None)
    if words is None:
        mode[0] = "clock_timeout"
    else:
        clock[:] = words
    with pytest.raises(HomeAssistantError):
        await _check(hass, entry)
    _assert_status(hass, entry, status, CHECKED, None)
    assert all(hass.states.is_state(eid, "unavailable") for eid in ids)
    assert calls == [SNAPSHOT]


@pytest.mark.parametrize(("minute", "delta"), [(10, -3), (13, 0), (15, 2)])
async def test_last_valid_comparison_remains_visible_after_check_and_poll_failures(
    hass, diagnostics, monkeypatch, minute, delta
):
    entry, calls, clock, mode, ids = diagnostics
    clock[1] = minute
    await _check(hass, entry)
    attempted = CHECKED + timedelta(minutes=5)
    monkeypatch.setattr(t300, "_utcnow", lambda: attempted)
    clock[1:3] = [18, 4]
    with pytest.raises(HomeAssistantError):
        await _check(hass, entry)
    assert calls == [SNAPSHOT, SNAPSHOT]
    calls.clear()
    mode[0] = "partial"
    await entry.runtime_data.async_refresh()
    assert not entry.runtime_data.last_update_success
    assert all(hass.states.is_state(eid, "unavailable") for eid in ids)
    status_id = _assert_status(hass, entry, "invalid_clock_weekday", attempted, CHECKED)
    attrs = hass.states.get(status_id).attributes
    assert attrs["last_device_local"] == f"2026-01-02T16:{minute:02}"
    assert attrs["last_device_minus_ha_minutes"] == delta
    assert attrs["assumed_timezone"] == "Europe/Berlin"
    assert SNAPSHOT not in calls
    mode[0] = None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    _assert_status(hass, entry, "not_checked", None, None)


async def test_local_outcome_survives_poll_failure_and_resets_on_reload(
    hass, diagnostics
):
    entry, calls, clock, mode, ids = diagnostics
    assert await async_setup_component(hass, "homeassistant", {})
    clock[2] = 4
    with pytest.raises(HomeAssistantError):
        await _check(hass, entry)
    status_id = _assert_status(hass, entry, "invalid_clock_weekday", CHECKED, None)
    await hass.services.async_call(
        "homeassistant",
        "update_entity",
        {"entity_id": [status_id, *ids]},
        blocking=True,
    )
    assert calls == [SNAPSHOT]
    mode[0] = "partial"
    await entry.runtime_data.async_refresh()
    assert not entry.runtime_data.last_update_success
    _assert_status(hass, entry, "invalid_clock_weekday", CHECKED, None)
    mode[0] = None
    calls.clear()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    _assert_status(hass, entry, "not_checked", None, None)
    assert calls == STARTUP


@pytest.mark.parametrize(
    ("instant", "device", "delta"),
    [
        (datetime(2026, 3, 29, 0, 59, 12, tzinfo=UTC), [3, 0], 61),
        (datetime(2026, 3, 29, 1, 0, 12, tzinfo=UTC), [1, 59], -61),
    ],
)
async def test_first_check_across_dst_explains_the_display_difference(
    hass, diagnostics, monkeypatch, instant, device, delta
):
    entry, calls, clock, _, ids = diagnostics
    monkeypatch.setattr(t300, "_utcnow", lambda: instant)
    clock[:] = [*device, 7, 29, 3, 26, 1]
    result = await _check(hass, entry)
    assert result["device_minus_ha_minutes"] == delta
    assert float(hass.states.get(ids[1]).state) == delta
    _assert_status(hass, entry, "offset_transition", instant, instant)
    assert calls == [SNAPSHOT]
