"""Verify short-lived readings independently of the tank trend cadence."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from custom_components.proxon_hesp.t300_forecast import HeatingForecast
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests import test_t300_reference_setup
from tests.test_t300_forecast import MIN, ZERO, install, sample, send_tail, warm

reference_state = test_t300_reference_setup.reference_state
SECOND = timedelta(seconds=1)
MID = ZERO + 30 * MIN


@pytest.mark.parametrize("probe", ["tank_bottom", "tank_middle"])
@pytest.mark.parametrize("drop", [0.2, 0.3])
def test_short_peak_counts_towards_five_minute_reversal(probe, drop):
    model = HeatingForecast()
    expected = warm(model, count=31)[-1]
    assert expected
    peak = sample(30)
    peak[probe] += drop
    assert model.observe(MID + 5 * SECOND, peak) == expected
    for offset in (10, 65, 125, 185, 245, 305):
        assert model.observe(MID + offset * SECOND, sample(30)) == (
            expected if drop == 0.2 else None
        )
    # The peak has aged out. After a reversal we need two fresh minutes.
    for offset in (306, 366, 426):
        result = model.observe(MID + offset * SECOND, sample(30))
        assert (result is not None) == (drop == 0.2 or offset == 426)


@pytest.mark.parametrize("probe", ["tank_bottom", "tank_middle"])
def test_jump_relative_to_immediately_previous_poll_discards_the_tail(probe):
    model = HeatingForecast()
    assert warm(model, count=31)[-1]
    peak, dip = sample(30), sample(30)
    peak[probe] += 0.4
    dip[probe] -= 0.2
    assert model.observe(MID + 5 * SECOND, peak)
    assert model.observe(MID + 10 * SECOND, dip) is None
    for minute in range(1, 10):
        assert model.observe(MID + minute * MIN, sample(30 - minute)) is None


@pytest.mark.parametrize(
    ("offset", "keep"), [(10, False), (15, False), (95, True), (105, False)]
)
def test_poll_order_and_expiry_follow_each_full_poll(offset, keep):
    model = HeatingForecast()
    assert warm(model, count=31)[-1]
    assert model.observe(MID + 15 * SECOND, sample(30))
    result = model.observe(MID + offset * SECOND, sample(29))
    assert (result is not None) == keep


@pytest.mark.parametrize(
    ("before", "at_stop", "learn"),
    [(49.7, 50.0, True), (49.6, 50.0, False), (50.3, 49.7, False)],
)
def test_learning_requires_a_valid_last_running_poll(before, at_stop, learn):
    model = HeatingForecast()
    warm(model)
    end = ZERO + 60 * MIN
    model.observe(end + 5 * SECOND, dict(sample(0), tank_bottom=before))
    model.observe(
        end + 10 * SECOND,
        dict(sample(0), tank_bottom=at_stop, compressor_relay=False),
    )
    assert len(model.rates) == int(learn)


def test_manual_refreshes_cannot_displace_the_hour_needed_for_learning():
    model = HeatingForecast()
    for second in range(3601):
        model.observe(ZERO + second * SECOND, sample(60 - second / 60))
    model.observe(ZERO + 3601 * SECOND, dict(sample(0), compressor_relay=False))
    assert len(model.rates) == 1


async def test_cached_sensor_withdraws_time_on_rapid_reversal(hass, reference_state):
    _, runtime, eid = await install(hass, reference_state)
    now = datetime.now(UTC)
    send_tail(runtime, now)
    for poll_id, temperature in ((41, 49.7), (42, 49.4)):
        instant = now + (poll_id - 40) * 5 * SECOND
        runtime.published_poll = {
            "poll_id": poll_id,
            "success": True,
            "finished_at_utc": instant.isoformat(),
        }
        with patch("homeassistant.util.dt.utcnow", return_value=instant):
            runtime.async_set_updated_data(dict(sample(30), tank_bottom=temperature))
        assert ("valid_until" in hass.states.get(eid).attributes) == (poll_id == 41)
    assert hass.states.is_state(eid, "unknown")
    assert runtime.unit.calls == [(4, 81, 1), *REFERENCE_RANGES]
