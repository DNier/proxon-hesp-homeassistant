"""Independent Eco choice, requested level and regulator level in real HA states."""

from dataclasses import replace

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import REF, create_entry
from tests.test_bde_transaction import BOOST, COMFORT, ECO2, ECO3, frame, reply


def regular(state):
    return b"".join(replay.cycle(state))


def demand(level):
    return frame("118000", 0xE1, level.to_bytes(2, "little"))


def report(word):
    return frame("224000", 0x208, bytes.fromhex(word))


@pytest.fixture
async def monitor(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True})
    registry = er.async_get(hass)
    keys = ("bde_eco_selection", "fan_level_comparison", "controller_fan_level")
    for key in keys:
        registry.async_get_or_create(
            "sensor", DOMAIN, f"panel_{key}", config_entry=entry, disabled_by=None
        )
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, ECO3, timers=True) as (
        session,
        writer,
        receive,
    ):

        def sensor(key):
            return hass.states.get(
                registry.async_get_entity_id("sensor", DOMAIN, f"panel_{key}")
            )

        def check(selection, requested=None, controller=None):
            assert sensor(keys[0]).state == selection
            result = sensor(keys[1])
            if selection in ("unknown", "unavailable") or None in (
                requested,
                controller,
            ):
                assert "stored_level" not in result.attributes
                assert "selection_match" not in result.attributes
            else:
                assert result.attributes["stored_level"] == int(selection)
                assert result.attributes["selection_match"] in {
                    "both",
                    "request_only",
                    "controller_only",
                    "neither",
                }
            if requested is None or controller is None:
                assert result.state == "unavailable"
                assert (
                    not {"requested_level", "controller_level"}
                    & result.attributes.keys()
                )
                return
            assert result.state == (
                "matching" if requested == controller else "different"
            )
            assert result.attributes["requested_level"] == requested
            assert result.attributes["controller_level"] == controller
            assert sensor("fan_level").state == str(requested)
            assert sensor(keys[2]).state == str(controller)

        assert not session.permissions
        assert (
            registry.async_get_entity_id(
                "select", DOMAIN, "panel_bde_control_eco_level"
            )
            is None
        )
        check("unknown", 3, 3)
        yield session.runtime, receive, check, sensor
        assert session.runtime.application_bytes_sent == 0
        writer.write.assert_not_called()


async def test_heating_fixed_three_one_three_never_guesses_the_saved_choice(monitor):
    rt, receive, check, _ = monitor
    # Public status words from the heating comparison, without a direct 0196.
    for index, (level, word) in enumerate(
        ((3, "1a130080"), (1, "1a130082"), (3, "1a130080"))
    ):
        frames = replay.cycle(replace(ECO3, rpm=3500.0))
        frames[31] = frame("224000", 0x6C, bytes.fromhex("27000000"))
        frames[66], frames[69] = report(word), demand(level)
        await receive(101 + 4.9 * index, b"".join(frames))
        check("unknown", level, 3)
    assert rt.decoder.stats.bde_fan_replies == 0


async def test_boost_edges_and_fixed_summer_four_stay_independent(monitor):
    rt, receive, check, sensor = monitor
    for at, state, wanted, actual in (
        (101, COMFORT, 3, 3),
        (105, replace(BOOST, controller=3), 4, 3),
        (110, BOOST, 4, 4),
        (115, replace(COMFORT, controller=4), 3, 4),
        (120, COMFORT, 3, 3),
    ):
        await receive(at, regular(state) + reply(0x196, 3))
        check("unavailable", wanted, actual)
        assert sensor("bde_boost_timer").state == (
            "active_unknown" if state.boost else "off"
        )
    await receive(125, regular(replace(ECO3, mode=1, level=4)) + reply(0x196, 4))
    check("unknown", 4, 4)
    assert rt.get("intensive_ventilation").value is False
    assert sensor("bde_boost_timer").state == "off"
    assert sensor("bde_boost_remaining").state == "0"


@pytest.mark.parametrize("mode", [1, 2])
async def test_schedule_and_fixed_with_identical_request_are_indistinguishable(
    monitor, mode
):
    _, receive, check, _ = monitor
    for at, level, word in (
        (101, 1, "0a100080"),
        (106, 1, "0a100080"),
        (111, 3, "1a100080"),
    ):
        frames = replay.cycle(replace(ECO3, mode=mode))
        frames[66], frames[69] = report(word), demand(level)
        await receive(at, b"".join(frames))
        check("unknown", level, level)


async def test_solicited_reply_changes_selection_without_refreshing_telemetry(monitor):
    rt, receive, check, sensor = monitor
    last = rt.last_valid_received
    await receive(101, reply(0x196, 2))
    check("2", 3, 3)
    comparison = "fan_level_comparison"
    assert sensor(comparison).attributes["selection_match"] == "neither"
    assert rt.last_valid_received == last
    await receive(102, report("12100080"))
    check("2", 3, 2)
    assert sensor(comparison).attributes["selection_match"] == "controller_only"
    await receive(103, demand(2))
    check("2", 2, 2)
    assert sensor(comparison).attributes["selection_match"] == "both"
    await receive(104, demand(3))
    check("unknown", 3, 2)
    await receive(105, reply(0x196, 3) + reply(0x196, 4))
    check("unknown", 3, 2)


@pytest.mark.parametrize("before,after", [(3, 2), (2, 3)])
async def test_confirmed_eco_choice_and_demand_can_lead_the_controller(
    monitor, before, after
):
    _, receive, check, sensor = monitor
    states = {2: ECO2, 3: ECO3}
    await receive(101, regular(states[before]) + reply(0x196, before))
    check(str(before), before, before)
    await receive(102, reply(0x196, after) + demand(after))
    check(str(after), after, before)
    state = sensor("fan_level_comparison")
    assert state.state == "different"
    assert state.attributes["selection_match"] == "request_only"
    await receive(103, regular(states[after]))
    check(str(after), after, after)
    assert sensor("fan_level_comparison").attributes["selection_match"] == "both"


@pytest.mark.parametrize("unknown", [0, 1, 4, 255, 65535])
async def test_unqualified_eco_word_does_not_identify_a_schedule(monitor, unknown):
    _, receive, check, _ = monitor
    await receive(101, reply(0x196, 2))
    check("2", 3, 3)
    await receive(102, frame("124000", 0x196, unknown.to_bytes(2, "little")))
    check("unknown", 3, 3)
    await receive(103, regular(ECO3))
    check("unknown", 3, 3)


async def test_missing_controller_keeps_choice_but_removes_comparison(monitor):
    _, receive, check, _ = monitor
    await receive(101, reply(0x196, 2))
    check("2", 3, 3)
    await receive(102, report("ffffffff"))
    check("2")
    await receive(103, report("12100080"))
    check("2", 3, 2)


@pytest.mark.parametrize(
    "breakpoint",
    [
        "comfort",
        "stove",
        "summer",
        "mode-reply",
        "invalid-mode",
        "profile",
        "disconnect",
        "gap",
        "deadline",
    ],
)
async def test_no_old_selection_after_loss_of_context(monitor, breakpoint):
    rt, receive, check, _ = monitor
    await receive(101, reply(0x196, 3))
    check("3", 3, 3)
    if breakpoint == "disconnect":
        await receive(102, None)
        check("unavailable")
        return
    if breakpoint == "profile":
        rt.configure_p2_reference_display(False)
        check("unavailable")
        rt.configure_p2_reference_display(True)
    elif breakpoint == "gap":
        await receive(108, demand(3))
        check("unavailable")
    elif breakpoint == "deadline":
        for at in (105, 110, 115, 120, 125, 130):
            await receive(at, regular(ECO3))
            check("3", 3, 3)
        # Advance only the test clock, then run HA's scheduled callback.
        await receive(131.01, b"\xff")
        rt.timer.cancel()
        rt._expire()
        check("unknown", 3, 3)
        return
    elif breakpoint in ("mode-reply", "invalid-mode"):
        await receive(
            102,
            reply(0x191, 3)
            if breakpoint == "mode-reply"
            else frame("118000", 0x20A, b"\xff\0"),
        )
        check("unavailable")
    else:
        mode = {"comfort": 3, "stove": 4, "summer": 1}[breakpoint]
        await receive(102, regular(replace(COMFORT, mode=mode)) + reply(0x196, 3))
        check("unknown" if mode == 1 else "unavailable", 3, 3)
    # Keep demand identical and return well inside the reply's lifetime.
    await receive(109 if breakpoint == "gap" else 103, regular(ECO3))
    check("unknown", 3, 3)


async def test_return_from_comfort_requires_new_reply_even_for_same_level(monitor):
    _, receive, check, _ = monitor
    await receive(101, regular(ECO2) + reply(0x196, 2))
    check("2", 2, 2)
    await receive(102, regular(COMFORT))
    check("unavailable", 3, 3)
    # The answer precedes the mode change in the very same receive.
    await receive(103, reply(0x196, 2) + regular(ECO2))
    check("unknown", 2, 2)
    await receive(104, reply(0x196, 2))
    check("2", 2, 2)


async def test_no_late_reply_can_extend_the_mode_or_comparison(monitor):
    rt, receive, check, _ = monitor
    await receive(105.99, reply(0x196, 3))
    check("3", 3, 3)
    await receive(106, reply(0x196, 3))
    check("unavailable")
    assert rt.fan_observation.expires_at is None
    await receive(106.1, regular(ECO3))
    check("unknown", 3, 3)


async def test_no_stale_comparison_on_rejected_input_or_unknown_word(monitor):
    _, receive, check, _ = monitor
    await receive(101, reply(0x196, 3) + report("ffffffff"))
    check("3")
    await receive(102, report("1a100080") + demand(99))
    check("unknown")
    await receive(103, regular(ECO3) + report("1a930090"))
    check("unknown")
    await receive(104, regular(ECO3))
    check("unknown", 3, 3)
