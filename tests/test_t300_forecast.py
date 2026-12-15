"""Synthetic T300 heating tails and a real HA entity on a simulated unit."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.t300_entities import T300HeatingEnd
from custom_components.proxon_hesp.t300_forecast import HeatingForecast
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests import test_t300_reference_setup

reference_state = test_t300_reference_setup.reference_state

ZERO = datetime(2026, 12, 1, 23, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
NORMAL = {
    "software": "0038",
    "operation_enabled": True,
    "compressor_relay": True,
    "heat_rod_relay": False,
    "boost_configured": False,
    "defrost_relay": False,
    "target_temperature": 50.0,
}


def sample(remaining, pace=50.0):
    """Lower probe reaches 50°C at R2 off, middle reaches it earlier."""
    return dict(
        NORMAL,
        tank_bottom=50 - remaining / pace,
        tank_middle=50.45 - remaining / pace,
    )


def warm(model, start=ZERO, pace=50.0, count=61):
    return [model.observe(start + k * MIN, sample(60 - k, pace)) for k in range(count)]


def test_timestamp_uses_lower_probe_and_does_not_count_down_from_the_middle():
    model = HeatingForecast()
    result = warm(model)
    assert all(v is None for v in result[:22])
    assert result[22] == result[30] == result[45] == ZERO + 60 * MIN
    assert sample(15)["tank_middle"] > 50
    assert result[45].tzinfo == UTC
    assert result[-1] is None
    assert model.rates == []
    assert (
        model.observe(ZERO + 61 * MIN, dict(sample(0), compressor_relay=False)) is None
    )
    assert model.rates == [51.14]
    assert (
        model.observe(ZERO + 62 * MIN, dict(sample(0), compressor_relay=False)) is None
    )
    assert len(model.rates) == 1


def test_two_minute_confirmation_restarts_after_a_one_poll_reversal():
    model = HeatingForecast()
    assert warm(model, count=31)[-1]
    dip = sample(29)
    dip["tank_bottom"] -= 0.3
    assert model.observe(ZERO + 31 * MIN, dip) is None
    assert model.observe(ZERO + 32 * MIN, sample(28)) is None
    assert model.observe(ZERO + 33 * MIN, sample(27)) is None
    assert model.observe(ZERO + 34 * MIN, sample(26)) == ZERO + 60 * MIN


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("software", "0039"),
        ("operation_enabled", False),
        ("compressor_relay", 1),
        ("heat_rod_relay", True),
        ("boost_configured", True),
        ("defrost_relay", True),
        ("defrost_relay", 0),
        ("tank_bottom", float("nan")),
        ("tank_middle", float("inf")),
        ("tank_bottom", "49.5"),
        ("tank_middle", 30.0),
        ("target_temperature", 49.0),
        ("target_temperature", 55.0),
    ]
    + [(k, None) for k in sample(0)],
)
def test_invalid_or_changed_regime_withdraws_and_resets(key, value):
    model = HeatingForecast()
    assert warm(model, count=31)[-1]
    assert model.observe(ZERO + 31 * MIN, {**sample(29), key: value}) is None
    assert model.observe(ZERO + 32 * MIN, sample(28)) is None
    assert model.rates == []


@pytest.mark.parametrize("seconds", [-1, 0, 90, 7200])
def test_time_discontinuity_never_teaches_a_shutdown(seconds):
    model = HeatingForecast()
    warm(model)
    model.observe(
        ZERO + 60 * MIN + timedelta(seconds=seconds),
        dict(sample(0), compressor_relay=False),
    )
    assert model.rates == []


def test_plateau_early_stop_and_long_horizon_are_not_forecasts():
    model = HeatingForecast()
    flat = dict(NORMAL, tank_bottom=49.7, tank_middle=49.7)
    for k in range(60):
        assert model.observe(ZERO + k * MIN, flat) is None
    model.observe(ZERO + 60 * MIN, dict(flat, compressor_relay=False))
    assert not model.rates
    for k in range(61):
        assert model.observe(ZERO + (61 + k) * MIN, sample(150 - k)) is None
    model.observe(ZERO + 122 * MIN, dict(sample(89), compressor_relay=False))
    assert not model.rates


def test_adapts_to_prior_completed_cycles_only_and_restores_no_live_estimate():
    model = HeatingForecast()
    for i in range(8):
        start = ZERO + 90 * i * MIN
        predictions = warm(model, start, 70, 60)
        if i < 3:
            assert predictions[30] < start + 60 * MIN
        else:
            assert predictions[30] == start + 60 * MIN
        model.observe(start + 60 * MIN, dict(sample(0), compressor_relay=False))
    assert model.rates == [70.0] * 7
    other = HeatingForecast()
    other.restore(model.rates)
    assert other.observe(ZERO, sample(30)) is None
    assert other.rates == model.rates


@pytest.mark.parametrize("bad", [None, "bad", [float("nan")], [True], [91], [45] * 8])
def test_invalid_restored_history_is_ignored(bad):
    model = HeatingForecast()
    model.restore(bad)
    assert model.rates == []


async def install(hass, state):
    entry = state.entry()
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.unique_id}_heating_end_estimate",
        config_entry=entry,
        suggested_object_id="my_tank_eta",
        disabled_by=None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    runtime.update_interval = None
    return entry, runtime, entity.entity_id


def send_tail(runtime, end, length=30):
    for k in range(length + 1):
        instant = end - (length - k) * MIN
        runtime.published_poll = {
            "poll_id": 10 + k,
            "success": True,
            "finished_at_utc": instant.isoformat(),
        }
        with patch("homeassistant.util.dt.utcnow", return_value=instant):
            runtime.async_set_updated_data(sample(60 - k))


async def test_real_sensor_timestamps_expire_without_extra_io(hass, reference_state):
    assert await async_setup_component(hass, "homeassistant", {})
    _, runtime, eid = await install(hass, reference_state)
    now = datetime.now(UTC)
    send_tail(runtime, now)
    state = hass.states.get(eid)
    assert state.attributes["device_class"] == "timestamp"
    assert abs(datetime.fromisoformat(state.state) - (now + 30 * MIN)) < 3 * MIN
    assert datetime.fromisoformat(state.attributes["valid_until"]) == now + 1.5 * MIN
    # Another command can notify listeners. It must not refresh old samples.
    runtime.async_update_listeners()
    assert (
        hass.states.get(eid).attributes["valid_until"]
        == state.attributes["valid_until"]
    )
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": eid}, blocking=True
    )
    assert hass.states.get(eid).state == state.state
    async_fire_time_changed(hass, now + 2 * MIN)
    await hass.async_block_till_done()
    assert hass.states.is_state(eid, "unavailable")
    assert "valid_until" not in hass.states.get(eid).attributes
    assert runtime.unit.calls == [(4, 81, 1), *REFERENCE_RANGES]


@pytest.mark.parametrize("mode", ["reconcile", "failure", "stop"])
async def test_cache_invalidation_and_recovery(hass, reference_state, mode):
    _, runtime, eid = await install(hass, reference_state)
    send_tail(runtime, datetime.now(UTC))
    assert hass.states.get(eid).state not in ("unknown", "unavailable")
    if mode == "reconcile":
        runtime._invalidate_setting("target_temperature")
        assert hass.states.is_state(eid, "unavailable")
        runtime._stale_setting = None
        runtime.async_update_listeners()
        assert hass.states.is_state(eid, "unavailable")
    elif mode == "failure":
        runtime.async_set_update_error(UpdateFailed("simulated outage"))
        assert hass.states.is_state(eid, "unavailable")
    else:
        reference_state.words[4, 24] = 0
    await runtime.async_refresh()
    assert hass.states.is_state(eid, "unknown")
    assert "valid_until" not in hass.states.get(eid).attributes
    assert runtime.unit.calls == [(4, 81, 1), *REFERENCE_RANGES, *REFERENCE_RANGES]


async def test_poll_time_cannot_advance_before_the_cache_is_published(
    hass, reference_state
):
    _, runtime, eid = await install(hass, reference_state)
    send_tail(runtime, datetime.now(UTC) - timedelta(seconds=30))
    deadline = hass.states.get(eid).attributes["valid_until"]
    previous = runtime.published_poll
    reference_state.words[4, 24] = 0

    async def during_flush():
        assert runtime.last_poll is not previous
        assert runtime.published_poll is previous
        runtime.async_update_listeners()
        assert hass.states.get(eid).attributes["valid_until"] == deadline

    with patch.object(runtime.acquisition, "flush", side_effect=during_flush) as flush:
        await runtime.async_refresh()
        flush.assert_awaited_once()
    assert runtime.published_poll is runtime.last_poll
    assert hass.states.is_state(eid, "unknown")


async def test_restart_only_restores_rates_on_same_endpoint(hass, reference_state):
    entry, runtime, eid = await install(hass, reference_state)
    unit = T300HeatingEnd(entry)
    warm(unit._model)
    unit._model.observe(ZERO + 61 * MIN, dict(sample(0), compressor_relay=False))
    stored = unit.extra_restore_state_data
    assert stored.as_dict()["rates"]
    assert entry.data["host"] not in str(stored.as_dict())
    for change in ({}, {"host": "other.test"}, {"port": 1234}, {"unit_id": 21}):
        other = SimpleNamespace(
            entry_id=entry.entry_id,
            data={**entry.data, **change},
            unique_id=entry.unique_id,
            title=entry.title,
            runtime_data=runtime,
        )
        sensor = T300HeatingEnd(other)
        sensor.hass = hass
        sensor.entity_id = eid
        with (
            patch.object(sensor, "async_get_last_extra_data", return_value=stored),
            patch.object(runtime, "async_add_listener"),
        ):
            await sensor.async_added_to_hass()
        assert sensor.native_value is None
        assert sensor._model.rates == ([] if change else unit._model.rates)
        sensor._cancel_expiry()
