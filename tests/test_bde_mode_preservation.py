"""Independent, synthetic panel observations. No device or qualified order."""

from dataclasses import replace
from itertools import permutations, product

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    PanelInstant,
    PanelSettings,
    plan_change,
)
from custom_components.proxon_hesp.hesp.decoder import MODES
from tests.test_bde_mode_change import (
    ALL,
    BOTH,
    ORDER,
    PROOF,
    START,
    attempt,
    stamp,
    witness,
)
from tests.test_bde_mode_timing import _before, _result


def _adjust(panel, key, **attrs):
    return replace(panel, **{key: replace(getattr(panel, key), **attrs)})


def _reserved():
    plan = plan_change(START, BOTH, ALL, verified=PROOF)
    step = plan.begin_step(START, ALL)
    return plan, step


@pytest.mark.parametrize("key", ORDER)
@pytest.mark.parametrize(
    "fault",
    [
        "absent",
        "wrong_source",
        "bad_type",
        "invalid_value",
        "reconnect",
        "future",
        "same_time",
        "expired",
        "just_valid",
    ],
)
def test_each_initial_setting_has_an_independent_clock_and_source(key, fault):
    plan, step = _reserved()
    start = PanelInstant("one", 40_000_000_000)
    panel = witness(START, start)
    data = {
        "absent": {"at": None},
        "wrong_source": {
            "source": {"ptc": "ptc_wohnen", "cooling": "022C", "mode": "requested"}[key]
        },
        "bad_type": {"value": "0" if key == "mode" else int(getattr(START, key))},
        "invalid_value": {"value": None},
        "reconnect": {"at": replace(start, connection="old", ns=start.ns - 1)},
        "future": {"at": replace(start, ns=start.ns + 1)},
        "same_time": {"at": start},
        "expired": {"at": replace(start, ns=start.ns - 30_000_000_000)},
        "just_valid": {"at": replace(start, ns=start.ns - 29_999_999_999)},
    }[fault]
    valid = fault == "just_valid"
    assert (
        plan.mark_attempted(
            step, START, ALL, trigger=start, panel=_adjust(panel, key, **data)
        )
        is valid
    )
    assert not plan.mark_attempted(step, START, ALL, trigger=start, panel=panel)
    if not valid:
        assert plan.result() == dict(
            confirmed=[], uncertain=[], unsent=list(ORDER), reason="missing"
        )


def test_undated_settings_are_not_independent_observations():
    for bad in (None, START, START.menu_choices()):
        plan, step = _reserved()
        assert not plan.mark_attempted(step, START, ALL, trigger=stamp(plan), panel=bad)
        assert plan.reason == "missing" and plan.result()["unsent"] == list(ORDER)


@pytest.mark.parametrize("source,target", permutations(MODES.values(), 2))
def test_omitted_switch_never_inherits_a_baseline_observation(source, target):
    # Even a qualified mode direction plus matching readback cannot
    # demonstrate preservation of an absent menu choice.
    for ptc, cooling, omitted in product(
        (False, True), (False, True), ("ptc", "cooling")
    ):
        start = PanelSettings(source, ptc, cooling)
        end = replace(start, mode=target)
        rights = frozenset({"mode"})
        case = ModeCase(start, end, rights)
        plan = plan_change(start, {"mode": target}, rights, verified={case: ("mode",)})
        old = witness(start, stamp(plan))
        step = attempt(plan, start, rights)
        evidence = _result(plan, step, start)
        panel = replace(evidence["panel"], **{omitted: getattr(old, omitted)})
        plan.confirm_step(step, **(evidence | dict(panel=panel, rights=rights)))
        assert plan.result() == dict(
            confirmed=[], uncertain=["mode"], unsent=[], reason="missing"
        )
        plan.confirm_step(step, **evidence)
        assert not plan.complete


@pytest.mark.parametrize("field", ORDER)
@pytest.mark.parametrize("key", ORDER)
@pytest.mark.parametrize(
    "fault",
    [
        "no_snapshot",
        "reserved_at",
        "before_effect",
        "at_effect",
        "after_effect",
        "future",
        "mixed",
        "withdrawn",
        "missing_field",
        "opposite",
    ],
)
def test_post_change_witnesses_are_fresh_including_previous_and_later_steps(
    field, key, fault
):
    plan, state = _before(field)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    proof = evidence["readback"]
    at = evidence["received"]
    bound = proof.control_ns if field == "ptc" else proof.converged_ns
    panel = evidence["panel"]
    other = "off" if key == "mode" else not getattr(evidence["observed"], key)
    broken = {
        "no_snapshot": None,
        "reserved_at": _adjust(panel, key, at=proof.trigger),
        "before_effect": _adjust(panel, key, at=replace(at, ns=bound - 1)),
        "at_effect": _adjust(panel, key, at=replace(at, ns=bound)),
        "after_effect": _adjust(panel, key, at=replace(at, ns=bound + 1)),
        "future": _adjust(panel, key, at=replace(at, ns=at.ns + 1)),
        "mixed": _adjust(panel, key, at=replace(at, connection="elsewhere")),
        "withdrawn": _adjust(panel, key, source="requested"),
        "missing_field": replace(panel, **{key: None}),
        "opposite": _adjust(panel, key, value=other),
    }[fault]
    plan.confirm_step(step, **(evidence | {"panel": broken}))
    index = ORDER.index(field)
    if fault == "after_effect":
        assert plan.result()["confirmed"] == list(ORDER[: index + 1])
        return
    assert plan.result() == dict(
        confirmed=list(ORDER[:index]),
        uncertain=[field],
        unsent=list(ORDER[index + 1 :]),
        reason="panel_change" if fault == "opposite" else "missing",
    )
    if fault == "opposite":
        assert plan.observed == replace(evidence["observed"], **{key: other})
    plan.confirm_step(step, **evidence)
    assert plan.begin_step(evidence["observed"], ALL) is None
    assert not plan.complete


def test_incomplete_display_cannot_hide_a_contradictory_stored_choice():
    plan, step = _reserved()
    now = stamp(plan)
    panel = witness(replace(START, ptc=False), now)
    assert not plan.mark_attempted(
        step, START, ALL, trigger=now, panel=replace(panel, cooling=None)
    )
    assert plan.observed == PanelSettings(START.mode, False, None)
    assert plan.reason == "panel_change" and plan.result()["unsent"] == list(ORDER)


@pytest.mark.parametrize("field", ORDER)
@pytest.mark.parametrize("lost", ["current", "option", "rights"])
def test_fresh_panel_change_has_priority_at_dispatch(field, lost):
    plan, state = _before(field)
    step = plan.begin_step(state, ALL)
    when = stamp(plan)
    # Even a manual change to the requested value cancels the reservation.
    actual = replace(state, **{field: step.value})
    current = {
        "current": None,
        "option": replace(state, cooling=None),
        "rights": state,
    }[lost]
    rights = ALL - {field} if lost == "rights" else ALL
    assert not plan.mark_attempted(
        step, current, rights, trigger=when, panel=witness(actual, when)
    )
    assert not plan.mark_attempted(
        step, state, ALL, trigger=when, panel=witness(state, when)
    )
    assert plan.begin_step(actual, ALL) is None
    assert plan.observed == actual
    split = ORDER.index(field)
    assert plan.result() == dict(
        confirmed=list(ORDER[:split]),
        uncertain=[],
        unsent=list(ORDER[split:]),
        reason="panel_change",
    )


@pytest.mark.parametrize(
    "fault",
    ["no_trigger", "reconnect", "same_rotation", "expired", "foreign", "old", "future"],
)
def test_invalid_dispatch_evidence_cannot_imply_a_manual_change(fault):
    plan, _ = _before("ptc")
    first = attempt(plan, START, ALL)
    result = _result(plan, first, START)
    plan.confirm_step(first, **result)
    last = result["received"]
    state = result["observed"]
    step = plan.begin_step(state, ALL)
    when = stamp(plan)
    trigger = {
        "no_trigger": None,
        "reconnect": replace(when, connection="new"),
        "same_rotation": replace(last, ns=last.ns + 1),
        "expired": replace(when, ns=when.ns + 30_000_000_000),
    }.get(fault, when)
    panel = witness(replace(state, mode="comfort"), trigger or when)
    if fault in {"foreign", "old", "future"}:
        at = {
            "foreign": replace(panel.mode.at, connection="old"),
            "old": replace(last, ns=result["panel"].mode.at.ns - 1),
            "future": replace(when, ns=when.ns + 1),
        }[fault]
        panel = _adjust(panel, "mode", at=at)
    assert not plan.mark_attempted(step, None, ALL, trigger=trigger, panel=panel)
    assert not plan.mark_attempted(
        step, state, ALL, trigger=when, panel=witness(state, when)
    )
    assert plan.observed is None
    assert plan.result() == dict(
        confirmed=["ptc"], uncertain=[], unsent=["mode", "cooling"], reason="missing"
    )


@pytest.mark.parametrize("stale", [False, True])
def test_panel_cannot_supply_missing_dispatch_feedback(stale):
    plan, step = _reserved()
    now = PanelInstant("one", 40_000_000_000)
    panel = witness(START, now)
    if stale:
        panel = _adjust(panel, "ptc", value=False, at=replace(now, ns=10_000_000_000))
    assert not plan.mark_attempted(step, None, ALL, trigger=now, panel=panel)
    assert plan.observed is None
    assert plan.result() == dict(
        confirmed=[], uncertain=[], unsent=list(ORDER), reason="missing"
    )


@pytest.mark.parametrize("lost", ["observed", "acknowledged", "readback"])
@pytest.mark.parametrize("changed", ["ptc", "mode", "cooling"])
def test_current_intervention_survives_a_missing_result(lost, changed):
    plan, state = _before(changed)
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    other = "cooling" if changed != "cooling" else "ptc"
    actual = replace(evidence["observed"], **{other: not getattr(state, other)})
    evidence["panel"] = witness(actual, evidence["received"])
    evidence[lost] = False if lost == "acknowledged" else None
    plan.confirm_step(step, **evidence)
    assert plan.observed == actual
    assert plan.reason == "panel_change"
    assert plan.result()["uncertain"] == [changed]
    assert plan.begin_step(actual, ALL) is None


@pytest.mark.parametrize("saw_target", [False, True])
def test_old_choice_after_lost_ack_might_be_lag_or_an_actual_undo(saw_target):
    plan, state = _before("mode")
    step = attempt(plan, state, ALL)
    evidence = _result(plan, step, state)
    if saw_target:
        plan.observe(evidence["observed"], ALL)
    evidence.update(
        acknowledged=False, observed=None, panel=witness(state, evidence["received"])
    )
    plan.confirm_step(step, **evidence)
    assert plan.reason == ("panel_change" if saw_target else "missing")
    assert plan.result()["uncertain"] == ["mode"]


@pytest.mark.parametrize("key", ORDER)
@pytest.mark.parametrize("rollback", [True, False])
def test_next_dispatch_allows_same_witness_but_no_rollback(key, rollback):
    plan, _ = _before("ptc")
    step = attempt(plan, START, ALL)
    result = _result(plan, step, START)
    plan.confirm_step(step, **result)
    current = result["observed"]
    next_step = plan.begin_step(current, ALL)
    when = stamp(plan)
    # Keep the prior readings. The next step needs its own simulated window.
    previous = replace(result["panel"], window_at=when)
    at = getattr(previous, key).at
    panel = _adjust(previous, key, at=replace(at, ns=at.ns - int(rollback)))
    assert (
        plan.mark_attempted(next_step, current, ALL, trigger=when, panel=panel)
        is not rollback
    )
    if rollback:
        assert plan.result() == dict(
            confirmed=["ptc"],
            uncertain=[],
            unsent=["mode", "cooling"],
            reason="missing",
        )
