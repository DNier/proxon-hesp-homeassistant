"""Eco observations at HA delivery boundaries, independent of the requested level."""

from dataclasses import replace

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_eco_action_ha import panel as panel
from tests.test_bde_eco_observation import demand, regular, report
from tests.test_bde_eco_observation import monitor as monitor
from tests.test_bde_receiver_latency import queued
from tests.test_bde_transaction import COMFORT, ECO3, reply


@pytest.mark.parametrize(
    "via", [COMFORT, replace(ECO3, mode=1)], ids=["comfort", "summer"]
)
async def test_delayed_winter_return_cannot_revalidate_identical_demand(
    monitor, monkeypatch, via
):
    _, receive, check, _ = monitor
    await receive(101, reply(0x196, 3))
    check("3", 3, 3)
    await receive(102, regular(via))
    # A short excursion, with the same demand throughout. HA wakes only
    # after the final winter mode and its direct answer have expired.
    await queued(receive, monkeypatch, 103, regular(ECO3) + reply(0x196, 3), 31)
    check("unavailable")
    await receive(134.1, regular(ECO3))
    check("unknown", 3, 3)
    await receive(134.2, reply(0x196, 3))
    check("3", 3, 3)


async def test_mode_expires_six_seconds_after_delivery(monitor, monkeypatch):
    _, receive, check, _ = monitor
    await queued(receive, monkeypatch, 101, regular(ECO3) + reply(0x196, 3), 2)
    check("3", 3, 3)
    await receive(107, demand(3) + report("1a100080"))
    check("unavailable")
    await receive(108, regular(ECO3))
    check("unknown", 3, 3)


async def test_choice_expires_thirty_seconds_after_delivery(monitor, monkeypatch):
    _, receive, check, _ = monitor
    await queued(receive, monkeypatch, 101, reply(0x196, 3), 2)
    for at in (105, 110, 115, 120, 125, 130):
        await receive(at, regular(ECO3))
        check("3", 3, 3)
    await receive(131, regular(ECO3))
    check("unknown", 3, 3)


@pytest.mark.parametrize(
    ("raw", "choice", "comparison"),
    [
        (reply(0x196, 2), "unknown", (3, 3)),
        (demand(3), "unknown", ()),
        (report("1a100080"), "3", ()),
    ],
    ids=["selection", "demand", "regulator"],
)
async def test_split_frame_cannot_refresh_an_input(monitor, raw, choice, comparison):
    rt, receive, check, _ = monitor
    await receive(101, reply(0x196, 3))
    check("3", 3, 3)
    await receive(102, raw[:5])
    await receive(103, raw[5:])
    check(choice, *comparison)
    if comparison:
        assert rt.fan_observation.conflicts(3, 103)
        assert rt.fan_observation.conflicts(2, 103)
    # Complete reports after a buffered fragment carry their own timestamp.
    await receive(104, raw[:5])
    await receive(105, raw[5:] + regular(ECO3) + reply(0x196, 3))
    check("3", 3, 3)


async def test_delayed_reply_cannot_confirm_unchanged_ha_selection(panel, monkeypatch):
    await panel.receive(101, regular(COMFORT))
    await queued(panel.receive, monkeypatch, 102, regular(ECO3) + reply(0x196, 3), 31)
    await panel.receive(133.1, regular(ECO3))
    assert panel.state == "3" and panel.stored is None
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(3)
    assert error.value.translation_key == "bde_control_eco_unknown"
    assert panel.session.already_current is None
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


async def test_future_choice_cannot_confirm_unchanged_ha_selection(panel):
    await panel.receive(101, reply(0x196, 3))
    assert panel.stored == 3
    await panel.receive(100.9, regular(ECO3))
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(3)
    assert error.value.translation_key == "bde_control_eco_unknown"
    assert panel.session.already_current is None
    assert panel.session.journal.record is None
    assert panel.stored is None
    for level in (2, 3):
        assert panel.session.runtime.fan_observation.conflicts(level, 100.9)
    # Returning to the old timestamp is not a second direct reply.
    await panel.receive(101, regular(ECO3))
    assert panel.stored is None
    await panel.receive(102, reply(0x196, 3))
    await panel.select(3)
    assert panel.stored == 3
    assert panel.session.already_current == "eco_level"
    panel.writer.write.assert_not_called()


async def test_invalid_demand_clears_selection_even_without_a_previous_demand(monitor):
    _, receive, check, _ = monitor
    await receive(101, demand(99))
    await receive(102, reply(0x196, 3))
    check("3")
    await receive(103, demand(99))
    check("unknown")
    await receive(104, regular(ECO3))
    check("unknown", 3, 3)


@pytest.mark.parametrize(
    "newer",
    [regular(ECO3), demand(3), reply(0x196, 2)],
    ids=["mode", "demand", "choice"],
)
async def test_backdated_reply_cannot_borrow_newer_context(panel, monkeypatch, newer):
    await panel.receive(101, newer)
    # The clock moves back at receipt but catches up by the time HA wakes.
    await queued(panel.receive, monkeypatch, 100.9, reply(0x196, 3), 0.2)
    await panel.receive(101.2, regular(ECO3))
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(3)
    assert error.value.translation_key == "bde_control_eco_unknown"
    assert panel.stored is None
    panel.writer.write.assert_not_called()
    await panel.receive(101.3, reply(0x196, 3))
    assert panel.stored == 3
