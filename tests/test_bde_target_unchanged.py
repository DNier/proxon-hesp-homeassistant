"""A matching Comfort setpoint cannot confirm a different controller state."""

import struct

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_result import _check
from tests.test_bde_temperature_ha import _cycle
from tests.test_bde_temperature_ha import panel as panel
from tests.test_bde_transaction import BOOST, COMFORT, COOLER, frame


async def _request(panel, state, context):
    await panel.hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": panel.entity, "value": state.target},
        context=context,
        blocking=True,
    )


@pytest.mark.parametrize("state", [COMFORT, COOLER], ids=["21", "20.5"])
@pytest.mark.parametrize(
    ("mismatch", "cause"),
    [
        (_cycle(BOOST)[66], "controller_fan_level"),
        (frame("224000", 0x0208, bytes.fromhex("ffffffff")), "controller_fan_level"),
        (frame("224000", 0x00D7, struct.pack("<ff", 10000, 5200)), "fan_controls"),
        (frame("224000", 0x00D7, struct.pack("<ff", 5200, 10000)), "fan_controls"),
        (
            frame("224000", 0x00D7, struct.pack("<ff", 5200, float("nan"))),
            "fan_controls",
        ),
    ],
    ids=["stage", "status", "supply", "extract", "invalid"],
)
async def test_matching_target_rejects_conflicting_fan_reports(
    panel, state, mismatch, cause
):
    reports = b"".join(_cycle(state))
    await panel.receive(101, reports + mismatch)
    assert panel.state() == str(state.target)
    ctx = Context()
    with pytest.raises(HomeAssistantError) as error:
        await _request(panel, state, ctx)
    assert error.value.translation_key == "bde_control_panel_conflict"
    assert panel.session.diagnostics()["panel_conflict"] == cause
    await panel.receive(106, reports)
    with pytest.raises(HomeAssistantError) as error:
        await _check(panel.hass, ctx, "target", str(state.target))
    assert error.value.translation_key == "bde_result_missing"
    fresh = Context()
    await _request(panel, state, fresh)
    result = await _check(panel.hass, fresh, "target", str(state.target))
    assert result["status"] == "unchanged"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("index", [66, 76], ids=["stage", "controls"])
@pytest.mark.parametrize("reason", ["expired", "split", "conflict"])
async def test_target_continuation_needs_unbroken_fan_feedback(panel, index, reason):
    reports = _cycle(COMFORT)
    others = b"".join(raw for i, raw in enumerate(reports) if i != index)
    await panel.receive(124, others)
    ctx = Context()
    await _request(panel, COMFORT, ctx)
    assert panel.session.command_status() == ("unchanged", "target")
    if reason == "expired":
        # Only the selected fan report ages out before result consumption.
        await panel.receive(130, others)
    elif reason == "split":
        # A later matching copy cannot restore the lost receipt time.
        await panel.receive(125, reports[index][:5])
        await panel.receive(126, reports[index][5:] + reports[index])
    else:
        await panel.receive(125, _cycle(BOOST)[index] + reports[index])
    with pytest.raises(HomeAssistantError) as error:
        await _check(panel.hass, ctx, "target", "21.0")
    assert error.value.translation_key == "bde_result_missing"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()
