"""Ambiguous Eco data cannot be restored by an earlier panel answer."""

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_eco_action_ha import panel as panel
from tests.test_bde_eco_observation import demand, regular
from tests.test_bde_receiver_latency import queued
from tests.test_bde_transaction import ECO3, frame, reply


@pytest.mark.parametrize("event", ["fragment", "checksum"])
async def test_backdated_answer_after_uncertain_eco_choice(panel, monkeypatch, event):
    await panel.receive(101, reply(0x196, 3))
    assert panel.stored == 3
    changed = reply(0x196, 2)
    if event == "fragment":
        await panel.receive(101.9, changed[:6])
        await panel.receive(102, changed[6:])
    else:
        await panel.receive(102, changed[:-1] + bytes([changed[-1] ^ 1]))
    assert panel.stored is None
    # Simulate a reversal at receipt that is hidden by a late reader wakeup.
    await queued(panel.receive, monkeypatch, 101.8, reply(0x196, 3), 0.3)
    await panel.receive(102.2, regular(ECO3))
    assert panel.state == "3" and panel.stored is None
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(3)
    assert error.value.translation_key == "bde_control_eco_unknown"
    assert panel.session.already_current is None
    await panel.receive(102.3, reply(0x196, 3))
    assert panel.stored == 3
    await panel.select(3)
    assert panel.session.already_current == "eco_level"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


async def test_aged_request_still_vetoes_extra_same_demand(panel):
    await panel.receive(101, reply(0x196, 3))
    assert panel.stored == 3
    # The mode survives. The last 00E1 has expired and no 01F8 followed it.
    await panel.receive(104.9, frame("118000", 0x20A, b"\x02\0"))
    await panel.receive(106.1, demand(3))
    await panel.receive(107, regular(ECO3))
    assert panel.state == "3" and panel.stored is None
    with pytest.raises(HomeAssistantError) as error:
        await panel.select(3)
    assert error.value.translation_key == "bde_control_eco_unknown"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


async def test_complete_following_answer_in_same_late_read_is_new_evidence(
    panel, monkeypatch
):
    changed = reply(0x196, 2)
    await panel.receive(101, changed[:6])
    await queued(panel.receive, monkeypatch, 102, changed[6:] + reply(0x196, 3), 0.4)
    assert panel.stored == 3
    await panel.select(3)
    assert panel.session.already_current == "eco_level"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("boundary", ["new-flags", "new-mode", "changed-level"])
async def test_aged_request_is_not_a_veto_across_a_boundary(panel, boundary):
    await panel.receive(101, reply(0x196, 3))
    await panel.receive(104.9, frame("118000", 0x20A, b"\x02\0"))
    if boundary == "new-flags":
        await panel.receive(106, frame("118000", 0x1F8, bytes(4)))
    elif boundary == "new-mode":
        await panel.receive(105, frame("118000", 0x20A, b"\x03\0"))
        await panel.receive(106, frame("118000", 0x20A, b"\x02\0") + reply(0x196, 3))
    else:
        await panel.receive(106, reply(0x196, 2))
    level = 2 if boundary == "changed-level" else 3
    await panel.receive(106.1, demand(level))
    assert panel.session.runtime.eco_selection() == level
    assert panel.session.runtime.fan_comparison() is None
    panel.writer.write.assert_not_called()
