"""An already matching 01F8 and 00E1 cannot confirm a lagging regulator."""

import struct

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests.test_bde_command_feedback import status
from tests.test_bde_control_entities import command_state, ids
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_result import _check
from tests.test_bde_transaction import BOOST, COMFORT, frame


@pytest.mark.parametrize("state", [BOOST, COMFORT], ids=["on", "off"])
@pytest.mark.parametrize(
    "conflict",
    ["stage", "status_word", "supply", "extract", "invalid_supply", "invalid_both"],
)
async def test_boost_noop_waits_for_exact_controller_and_fan_pair(
    hass, monkeypatch, tmp_path, state, conflict
):
    hass.config.config_dir = str(tmp_path)
    other = COMFORT if state.boost else BOOST
    expected = "on" if state.boost else "off"
    requested, previous = (10000, 5200) if state.boost else (5200, 10000)
    if conflict == "stage":
        mismatch = cycle(other)[66]
    elif conflict == "status_word":
        # A known alternative status reports the same stage, but is outside
        # the reference operating conditions of this switch.
        word = "22110080" if state.boost else "1a130080"
        mismatch = frame("224000", 0x208, bytes.fromhex(word))
    else:
        values = {
            "supply": (previous, requested),
            "extract": (requested, previous),
            "invalid_supply": (float("nan"), requested),
            "invalid_both": (float("nan"), float("nan")),
        }
        mismatch = frame("224000", 0xD7, struct.pack("<ff", *values[conflict]))

    async with replay(hass, monkeypatch, state) as (session, writer, receive):
        switch = ids(hass)["boost"]

        async def request(context):
            await hass.services.async_call(
                "switch",
                f"turn_{expected}",
                {"entity_id": switch},
                context=context,
                blocking=True,
            )

        await receive(101, mismatch)
        assert hass.states.is_state(switch, expected)
        ctx = Context()
        with pytest.raises(HomeAssistantError) as error:
            await request(ctx)
        assert error.value.translation_key == "bde_control_panel_conflict"
        assert command_state(hass) == ("refused", "boost")
        cause = (
            "controller_fan_level"
            if conflict in ("stage", "status_word")
            else "fan_controls"
        )
        assert session.diagnostics()["panel_conflict"] == cause
        assert status(hass).attributes["refusal_reason"] == cause

        # Recovery permits a new request, never the old continuation.
        await receive(105, b"".join(cycle(state)))
        with pytest.raises(HomeAssistantError) as error:
            await _check(hass, ctx, "boost", expected)
        assert error.value.translation_key == "bde_result_missing"
        retry = Context()
        await request(retry)
        assert (await _check(hass, retry, "boost", expected))["status"] == "unchanged"
        assert session.journal.record is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("state", [BOOST, COMFORT], ids=["on", "off"])
@pytest.mark.parametrize("index", [66, 76], ids=["stage", "controls"])
@pytest.mark.parametrize("reason", ["expired", "split"])
async def test_boost_noop_requires_fresh_feedback_when_automation_continues(
    hass, monkeypatch, tmp_path, state, index, reason
):
    hass.config.config_dir = str(tmp_path)
    expected = "on" if state.boost else "off"
    async with replay(hass, monkeypatch, state) as (_, writer, receive):
        reports = cycle(state)
        fresh = b"".join(f for i, f in enumerate(reports) if i != index)
        await receive(124, fresh)
        ctx = Context()
        await hass.services.async_call(
            "switch",
            f"turn_{expected}",
            {"entity_id": ids(hass)["boost"]},
            context=ctx,
            blocking=True,
        )
        assert command_state(hass) == ("unchanged", "boost")
        if reason == "expired":
            # Only the selected report has reached the age limit of 30 s.
            await receive(130, fresh)
        else:
            # A matching payload without a unique receipt cannot be healed
            # by another matching sample from the same receive.
            await receive(125, reports[index][:5])
            await receive(126, reports[index][5:] + reports[index])
        with pytest.raises(HomeAssistantError) as error:
            await _check(hass, ctx, "boost", expected)
        assert error.value.translation_key == "bde_result_missing"
        writer.write.assert_not_called()
