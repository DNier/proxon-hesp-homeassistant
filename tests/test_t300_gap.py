"""Synthetic T300 cache receipts and HA registry. No external connection."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.t300_gap import SettingsGap
from custom_components.proxon_hesp.t300_gap_entity import T300SettingsChangedAfterGap
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests import test_t300_reference_setup

reference_state = test_t300_reference_setup.reference_state
BASE = datetime(2026, 12, 1, 23, 0, tzinfo=UTC)
INTERVAL = timedelta(seconds=30)
GAP = timedelta(minutes=5)
DATA = {
    "software": "0038",
    "operation_enabled": True,
    "target_temperature": 49.5,
    "boost_configured": False,
    "heat_rod_target": 43.0,
    "display_standby": 10,
    "legionella_configured": False,
    "pv_priority_configured": False,
}
CHANGED = {
    "operation_enabled": False,
    "target_temperature": 48.0,
    "boost_configured": True,
    "heat_rod_target": 43.1,
    "display_standby": 11,
    "legionella_configured": True,
    "pv_priority_configured": True,
}


def test_only_seven_complete_settings_and_no_live_edits_or_relays():
    model = SettingsGap()
    assert model.observe(BASE, DATA, INTERVAL) is False
    later = BASE + GAP
    edits = dict(DATA, **CHANGED)
    assert model.observe(later - timedelta(microseconds=1), edits, INTERVAL) is False
    other = dict(edits, compressor_relay=False, fan_percent=5, tank_bottom=38)
    assert model.observe(later + GAP, other, INTERVAL) is False
    end = later + GAP * 2
    assert model.observe(end, DATA, INTERVAL)
    assert model.attributes == {
        "changed_count": 7,
        "changes": {
            k: {
                "before": v,
                "after": DATA[k],
                "last_before": (later + GAP).isoformat(),
                "first_after": end.isoformat(),
            }
            for k, v in CHANGED.items()
        },
    }
    assert model.observe(end + INTERVAL, dict(DATA, display_standby=11), INTERVAL)
    assert model.attributes["changed_count"] == 6
    assert model.observe(end + 2 * INTERVAL, edits, INTERVAL) is False


def test_three_intervals_and_unresolved_settings_across_multiple_gaps():
    model = SettingsGap()
    slow = timedelta(minutes=2)
    assert not model.observe(BASE, DATA, slow)
    extra = dict(DATA, display_standby=20)
    assert not model.observe(BASE + GAP, extra, slow)
    assert model.observe(BASE + GAP + slow * 3, DATA, slow)
    original = model.attributes
    next_gap = BASE + GAP + slow * 6
    assert model.observe(next_gap, dict(DATA, boost_configured=True), slow)
    assert model.attributes["changed_count"] == 2
    assert model.observe(next_gap + slow, DATA, slow)
    assert model.attributes == original


@pytest.mark.parametrize(
    ("key", "invalid"),
    [
        ("operation_enabled", None),
        ("legionella_configured", 0),
        ("pv_priority_configured", "0"),
        ("display_standby", True),
        ("display_standby", 301),
        ("heat_rod_target", float("nan")),
        ("target_temperature", 45.01),
        ("target_temperature", 1),
    ],
)
def test_incomplete_settings_are_not_off_and_never_partially_compared(key, invalid):
    model = SettingsGap()
    model.observe(BASE, DATA, INTERVAL)
    before = model.dump()
    bad = {**DATA, **CHANGED, key: invalid}
    assert model.observe(BASE + GAP, bad, INTERVAL) is None
    assert model.dump() == before
    assert model.observe(BASE + GAP + INTERVAL, {**DATA, **CHANGED}, INTERVAL)
    assert model.attributes["changed_count"] == 7


def test_restart_tampering_firmware_and_time_reversal():
    model = SettingsGap()
    model.observe(BASE, DATA, INTERVAL)
    changed = dict(DATA, target_temperature=65)
    assert model.observe(BASE + GAP, changed, INTERVAL)  # read-only range
    saved = model.dump()
    restored = SettingsGap()
    restored.restore(saved)
    assert restored.observe(BASE + 2 * GAP, changed, INTERVAL)
    assert restored.attributes == model.attributes
    assert not restored.observe(BASE, DATA, INTERVAL)
    assert restored.observe(BASE + GAP, dict(DATA, software="0040"), INTERVAL) is None
    assert not restored.observe(BASE + 2 * GAP, changed, INTERVAL)
    pair = saved["changes"]["target_temperature"]
    for bad in (
        {},
        dict(saved, time="bad"),
        dict(saved, settings={**DATA, "software": "0040"}),
        dict(saved, settings={**DATA, "operation_enabled": None}),
        dict(saved, changes={"unknown": pair}),
        dict(saved, changes={"target_temperature": dict(pair, before="49.5")}),
        dict(saved, changes={"target_temperature": dict(pair, first_after="bad")}),
    ):
        cold = SettingsGap()
        cold.restore(bad)
        assert not cold.dump()


async def _install(hass, reference_state):
    entry = reference_state.entry()
    item = er.async_get(hass).async_get_or_create(
        "binary_sensor",
        DOMAIN,
        f"{entry.unique_id}_settings_changed_after_gap",
        suggested_object_id="t300_differences",
        config_entry=entry,
        disabled_by=None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    runtime.update_interval = None
    return entry, runtime, item.entity_id


def _publish(runtime, when, **changes):
    runtime.published_poll = {
        "poll_id": runtime.published_poll["poll_id"] + 1,
        "success": True,
        "finished_at_utc": when.isoformat(),
    }
    with patch("homeassistant.util.dt.utcnow", return_value=when):
        runtime.async_set_updated_data({**DATA, **changes})


async def test_real_sensor_stays_passive_on_success_failure_and_refresh(
    hass, reference_state
):
    assert await async_setup_component(hass, "homeassistant", {})
    _, owner, eid = await _install(hass, reference_state)
    now = datetime.fromisoformat(owner.published_poll["finished_at_utc"])
    assert hass.states.is_state(eid, "off")
    assert hass.states.get(eid).attributes["device_class"] == "problem"
    owner.async_set_update_error(UpdateFailed("simulated outage"))
    assert hass.states.is_state(eid, "unavailable")
    _publish(owner, now + GAP, display_standby=12)
    assert hass.states.is_state(eid, "on")
    expected = {
        "display_standby": {
            "before": 10,
            "after": 12,
            "last_before": now.isoformat(),
            "first_after": (now + GAP).isoformat(),
        }
    }
    assert hass.states.get(eid).attributes["changes"] == expected
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": eid}, blocking=True
    )
    owner.async_update_listeners()
    assert hass.states.get(eid).attributes["changes"] == expected
    async_fire_time_changed(hass, now + GAP + 4 * INTERVAL)
    await hass.async_block_till_done()
    assert hass.states.is_state(eid, "unavailable")
    _publish(owner, now + GAP + 5 * INTERVAL, display_standby=12)
    assert hass.states.is_state(eid, "on")
    _publish(owner, now + GAP + 6 * INTERVAL)
    assert hass.states.is_state(eid, "off")
    assert hass.states.get(eid).attributes["changes"] == {}
    assert owner.unit.calls == [(4, 81, 1), *REFERENCE_RANGES]


async def test_same_poll_readback_is_not_evidence(hass, reference_state):
    _, owner, eid = await _install(hass, reference_state)
    now = datetime.fromisoformat(owner.published_poll["finished_at_utc"])
    owner._invalidate_setting("target_temperature")
    assert hass.states.is_state(eid, "unavailable")
    owner._stale_setting = None
    owner.data = {**owner.data, "target_temperature": 48.0}
    owner.async_update_listeners()
    assert hass.states.is_state(eid, "unavailable")
    _publish(owner, now + GAP, target_temperature=48.0)
    assert hass.states.is_state(eid, "off")
    _publish(owner, now + 2 * GAP, display_standby=None)
    owner.async_update_listeners()
    assert hass.states.is_state(eid, "unavailable")
    _publish(
        owner, now + 2 * GAP + INTERVAL, target_temperature=48.0, display_standby=12
    )
    assert hass.states.is_state(eid, "on")
    assert set(hass.states.get(eid).attributes["changes"]) == {"display_standby"}
    assert owner.unit.calls == [(4, 81, 1), *REFERENCE_RANGES]


async def test_restored_entity_compares_only_same_endpoint(hass, reference_state):
    entry, runtime, eid = await _install(hass, reference_state)
    when = datetime.fromisoformat(runtime.published_poll["finished_at_utc"])
    old = T300SettingsChangedAfterGap(entry)
    old._model.observe(when - GAP, dict(DATA, display_standby=15), INTERVAL)
    history = old.extra_restore_state_data
    assert entry.data["host"] not in str(history.as_dict())
    for delta in ({}, {"host": "other.test"}, {"port": 1234}, {"unit_id": 21}):
        other = SimpleNamespace(
            entry_id=entry.entry_id,
            data={**entry.data, **delta},
            unique_id=entry.unique_id,
            title=entry.title,
            runtime_data=runtime,
        )
        sensor = T300SettingsChangedAfterGap(other)
        sensor.hass = hass
        sensor.entity_id = eid
        with (
            patch.object(sensor, "async_get_last_extra_data", return_value=history),
            patch.object(runtime, "async_add_listener"),
        ):
            await sensor.async_added_to_hass()
        assert sensor.available
        assert sensor.is_on is (not delta)
        sensor._cancel_expiry()
