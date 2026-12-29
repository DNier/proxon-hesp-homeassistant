"""A matching replacement cannot revive an earlier mode or boost result."""

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_control_entities import ids
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import BOOST, COMFORT, ECO3

COMMON = [31, 34, 53, 59, 67, 69]  # 006C, 051C, 0227, 020A, 01F8, 00E1


async def _verify(hass, ctx, key, expected, expired, status="unchanged"):
    if expired:
        with pytest.raises(HomeAssistantError) as error:
            await _check(hass, ctx, key, expected)
        assert error.value.translation_key == "bde_result_missing"
    else:
        assert (await _check(hass, ctx, key, expected))["status"] == status


@pytest.mark.parametrize("index", COMMON)
@pytest.mark.parametrize("at", [129.999, 130.0])
async def test_mode_cannot_resume_after_identical_report(hass, panel, index, at):
    frames = cycle(ECO3)
    await panel.receive(124, b"".join(f for i, f in enumerate(frames) if i != index))
    ctx = Context()
    await _select_mode(hass, ctx)
    await panel.receive(at, frames[index])
    await _verify(hass, ctx, "mode", "eco_winter", at >= 130)
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize("state", [COMFORT, BOOST], ids=["off", "on"])
@pytest.mark.parametrize("index", [*COMMON, 66, 76])  # Also 0208 and 00D7.
@pytest.mark.parametrize("at", [129.999, 130.0])
async def test_boost_cannot_resume_after_identical_report(
    hass, monkeypatch, tmp_path, state, index, at
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, state) as (_, writer, receive):
        expected = "on" if state.boost else "off"
        frames = cycle(state)
        await receive(124, b"".join(f for i, f in enumerate(frames) if i != index))
        ctx = Context()
        await hass.services.async_call(
            "switch",
            f"turn_{expected}",
            {"entity_id": ids(hass)["boost"]},
            context=ctx,
            blocking=True,
        )
        await receive(at, frames[index])
        await _verify(hass, ctx, "boost", expected, at >= 130)
        writer.write.assert_not_called()


@pytest.mark.parametrize("delay", [29.999, 30.001])
async def test_loss_of_compressor_feedback_revokes_only_continuation(
    hass, change, delay
):
    await change.early_readback()
    ctx = change.session.command_context
    await change.rotation(change.after, converging=True)
    await change.confirmed()
    journal = change.session.journal.record
    # 051C precedes the final 00D7. Its 30 seconds expire while the
    # confirmation itself is still fresh. Keep all other inputs current.
    last_rpm = 100 + (change.turn - 1) * 4.9 + 1.7
    frames = cycle(change.after)
    other = b"".join(f for i, f in enumerate(frames) if i != 34)
    for offset in range(5, 30, 5):
        await change.receive(last_rpm + offset, other)
    await change.receive(last_rpm + delay, frames[34])
    expected = "on" if change.after.boost else "off"
    await _verify(hass, ctx, "boost", expected, delay >= 30, "confirmed")
    assert change.session.journal.record == journal
    assert change.session.attempted == change.session.confirmed == 1
    assert change.writer.write.call_args_list == change.expected
