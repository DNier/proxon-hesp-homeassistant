"""HA must distinguish withheld requests from missing device replies."""

from dataclasses import replace
from unittest.mock import call

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.proxon_hesp import bde_session
from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import DOMAIN
from tests.test_bde_command_feedback import status
from tests.test_bde_ha_boost_transitions import PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_local_delay import sample
from tests.test_bde_receiver_latency import prepare
from tests.test_bde_transaction import TRIGGER, reply


async def test_missed_first_query_keeps_original_operation(change, monkeypatch):
    session = change.session
    deadline = session._action.deadline
    at = 100 + change.turn * 4.9
    sample(session._lead, monkeypatch, at - 0.003)
    await change.rotation(change.before)
    change.writer.write.assert_not_called()
    assert session.diagnostics()["skipped_initial_slots"] == 1
    assert session._action.deadline == deadline
    await change.early_readback()
    await change.rotation(change.after, converging=True)
    await change.confirmed()


@pytest.mark.parametrize("step", ["baseline", "set", "readback"])
async def test_exact_step_is_withheld_once(change, hass, monkeypatch, step):
    session = change.session
    requested = "on" if change.after.boost else "off"
    assert status(hass).attributes["boost_request"] == requested
    if step == "baseline":
        await change.rotation(change.before, PRESET, reply(0x195, 30))
    elif step == "set":
        await prepare(change)
        # This is the last opportunity with room for confirmation.
        session._action.deadline = 100 + change.turn * 4.9 + 23
    elif step == "readback":
        await change.set_once()
    assert "abort_step" not in status(hass).attributes
    at = 100 + change.turn * 4.9
    sample(session._lead, monkeypatch, at - 0.003)
    await change.receive(at, TRIGGER)
    await change.rejected("readback" if step == "readback" else None)
    attrs = status(hass).attributes
    assert attrs["boost_request"] == requested
    exported = session.runtime.diagnostics()["bde_controls"]
    for data in (attrs, exported):
        assert data["abort_step"] == step
        assert data["abort_reason"] == "time_budget"
    expected = {step: {"time_budget": 1}}
    budget = exported["handoff_budget"]
    assert budget["limits"] == ["late_at_delivery"]
    assert budget["elapsed_us"]["total"] == 3000
    assert "handoff_budget" not in attrs
    assert exported["handoff_rejections"] == expected
    exported["handoff_rejections"][step].clear()
    assert session.diagnostics()["handoff_rejections"] == expected
    assert change.writer.write.call_args_list == change.expected
    # A local explanation must not change the durable interlock format.
    saved = BdeJournal()
    await saved.open(hass, session.entry)
    assert saved.record == session.journal.record
    assert saved.blocked == (step == "readback")
    if step == "readback":
        assert attrs["missing_confirmation"] == "readback"
        issue = ir.async_get(hass).async_get_issue(DOMAIN, session._issue_id)
        assert issue.translation_key == (
            "bde_control_waiting"
            if change.after.boost
            else "bde_control_boost_stop_waiting"
        )
        # A later passive recovery must not turn a missed query into a reply.
        change.turn += 1
        for _ in range(3):
            await change.rotation(change.after)
        await change.receive(100 + change.turn * 4.9, TRIGGER)
        await hass.async_block_till_done()
        assert status(hass).state == "reconciled"
        assert status(hass).attributes["boost_request"] == requested
        assert ir.async_get(hass).async_get_issue(DOMAIN, session._issue_id) is None
        assert status(hass).attributes["abort_step"] == "readback"
        assert session.diagnostics()["handoff_rejections"] == expected
        assert session.diagnostics()["handoff_budget"] == budget
        return
    # The next already-satisfied call supersedes the HA status. The export
    # still describes the last reserved operation until another reservation.
    await hass.services.async_call(
        "switch",
        "turn_on" if change.before.boost else "turn_off",
        {"entity_id": change.entity},
        blocking=True,
    )
    assert status(hass).state == "unchanged"
    assert "boost_request" not in status(hass).attributes
    assert "abort_step" not in status(hass).attributes
    assert "abort_reason" not in status(hass).attributes
    assert session.diagnostics()["abort_step"] == step
    for other in ({"operation_id": "f" * 32}, {"host": "moved.test"}):
        with monkeypatch.context() as patch:
            patch.setattr(session.journal, "record", replace(saved.record, **other))
            assert "abort_step" not in session.diagnostics()


@pytest.mark.parametrize(
    "fault",
    [
        "previous_processing",
        "no_empty_sample",
        "timing_order",
        "pending_input",
        "transport_not_ready",
        "socket_error",
    ],
)
async def test_only_the_proven_handoff_failure_is_reported(
    change, hass, monkeypatch, fault
):
    at = await prepare(change)
    session = change.session
    if fault == "previous_processing":
        session._previous_read_in_time = False
    elif fault == "no_empty_sample":
        session._lead.timer.cancel()
        monkeypatch.setattr(session._lead, "sample", lambda: None)
    elif fault == "timing_order":
        sample(session._lead, monkeypatch, at + 0.0001)
    elif fault == "pending_input":
        sample(session._lead, monkeypatch, at - 0.0001)
        monkeypatch.setattr(type(session.runtime), "pending_input", True)
    elif fault == "transport_not_ready":
        change.writer.transport.get_write_buffer_size.return_value = 1
    else:
        bde_session.select.side_effect = OSError
    await change.receive(at, TRIGGER)
    await change.rejected()
    reason = "transport_not_ready" if fault == "socket_error" else fault
    assert status(hass).attributes["abort_reason"] == reason
    assert session.diagnostics()["handoff_rejections"] == {"set": {reason: 1}}
    assert "handoff_budget" not in session.diagnostics()


async def test_sent_readback_without_reply_is_not_a_withheld_step(change, hass):
    await change.set_once()
    await change.receive(100 + change.turn * 4.9, TRIGGER)
    change.expected.append(call(READ))
    assert change.writer.write.call_args_list == change.expected
    change.session.abort()
    await change.rejected("readback")
    assert status(hass).attributes["missing_confirmation"] == "readback"
    assert "abort_step" not in status(hass).attributes
    assert "abort_reason" not in status(hass).attributes
    assert change.session.diagnostics()["handoff_rejections"] == {}
    assert "handoff_budget" not in change.session.diagnostics()
