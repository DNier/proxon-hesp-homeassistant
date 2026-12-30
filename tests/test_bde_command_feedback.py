"""The HA status explains a conflicting sample without claiming its cause."""

from dataclasses import replace

import pytest
from homeassistant.core import Context
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import DOMAIN
from tests.test_bde_ha_boost_transitions import PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_transaction import TRIGGER, reply


def status(hass):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "panel_bde_command_status"
    )
    return hass.states.get(entity_id)


@pytest.mark.parametrize("signal", ["duration", "boost", "target", "mode", "rpm"])
async def test_no_set_after_change_and_no_old_conflict_on_noop(change, hass, signal):
    assert "conflict" not in status(hass).attributes
    await change.rotation(
        change.before, PRESET, reply(0x195, 61 if signal == "duration" else 30)
    )
    if signal != "duration":
        state = change.before
        if signal == "target":
            state = replace(state, target=20.5)
        if signal == "mode":
            state = replace(state, mode=2)
        if signal == "rpm":
            state = replace(state, rpm=3200)
        direct = change.after if signal == "boost" else change.before
        await change.rotation(state, READ, reply(0x19A, direct.boost))
    await change.rejected()
    assert status(hass).attributes["conflict"] == signal
    assert change.session.diagnostics()["conflict"] == signal
    # The next matching sample cannot reverse the abort. A separate, already
    # satisfied service call must not present the old conflict as its own.
    await change.rotation(change.before)
    assert status(hass).attributes["conflict"] == signal
    if signal == "mode":
        # Only the next rotation has a target received under fresh Comfort.
        switch = hass.states.get(change.entity)
        assert switch.state == ("on" if change.before.boost else "off")
        assert switch.attributes["write_blocked"]
        await change.rotation(change.before)
    if signal == "duration":
        # Regular cycles cannot resolve a direct 0195 conflict.
        await change.receive(100 + change.turn * 4.9, reply(0x195, 30))
    assert status(hass).attributes["conflict"] == signal
    context = Context()
    await hass.services.async_call(
        "switch",
        "turn_on" if change.before.boost else "turn_off",
        {"entity_id": change.entity},
        blocking=True,
        context=context,
    )
    assert status(hass).state == "unchanged"
    assert status(hass).context.id == context.id
    assert "conflict" not in status(hass).attributes
    assert change.session.diagnostics()["conflict"] == signal
    assert change.session.attempted == 0


async def test_conflict_after_write_is_durable_and_resolution_is_passive(change, hass):
    await change.early_readback()
    assert "conflict" not in status(hass).attributes
    await change.rotation(change.before)
    await change.rejected("cyclic_values")
    original = status(hass)
    assert original.attributes["missing_confirmation"] == "cyclic_values"
    assert "resolution" not in original.attributes
    assert original.attributes["conflict"] == "boost"
    assert change.session.diagnostics()["conflict"] == "boost"
    assert change.session.command_context is None
    journal = BdeJournal()
    await journal.open(hass, change.session.entry)
    assert journal.blocked and journal.record.conflict == "boost"

    # Three consistent cycles resolve the current setting. Nothing is retried
    # and the passive update must not inherit the service call's context.
    # Keep the replay clock continuous even if the journal finishes before
    # the last frames of the conflicting rotation have arrived.
    for _ in range(3):
        await change.rotation(change.before)
    assert change.session.blocked
    await change.receive(100 + change.turn * 4.9, TRIGGER)
    await hass.async_block_till_done()
    current = status(hass)
    assert current.state == "reconciled" and current.context.id != original.context.id
    assert current.attributes["missing_confirmation"] == "cyclic_values"
    assert current.attributes["resolution"] == "passive"
    assert current.attributes["conflict"] == "boost"
    reopened = BdeJournal()
    await reopened.open(hass, change.session.entry)
    assert not reopened.blocked
    assert reopened.record.operation_id == journal.record.operation_id
    assert reopened.record.status == "unconfirmed"
    assert reopened.record.observed is change.before.boost
    assert reopened.record.conflict == "boost"
    assert change.session.attempted == 1 and change.session.confirmed == 0


async def test_no_contradiction_inferred_from_unavailable_link(change, hass):
    await change.set_once()
    await change.receive(100 + change.turn * 4.9, None)
    await change.rejected("cyclic_values")
    assert change.session.diagnostics()["conflict"] is None
    assert "conflict" not in status(hass).attributes
