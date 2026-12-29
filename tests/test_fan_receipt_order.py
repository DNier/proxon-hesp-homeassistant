"""Preserve P2 fan evidence boundaries when a queued frame hides a clock reversal."""

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_eco_action_ha import panel as panel
from tests.test_bde_eco_observation import demand, regular, report
from tests.test_bde_eco_observation import monitor as monitor
from tests.test_bde_receiver_latency import queued
from tests.test_bde_transaction import COMFORT, ECO3, frame, reply


async def test_backdated_choice_cannot_undo_a_newer_rejected_level(panel, monkeypatch):
    await panel.receive(101, reply(0x196, 4))
    assert panel.stored is None
    await queued(panel.receive, monkeypatch, 100.9, reply(0x196, 3), 0.2)
    await panel.receive(101.2, regular(ECO3))
    assert panel.state == "3" and panel.stored is None
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(3)
    assert error.value.translation_key == "bde_control_eco_unknown"
    await panel.receive(101.3, reply(0x196, 3))
    assert panel.stored == 3
    await panel.select(3)
    assert panel.session.already_current == "eco_level"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    "backdated", [demand(4), report("22100080")], ids=["demand", "controller"]
)
async def test_previous_mode_cannot_supply_a_new_fan_comparison(
    monitor, monkeypatch, backdated
):
    _, receive, check, sensor = monitor
    await receive(101, regular(COMFORT))
    check("unavailable", 3, 3)
    await queued(receive, monkeypatch, 100.9, backdated, 0.2)
    check("unavailable")
    assert sensor("bde_boost_timer").state == "off"
    await receive(101.2, regular(COMFORT))
    check("unavailable", 3, 3)


@pytest.mark.parametrize("event", ["backdated", "split", "invalid"])
async def test_uncertain_flags_cannot_legitimize_an_extra_same_demand(
    panel, monkeypatch, event
):
    await panel.receive(101, reply(0x196, 3))
    assert panel.stored == 3
    flags = frame("118000", 0x1F8, bytes(4))
    if event == "backdated":
        await queued(panel.receive, monkeypatch, 99.9, flags, 1.2)
    elif event == "split":
        await panel.receive(101.1, flags[:5])
        await panel.receive(101.2, flags[5:])
    else:
        await panel.receive(101.1, frame("118000", 0x1F8, b"\xff" * 4))
    await panel.receive(102, demand(3))
    await panel.receive(103, regular(ECO3))
    assert panel.state == "3" and panel.stored is None
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(3)
    assert error.value.translation_key == "bde_control_eco_unknown"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()
