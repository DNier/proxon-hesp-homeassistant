"""A fresh Eco observation can support a new step, never revive an old one."""

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_ha_replay import cycle
from tests.test_bde_result import _check
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import ECO2, ECO3, reply


async def _select(panel, level, context):
    await panel.hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": panel.entity, "option": str(level)},
        blocking=True,
        context=context,
    )


async def _verify(panel, ctx, level, expired, status="unchanged"):
    assert panel.state == str(level) and panel.stored == level
    if expired:
        with pytest.raises(HomeAssistantError) as error:
            await _check(panel.hass, ctx, "eco_level", str(level))
        assert error.value.translation_key == "bde_result_missing"
        ctx = Context()
        await _select(panel, level, ctx)
        status = "unchanged"
    result = await _check(panel.hass, ctx, "eco_level", str(level))
    assert result["status"] == status
    assert panel.writer.write.call_args_list == panel.expected


@pytest.mark.parametrize("at", [130.999, 131.0, 131.001])
async def test_repeat_0196_cannot_renew_unchanged_eco_result(panel, at):
    await panel.receive(101, reply(0x196, 3))
    for when in (105, 110, 115, 120, 125):
        await panel.receive(when, b"".join(cycle(ECO3)))
    ctx = Context()
    await _select(panel, 3, ctx)
    await panel.receive(129, b"".join(cycle(ECO3)))
    await panel.receive(at, reply(0x196, 3))
    await _verify(panel, ctx, 3, at >= 131)
    assert panel.session.journal.record is None


@pytest.mark.parametrize(
    "index", [31, 34, 53, 67, 69], ids=["valves", "rpm", "target", "boost", "request"]
)
@pytest.mark.parametrize("at", [129.999, 130.0])
async def test_expired_prerequisite_before_identical_eco_report(panel, index, at):
    # Leave only one prerequisite at t=100. No timer runs before replacement.
    frames = cycle(ECO3)
    await panel.receive(125, b"".join(f for i, f in enumerate(frames) if i != index))
    await panel.receive(125.1, reply(0x196, 3))
    ctx = Context()
    await _select(panel, 3, ctx)
    await panel.receive(at, frames[index])
    await _verify(panel, ctx, 3, at >= 130)
    assert panel.session.journal.record is None


@pytest.mark.parametrize("at", [138.379, 138.38, 138.381])
async def test_eco_mode_expiry_preserves_confirmed_journal_only(panel, at):
    ctx = Context()

    async def select(option):
        await _select(panel, option, ctx)

    panel.select = select
    await panel.transition(ECO3, ECO2)
    original = panel.session.journal.record
    assert original.status == "confirmed"
    # Last 020A in rotation six arrived at 129.4 + 2.98. Its 6 s validity
    # expires before the direct 0196 or the HA result itself.
    await panel.receive(at, b"".join(cycle(ECO2)) + reply(0x196, 2))
    await _verify(panel, ctx, 2, at >= 138.38, status="confirmed")
    assert panel.session.journal.record == original
    assert panel.session.confirmed == panel.session.attempted == 1
    assert panel.writer.write.call_count == 3
