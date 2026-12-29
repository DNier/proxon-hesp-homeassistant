"""Use HA's real number service, unit system and per-entity unit selection."""

from unittest.mock import ANY

import pytest
from homeassistant.const import CONF_UNIT_OF_MEASUREMENT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.proxon_hesp.t300_settings import SETTINGS
from tests.test_bde_control_entities import GRANTS, REF, ids, panel_state, setup_panel
from tests.test_t300_individual_setup import _controls
from tests.test_t300_individual_setup import entry as entry
from tests.test_t300_individual_setup import grants as grants
from tests.test_t300_individual_setup import peer as peer


@pytest.fixture(
    autouse=True,
    params=[(False, None), (True, None), (False, "°F"), (True, "°C"), (False, "K")],
    ids=["metric", "us", "registry-f", "registry-c", "registry-k"],
)
def display(hass, request):
    us, override = request.param
    if us:
        hass.config.units = US_CUSTOMARY_SYSTEM
    return override or hass.config.units.temperature_unit, override


async def configure_unit(hass, entity, display):
    unit, override = display
    if override is not None:
        er.async_get(hass).async_update_entity_options(
            entity, "number", {CONF_UNIT_OF_MEASUREMENT: override}
        )
        await hass.async_block_till_done()
    assert hass.states.get(entity).attributes["unit_of_measurement"] == unit
    return unit


def grid(hass, entity):
    attrs = hass.states.get(entity).attributes
    assert attrs["mode"] == "box"
    return attrs["min"], attrs["max"], attrs["step"]


async def set_value(hass, entity, value):
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity, "value": value}, blocking=True
    )


async def test_p2_only_exact_displayed_targets_reach_the_session(hass, frames, display):
    options = {REF: True, GRANTS["target"]: True}
    async with setup_panel(hass, frames, options) as (config, command):
        panel_state(config.runtime_data)
        entity = ids(hass)["target"]
        unit = await configure_unit(hass, entity, display)
        low, high, step, initial, invalid = {
            "°C": (18.0, 30.0, 0.5, 21.0, [17.99, 20.75, 30.01]),
            "°F": (64.4, 86.0, 0.9, 69.8, [64.39, 69.4, 69.81, 86.01]),
            "K": (291.15, 303.15, 0.5, 294.15, [291.14, 294.0, 303.16]),
        }[unit]
        assert grid(hass, entity) == (low, high, step)
        assert float(hass.states.get(entity).state) == initial
        # HA clamps to native limits after conversion. No rounded display
        # endpoint may turn an invalid request into an actual command.
        for value in invalid:
            with pytest.raises(HomeAssistantError):
                await set_value(hass, entity, value)
        command.assert_not_awaited()
        for shown, celsius in ((low, 18.0), (initial, 21.0), (high, 30.0)):
            await set_value(hass, entity, shown)
            command.assert_awaited_once_with("target", celsius, context=ANY)
            assert type(command.await_args.args[1]) is float
            command.reset_mock()
            panel_state(config.runtime_data, target=celsius)
            assert float(hass.states.get(entity).state) == shown


@pytest.mark.parametrize(
    ("key", "address", "word", "cases"),
    [
        (
            "target_temperature",
            0,
            502,
            {
                "°C": (20, 55, 0.1, 50.2, 50.21),
                "°F": (68, 131, 0.18, 122.36, 122.2),
                "K": (293.15, 328.15, 0.1, 323.35, 323.3),
            },
        ),
        (
            "heat_rod_target",
            3,
            437,
            {
                "°C": (20, 70, 0.1, 43.7, 43.71),
                "°F": (68, 158, 0.18, 110.66, 109.6),
                "K": (293.15, 343.15, 0.1, 316.85, 316.3),
            },
        ),
    ],
    ids=["tank", "heat-rod"],
)
async def test_t300_exact_display_and_single_register(
    hass, display, entry, peer, key, address, word, cases
):
    entity = _controls(hass, entry)[key]
    unit = await configure_unit(hass, entity, display)
    low, high, step, shown, off_grid = cases[unit]
    assert grid(hass, entity) == (low, high, step)
    for invalid in (low - 0.01, off_grid, high + 0.01):
        with pytest.raises(HomeAssistantError):
            await set_value(hass, entity, invalid)
    assert not peer.calls
    await set_value(hass, entity, shown)
    block = (3, *SETTINGS[key].block)
    assert peer.calls == [(4, 81, 1), (3, 39, 1), block, (6, address, word), block]
    assert entry.runtime_data.data[SETTINGS[key].data_key] == word / 10
    assert float(hass.states.get(entity).state) == shown


async def test_t300_display_standby_still_uses_whole_minutes(
    hass, display, entry, peer
):
    entities = _controls(hass, entry)
    await configure_unit(hass, entities["target_temperature"], display)
    entity = entities["display_standby"]
    assert hass.states.get(entity).attributes["unit_of_measurement"] == "min"
    assert grid(hass, entity) == (1, 300, 1)
    with pytest.raises(HomeAssistantError):
        await set_value(hass, entity, 12.5)
    assert not peer.calls
    await set_value(hass, entity, 12)
    assert [call for call in peer.calls if call[0] == 6] == [(6, 9, 12)]
    assert float(hass.states.get(entity).state) == 12


@pytest.mark.parametrize("display", [(False, None)], indirect=True)
@pytest.mark.parametrize(
    ("unit", "minute", "half_hour", "five_hours"),
    [
        ("μs", 60_000_000, 1_800_000_000, 18_000_000_000),
        ("ms", 60_000, 1_800_000, 18_000_000),
        ("s", 60, 1800, 18000),
        ("h", 1 / 60, 0.5, 5),
        ("d", 1 / 1440, 1 / 48, 5 / 24),
    ],
)
async def test_display_standby_unit_override(
    hass, entry, peer, display, unit, minute, half_hour, five_hours
):
    entity = _controls(hass, entry)["display_standby"]
    await configure_unit(hass, entity, (unit, unit))
    assert grid(hass, entity) == pytest.approx((minute, five_hours, minute), rel=1e-14)
    for invalid in (0, half_hour / 4, five_hours + minute):
        with pytest.raises(HomeAssistantError):
            await set_value(hass, entity, invalid)
    assert not peer.calls
    await set_value(hass, entity, half_hour)
    assert [call for call in peer.calls if call[0] == 6] == [(6, 9, 30)]
    assert float(hass.states.get(entity).state) == pytest.approx(half_hour, rel=1e-14)
    # HA stores 30 minutes as a shorter decimal when displaying days.
    for value, word in ((half_hour, 30), (minute, 1), (five_hours, 300)):
        if word != 30:
            await set_value(hass, entity, value)
        assert entry.runtime_data.data[SETTINGS["display_standby"].data_key] == word
        peer.calls.clear()
        await set_value(hass, entity, hass.states.get(entity).state)
        assert not any(call[0] == 6 for call in peer.calls)
