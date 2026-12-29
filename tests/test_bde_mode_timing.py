"""Check only the offline planner. No synthetic order qualifies a real command."""

from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import PanelInstant, plan_change
from tests.test_bde_mode_change import (
    ALL,
    BOTH,
    ORDER,
    PROOF,
    START,
    TRIGGER,
    attempt,
    confirm,
    receipt,
    stamp,
    witness,
)


def _before(field):
    plan = plan_change(START, BOTH, ALL, verified=PROOF)
    state = START
    for key in ORDER[: ORDER.index(field)]:
        step = attempt(plan, state, ALL)
        state = replace(state, **{key: step.value})
        confirm(plan, step, state)
    return plan, state


def _result(plan, step, state):
    proof = receipt(plan, step)
    observed = replace(state, **{step.field: step.value})
    received = replace(proof.trigger, ns=proof.closed_ns)
    return dict(
        field=step.field,
        acknowledged=True,
        readback=proof,
        observed=observed,
        rights=ALL,
        received=received,
        panel=witness(observed, received),
    )


@pytest.mark.parametrize("field", ["mode", "cooling"])
@pytest.mark.parametrize("gap", [5_050_000_001, 9_800_000_000])
def test_fresh_panel_cannot_bridge_missing_rotation_between_steps(field, gap):
    previous = ORDER[ORDER.index(field) - 1]
    plan, state = _before(previous)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    proof = evidence["readback"]
    plan.confirm_step(step, **evidence)
    state = evidence["observed"]
    step = plan.begin_step(state, ALL)
    start = proof.control_start_ns if previous == "ptc" else proof.read_start_ns
    trigger = replace(proof.trigger, ns=start + gap)
    assert not plan.mark_attempted(
        step, state, ALL, trigger=trigger, panel=witness(state, trigger)
    )
    index = ORDER.index(field)
    assert plan.result() == {
        "confirmed": list(ORDER[:index]),
        "uncertain": [],
        "unsent": list(ORDER[index:]),
        "reason": "missing",
    }


@pytest.mark.parametrize(
    ("gap_ns", "accepted"),
    [(13_999_999, False), (14_000_000, True), (24_000_000, True), (24_000_001, False)],
)
def test_immediate_dispatch_window_after_ptc_closing_request(gap_ns, accepted):
    plan, state = _before("mode")
    step = plan.begin_step(state, ALL)
    # The synthetic control rotation closes 20 ms before the nominal trigger.
    first = stamp(plan)
    trigger = replace(first, ns=first.ns - 20_000_000 + gap_ns)
    assert (
        plan.mark_attempted(
            step, state, ALL, trigger=trigger, panel=witness(state, trigger)
        )
        is accepted
    )
    assert plan.result()["confirmed"] == ["ptc"]
    assert plan.result()["uncertain"] == (["mode"] if accepted else [])
    assert plan.result()["unsent"] == (["cooling"] if accepted else ["mode", "cooling"])


@pytest.mark.parametrize("field", ["mode", "cooling"])
@pytest.mark.parametrize(
    ("rotation_ns", "accepted"),
    [
        (4_749_999_999, False),
        (4_750_000_000, True),
        (5_050_000_000, True),
        (5_050_000_001, False),
    ],
)
def test_wait_one_rotation_before_dispatch(field, rotation_ns, accepted):
    plan, state = _before(field)
    step = plan.begin_step(state, ALL)
    # A 25 ms pause after the PTC close permits observation but no immediate SET.
    # For cooling leave enough time before the initial PTC evidence expires.
    offset = 5_000_000 if field == "mode" else -100_000_000
    nominal = stamp(plan)
    first = replace(nominal, ns=nominal.ns + offset)
    trigger = replace(first, ns=first.ns + rotation_ns)
    assert (
        plan.mark_attempted(
            step,
            state,
            ALL,
            trigger=trigger,
            panel=witness(state, trigger),
            intervening=(first,),
        )
        is accepted
    )
    assert plan.result()["confirmed"] == list(ORDER[: ORDER.index(field)])
    assert plan.result()["uncertain"] == ([field] if accepted else [])


@pytest.mark.parametrize(
    "chain",
    [
        "complete",
        "disconnect",
        "duplicate",
        "reversed",
        "missing",
        "foreign",
        "list",
        "oversize",
    ],
)
def test_every_intervening_rotation_must_be_contiguous_and_on_the_same_link(chain):
    plan, state = _before("mode")
    step = plan.begin_step(state, ALL)
    first = stamp(plan)
    middle = replace(first, ns=first.ns + 4_900_000_000)
    last = replace(middle, ns=middle.ns + 4_900_000_000)
    trigger = replace(last, ns=last.ns + 4_900_000_000)
    intervening = {
        "complete": (first, middle, last),
        "disconnect": (first, replace(middle, connection="other"), last),
        "duplicate": (first, middle, middle, last),
        "reversed": (first, last, middle),
        "missing": (first, last),
        "foreign": (first, middle.ns, last),
        "list": [first, middle, last],
        "oversize": (first, middle, last) * 3,
    }[chain]
    accepted = chain == "complete"
    assert (
        plan.mark_attempted(
            step,
            state,
            ALL,
            trigger=trigger,
            panel=witness(state, trigger),
            intervening=intervening,
        )
        is accepted
    )
    assert plan.result()["confirmed"] == ["ptc"]
    assert plan.result()["uncertain"] == (["mode"] if accepted else [])
    if not accepted:
        assert plan.result()["unsent"] == ["mode", "cooling"]
        assert plan.reason == "missing"


def test_first_step_cannot_inherit_a_rotation_from_an_earlier_order():
    plan, state = _before("ptc")
    step = plan.begin_step(state, ALL)
    trigger = replace(TRIGGER, ns=TRIGGER.ns + 4_900_000_000)
    assert not plan.mark_attempted(
        step,
        state,
        ALL,
        trigger=trigger,
        panel=witness(state, trigger),
        intervening=(TRIGGER,),
    )
    assert plan.result()["unsent"] == list(ORDER)
    assert plan.reason == "missing"


@pytest.mark.parametrize("field", ORDER)
@pytest.mark.parametrize("echo", [False, True])
def test_delayed_baseline_and_actual_undo_both_stop_progress(field, echo):
    plan, state = _before(field)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    if echo:
        plan.observe(evidence["observed"], ALL)
    plan.confirm_step(step, **(evidence | {"observed": state}))
    plan.confirm_step(step, **evidence)
    assert plan.observed == state
    assert plan.result() == {
        "confirmed": list(ORDER[: ORDER.index(field)]),
        "uncertain": [field],
        "unsent": list(ORDER[ORDER.index(field) + 1 :]),
        "reason": "panel_change" if echo else "missing",
    }


@pytest.mark.parametrize("field", ORDER)
@pytest.mark.parametrize("saw_target", [False, True])
def test_unchanged_readback_alone_cannot_prove_an_intervention(field, saw_target):
    plan, state = _before(field)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    if saw_target:
        plan.observe(evidence["observed"], ALL)
    old = getattr(state, field)
    words = dict(primary=old, control=old) if field == "ptc" else dict(value=old)
    evidence.update(
        readback=replace(evidence["readback"], **words),
        observed=state,
        panel=witness(state, evidence["received"]),
    )
    plan.confirm_step(step, **evidence)
    assert plan.observed == state
    assert plan.reason == ("panel_change" if saw_target else "missing")
    assert plan.result()["uncertain"] == [field]
    assert plan.begin_step(state, ALL) is None


@pytest.mark.parametrize("field", ORDER)
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_direct_baseline_can_follow_an_earlier_independent_target(field, offset):
    plan, state = _before(field)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    proof = evidence["readback"]
    first = proof.primary_ns if field == "ptc" else proof.direct_ns
    panel = evidence["panel"]
    at = replace(evidence["received"], ns=first + offset)
    reading = replace(getattr(panel, field), at=at)
    old = getattr(state, field)
    words = dict(primary=old, control=old) if field == "ptc" else dict(value=old)
    evidence.update(
        readback=replace(proof, **words),
        observed=state,
        panel=replace(panel, **{field: reading}),
    )
    plan.confirm_step(step, **evidence)
    assert plan.observed == state
    assert plan.reason == ("panel_change" if offset < 0 else "missing")
    assert plan.result()["uncertain"] == [field]
    assert plan.begin_step(state, ALL) is None


@pytest.mark.parametrize("field", ORDER)
@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("lost", ["none", "feedback", "rights", "ack", "foreign"])
def test_only_a_later_panel_choice_can_undo_a_direct_target(field, offset, lost):
    plan, state = _before(field)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    proof = evidence["readback"]
    # The PTC comparison becomes conclusive only on its second direct answer.
    direct = proof.control_ns if field == "ptc" else proof.direct_ns
    now = evidence["received"]
    at = replace(now, ns=direct + offset)
    if lost == "foreign":
        at = replace(at, connection="other")
    panel = witness(state, now)
    reading = replace(getattr(panel, field), at=at)
    plan.confirm_step(
        step,
        **(
            evidence
            | dict(
                acknowledged=lost != "ack",
                observed=None if lost == "feedback" else state,
                panel=replace(panel, **{field: reading}),
                rights=ALL - {field} if lost == "rights" else ALL,
            )
        ),
    )
    reversed_at_panel = offset > 0 and lost not in {"ack", "foreign"}
    reason = "permission" if lost == "rights" else "missing"
    assert plan.reason == ("panel_change" if reversed_at_panel else reason)
    if reversed_at_panel:
        assert plan.observed == state
    plan.confirm_step(step, **evidence)
    assert plan.result()["confirmed"] == list(ORDER[: ORDER.index(field)])
    assert plan.result()["uncertain"] == [field]
    assert plan.result()["unsent"] == list(ORDER[ORDER.index(field) + 1 :])
    assert plan.begin_step(state, ALL) is None


@pytest.mark.parametrize("field", ORDER)
def test_missing_trigger_prevents_the_attempt_even_for_a_single_value(field):
    plan, state = _before(field)
    step = plan.begin_step(state, ALL)
    assert not plan.mark_attempted(step, state, ALL)
    assert not plan.mark_attempted(step, state, ALL, trigger=stamp(plan))
    assert plan.result()["uncertain"] == []
    assert plan.result()["unsent"] == list(ORDER[ORDER.index(field) :])


@pytest.mark.parametrize("field", ["mode", "cooling"])
@pytest.mark.parametrize(
    "fault",
    [
        "other_connection",
        "other_attempt",
        "reconnect",
        "raw_value",
        "wrong_field",
        "no_time",
        "reordered",
        "old_report",
        "late_report",
        "bad_ack",
        "bad_ack_close",
        "skipped_rotation",
        "long_rotation",
        "short_rotation",
        "untyped_rotation",
        "late_processing",
        "read_before_report",
        "no_reply_time",
        "early_reply",
        "late_reply",
        "missing_close",
        "bad_close",
        "future_close",
        "expired",
        "bad_value",
    ],
)
def test_only_independent_timed_feedback_can_advance_the_plan(field, fault):
    plan, state = _before(field)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    proof = evidence["readback"]
    start = proof.trigger
    alterations = {
        "other_connection": dict(trigger=replace(start, connection="other")),
        "other_attempt": dict(trigger=replace(start, ns=start.ns - 1)),
        "wrong_field": dict(field="cooling" if field == "mode" else "mode"),
        "old_report": dict(converged_ns=proof.ack_closed_ns),
        "bad_ack": dict(ack_ns=start.ns),
        "bad_ack_close": dict(ack_closed_ns=proof.ack_ns + 1),
        "skipped_rotation": dict(intermediate_ns=()),
        "long_rotation": dict(intermediate_ns=(start.ns + 5_050_000_001,)),
        "short_rotation": dict(intermediate_ns=(start.ns + 4_749_999_999,)),
        "untyped_rotation": dict(intermediate_ns=(True,)),
        "read_before_report": dict(converged_ns=proof.read_start_ns),
        "no_reply_time": dict(direct_ns=None),
        "early_reply": dict(direct_ns=proof.read_start_ns),
        "late_reply": dict(direct_ns=proof.read_start_ns + 60_000_000),
        "missing_close": dict(closed_ns=None),
        "bad_close": dict(closed_ns=proof.direct_ns + 1),
        "bad_value": dict(value=3 if field == "mode" else 1),
    }
    when = evidence["received"]
    faults = {
        "raw_value": dict(readback=step.value),
        "reconnect": dict(received=replace(when, connection="other")),
        "no_time": dict(received=None),
        "reordered": dict(received=start),
        "future_close": dict(received=replace(when, ns=proof.closed_ns - 1)),
        "expired": dict(received=replace(when, ns=proof.direct_ns + 30_000_000_000)),
        "late_processing": dict(received=replace(when, ns=start.ns + 50_000_000_001)),
        "late_report": _late_read(proof, 22_000_000_001, 39_280_000_000),
    }
    if fault in alterations:
        change = dict(readback=replace(proof, **alterations[fault]))
    else:
        change = faults[fault]
    plan.confirm_step(step, **(evidence | change))
    plan.confirm_step(step, **evidence)
    assert plan.begin_step(evidence["observed"], ALL) is None
    assert plan.result() == {
        "confirmed": list(ORDER[: ORDER.index(field)]),
        "uncertain": [field],
        "unsent": list(ORDER[ORDER.index(field) + 1 :]),
        "reason": "missing",
    }


def _late_read(proof, report, end):
    close = proof.trigger.ns + end
    rotations = round((end - 80_000_000) / 4_900_000_000)
    starts = tuple(
        proof.trigger.ns + (end - 80_000_000) * i // rotations
        for i in range(1, rotations)
    )
    return dict(
        readback=replace(
            proof,
            converged_ns=proof.trigger.ns + report,
            intermediate_ns=starts,
            read_start_ns=close - 80_000_000,
            direct_ns=close - 55_000_000,
            closed_ns=close,
        ),
        received=replace(proof.trigger, ns=close),
    )


@pytest.mark.parametrize(
    ("convergence", "end", "accepted"),
    [
        # A late direct read can be fresh. The full cyclic context must
        # already have converged and all intervening cycles must qualify.
        (4_800_000_000, 44_180_000_000, True),
        (22_000_000_000, 50_000_000_000, True),
        (22_000_000_001, 50_000_000_000, False),
        (4_800_000_000, 50_000_000_001, False),
    ],
)
def test_report_and_direct_response_have_separate_deadlines(convergence, end, accepted):
    plan, state = _before("mode")
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    updated = evidence | _late_read(evidence["readback"], convergence, end)
    updated["panel"] = witness(updated["observed"], updated["received"])
    plan.confirm_step(step, **updated)
    assert ("mode" in plan.result()["confirmed"]) is accepted
    assert (plan.begin_step(evidence["observed"], ALL) is not None) is accepted


@pytest.mark.parametrize("field", ["mode", "cooling"])
@pytest.mark.parametrize(
    "fault",
    ["new_connection", "reversed", "equal", "same_rotation", "expired", "last_valid"],
)
def test_handover_uses_the_previous_reply_time_not_processing_time(field, fault):
    previous = ORDER[ORDER.index(field) - 1]
    plan, state = _before(previous)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    proof = evidence["readback"]
    # Even after a mode confirmation, the PTC proof expires first.
    first = TRIGGER.ns + 5_022_000_000
    last = replace(evidence["received"], ns=proof.closed_ns + 10_000_000)
    plan.confirm_step(step, **(evidence | dict(received=last)))
    state = evidence["observed"]
    step = plan.begin_step(state, ALL)
    assert step.field == field
    when = {
        "new_connection": PanelInstant("new", stamp(plan).ns),
        "same_rotation": replace(last, ns=last.ns + 1),
        "reversed": replace(last, ns=last.ns - 1),
        "equal": last,
        "expired": replace(last, ns=first + 30_000_000_000),
        "last_valid": replace(last, ns=first + 29_999_999_999),
    }[fault]
    valid = fault == "last_valid"
    # Observe the intervening rotations right up to the expiry boundary.
    skipped = ()
    if fault in ("last_valid", "expired"):
        start = proof.control_start_ns if previous == "ptc" else proof.read_start_ns
        skipped = tuple(
            replace(TRIGGER, ns=t)
            for t in range(start + 5_000_000_000, first + 29_000_000_000, 5_000_000_000)
        )
    assert (
        plan.mark_attempted(
            step,
            state,
            ALL,
            trigger=when,
            panel=witness(state, when),
            intervening=skipped,
        )
        is valid
    )
    assert not plan.mark_attempted(step, state, ALL, trigger=stamp(plan))
    assert plan.result()["uncertain"] == ([field] if valid else [])
    assert plan.result()["confirmed"] == list(ORDER[: ORDER.index(field)])
    if not valid:
        assert plan.result()["unsent"] == list(ORDER[ORDER.index(field) :])
        assert plan.reason == "missing"
