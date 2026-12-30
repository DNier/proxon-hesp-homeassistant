"""Explain a withheld P2 step without extending its send opportunity."""

from dataclasses import replace
from unittest.mock import call

import pytest

from custom_components.proxon_hesp import bde_session
from tests.test_bde_command_feedback import status
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_local_delay import sample
from tests.test_bde_receiver_latency import prepare, queued
from tests.test_bde_transaction import TRIGGER


@pytest.mark.parametrize(
    ("before", "queue", "check", "limit"),
    [
        (1500, 0, 0, "late_at_delivery"),
        (800, 900, 0, "late_at_dispatch"),
        (700, 500, 301, "late_at_check"),
        (1700, 900, 400, "late_at_delivery"),
        (700, 500, 299, None),
    ],
)
async def test_budget_decomposition_includes_only_one_actual_attempt(
    change, hass, monkeypatch, before, queue, check, limit
):
    session = change.session
    at = await prepare(change)
    # No later slot fits the confirmation reserve.
    session._action.deadline = at + 23
    sample(session._lead, monkeypatch, at - before / 1e6)

    immediate = bde_session.select

    def ready(*args):
        monkeypatch.setattr(bde_session, "select", immediate)
        monkeypatch.setattr(
            bde_session.time, "monotonic", lambda: at + (queue + check) / 1e6
        )
        return [], args[1], []

    monkeypatch.setattr(bde_session, "select", ready)
    await queued(change.receive, monkeypatch, at, TRIGGER, queue / 1e6)
    if limit is None:
        change.expected.append(call(change.command))
        session.abort()
        await change.rejected("acknowledgement")
        assert "handoff_budget" not in session.diagnostics()
        return
    await change.rejected()
    assert session.attempted == 0
    assert "handoff_budget" not in status(hass).attributes
    data = session.runtime.diagnostics()["bde_controls"]
    assert data["abort_reason"] == "time_budget"
    assert data["abort_step"] == "set"
    expected = {
        "limits": [limit],
        "elapsed_us": {
            "before_delivery": before,
            "queue": queue,
            "check": check,
            "total": before + queue + check,
        },
    }
    assert data["handoff_budget"] == expected
    data["handoff_budget"]["elapsed_us"].clear()
    data["handoff_budget"]["limits"].clear()
    assert session.diagnostics()["handoff_budget"] == expected
    for other in ({"operation_id": "f" * 32}, {"host": "moved.test"}):
        with monkeypatch.context() as patch:
            patch.setattr(
                session.journal, "record", replace(session.journal.record, **other)
            )
            assert "handoff_budget" not in session.diagnostics()


@pytest.mark.parametrize(
    ("limit", "names"),
    [
        ("baseline", ["baseline_expired"]),
        ("confirmation", ["confirmation_reserve"]),
        (
            "all",
            [
                "late_at_check",
                "operation_deadline",
                "baseline_expired",
                "prerequisite_expired",
                "confirmation_reserve",
            ],
        ),
    ],
)
async def test_set_limit_is_independent_of_local_window(
    change, monkeypatch, limit, names
):
    session = change.session
    at = await prepare(change)
    sample(session._lead, monkeypatch, at - 0.0005)
    action = session._action
    # Keep the trigger admissible, but leave less than a millisecond
    # before one of the inclusive step limits. Test that actual deadline
    # checks are not replaced by a rounded local measurement.
    if limit == "baseline":
        action._pre_read = at - 10.9999
        action._first = at - 16
    if limit == "confirmation":
        action.deadline = at + 22.0001
    end = action.deadline if limit == "all" else at + 0.0002

    def ready(*args):
        monkeypatch.setattr(bde_session.time, "monotonic", lambda: end)
        return [], args[1], []

    monkeypatch.setattr(bde_session, "select", ready)
    await change.receive(at, TRIGGER)
    await change.rejected()
    budget = session.diagnostics()["handoff_budget"]
    assert budget["limits"] == names
    if limit != "all":
        assert budget["elapsed_us"]["total"] == 700


@pytest.mark.parametrize("final", ["backwards", "invalid", "deadline"])
async def test_uncertain_clock_and_overall_deadline_are_distinct(
    change, monkeypatch, final
):
    session = change.session
    at = 100 + change.turn * 4.9
    sample(session._lead, monkeypatch, at - 0.0005)
    end = {
        "backwards": at - 0.0001,
        "invalid": float("nan"),
        "deadline": session._action.deadline,
    }[final]

    def ready(*args):
        monkeypatch.setattr(bde_session.time, "monotonic", lambda: end)
        return [], args[1], []

    monkeypatch.setattr(bde_session, "select", ready)
    await change.receive(at, TRIGGER)
    monkeypatch.setattr(bde_session.time, "monotonic", lambda: at)
    await change.rejected()
    budget = session.diagnostics()["handoff_budget"]
    if final == "deadline":
        assert budget["limits"] == ["late_at_check", "operation_deadline"]
    else:
        assert budget == {"limits": ["invalid_order"]}
    change.writer.write.assert_not_called()
