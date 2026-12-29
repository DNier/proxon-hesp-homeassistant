"""Connect the offline PTC exchange review to the mode planner, without I/O."""

from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    PanelInstant,
    PanelSettings,
    PtcBaseline,
    plan_change,
)
from custom_components.proxon_hesp.hesp.bde_ptc import (
    review_ptc_baseline,
    review_ptc_change,
    review_ptc_readback,
)
from tests.test_bde_mode_change import witness
from tests.test_bde_ptc import trial as trial

RIGHTS = frozenset({"ptc", "mode"})


def _plan(requested, *, combined=True):
    # Hypothetical order only. The real HA qualification table stays empty.
    before = PanelSettings("comfort", not requested, True)
    desired = {"ptc": requested}
    if combined:
        desired["mode"] = "eco_winter"
    case = ModeCase(before, replace(before, **desired), frozenset(desired))
    plan = plan_change(before, desired, RIGHTS, verified={case: tuple(desired)})
    step = plan.begin_step(before, RIGHTS)
    assert step == ("ptc", requested)
    return plan, step


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize("combined", [False, True])
def test_valid_pair_permits_only_one_step(trial, requested, combined):
    trace = trial[3:] if requested else trial[:5]
    plan, step = _plan(requested, combined=combined)
    trigger = PanelInstant("one", trace[2].frames[0][0])
    baseline = review_ptc_baseline(
        trace[:2], connection=trigger.connection, trigger=trace[2].frames[0]
    )
    assert baseline == PtcBaseline(
        "stored_ptc",
        not requested,
        PanelInstant("one", trace[0].frames[1][0]),
        trigger,
        "comfort",
        True,
    )
    # Only the independent display and cooling observations are synthetic.
    panel = replace(witness(plan.observed, trigger), ptc=baseline)
    if combined:
        # A measured pair does not establish a faster final confirmation.
        assert not plan.mark_attempted(
            step, plan.observed, RIGHTS, trigger=trigger, panel=panel
        )
        assert plan.result() == {
            "confirmed": [],
            "uncertain": [],
            "unsent": ["ptc", "mode"],
            "reason": "ptc_follow_up",
        }
        return
    assert plan.mark_attempted(
        step,
        plan.observed,
        RIGHTS,
        trigger=trigger,
        panel=panel,
    )
    receipt = review_ptc_readback(trace, requested=requested)
    assert receipt.trigger == trigger
    assert receipt.primary_ns == trace[3].frames[1][0]
    assert receipt.control_ns == trace[4].frames[1][0]
    # The complete panel state here is synthetic, not derived from 022C.
    state = PanelSettings("comfort", requested, True)
    when = PanelInstant("one", trace[4].frames[-1][0])
    plan.confirm_step(
        step,
        field="ptc",
        acknowledged=True,
        readback=receipt,
        observed=state,
        rights=RIGHTS,
        received=when,
        panel=witness(state, when),
    )
    assert plan.result() == {
        "confirmed": ["ptc"],
        "uncertain": [],
        "unsent": [],
        "reason": None,
    }
    assert plan.complete


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize("fault", ["absent", "disagree", "panel_change", "no_cooling"])
def test_ptc_preflight_aborts_before_attempt(trial, requested, fault):
    trace = trial[3:] if requested else trial[:5]
    plan, step = _plan(requested)
    # A complete fresh pair showing the requested value already means
    # someone else changed it after this operation had been reserved.
    if fault == "panel_change":
        trace = trial[:5] if requested else trial[3:]
    start = trace[2].frames[0]
    trigger = PanelInstant("one", start[0])
    pair = trace[:2]
    if fault == "absent":
        pair = pair[:1]
    elif fault == "disagree":
        primary, control = pair
        frames = list(control.frames)
        other = trial[1] if requested else trial[4]
        frames[1] = (frames[1][0], other.frames[1][1])
        pair = (primary, control._replace(frames=tuple(frames)))
    baseline = review_ptc_baseline(pair, connection=trigger.connection, trigger=start)
    assert (baseline is None) is (fault in {"absent", "disagree"})
    panel = replace(witness(plan.observed, trigger), ptc=baseline)
    if fault == "no_cooling":
        panel = replace(panel, cooling=None)
    assert not plan.mark_attempted(
        step, plan.observed, RIGHTS, trigger=trigger, panel=panel
    )
    assert plan.result() == {
        "confirmed": [],
        "uncertain": [],
        "unsent": ["ptc", "mode"],
        "reason": "panel_change" if fault == "panel_change" else "missing",
    }
    assert plan.begin_step(plan.observed, RIGHTS) is None


def test_no_set_trigger_no_attempt():
    plan, step = _plan(False)
    assert not plan.mark_attempted(step, plan.observed, RIGHTS)
    assert plan.result() == {
        "confirmed": [],
        "uncertain": [],
        "unsent": ["ptc", "mode"],
        "reason": "missing",
    }


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize(
    "fault", ["wrong_mode", "cooling_no", "one_ns_late", "next_rotation"]
)
def test_reviewed_pair_cannot_travel_to_another_context(trial, requested, fault):
    trace = trial[3:] if requested else trial[:5]
    start = trace[2].frames[0]
    original = PanelInstant("one", start[0])
    reading = review_ptc_baseline(trace[:2], connection="one", trigger=start)
    assert reading is not None
    before = PanelSettings(
        "eco_winter" if fault == "wrong_mode" else "comfort",
        not requested,
        fault != "cooling_no",
    )
    delay = {"one_ns_late": 1, "next_rotation": 4_900_000_000}.get(fault, 0)
    checked = replace(original, ns=original.ns + delay)
    after = replace(before, ptc=requested)
    case = ModeCase(before, after, frozenset({"ptc"}))
    plan = plan_change(before, {"ptc": requested}, RIGHTS, verified={case: ("ptc",)})
    step = plan.begin_step(before, RIGHTS)
    panel = replace(witness(before, checked), ptc=reading)
    assert not plan.mark_attempted(step, before, RIGHTS, trigger=checked, panel=panel)
    assert plan.result() == {
        "confirmed": [],
        "uncertain": [],
        "unsent": ["ptc"],
        "reason": "missing",
    }
    assert plan.begin_step(before, RIGHTS) is None


@pytest.mark.parametrize(
    "fault",
    [
        "other_connection",
        "other_trigger",
        "reconnect",
        "premature",
        "expired",
        "untimed",
        "ack_only",
        "lost_ack",
        "conflict",
        "reordered",
        "too_early",
        "too_late",
        "short_cycle",
        "other_mode",
        "cooling_mismatch",
        "cooling_unknown",
        "panel_changed",
        "permission_revoked",
    ],
)
def test_unconfirmed_stops_the_plan_even_after_a_late_good_reply(trial, fault):
    trace = trial[:5]
    plan, step = _plan(False)
    stamp = PanelInstant("one", trace[2].frames[0][0])
    assert plan.mark_attempted(
        step, plan.observed, RIGHTS, trigger=stamp, panel=witness(plan.observed, stamp)
    )
    receipt = review_ptc_readback(trace, requested=False)
    when = PanelInstant("one", receipt.closed_ns)
    state = PanelSettings("comfort", False, True)
    evidence = dict(
        field="ptc",
        acknowledged=True,
        readback=receipt,
        observed=state,
        rights=RIGHTS,
        received=when,
        panel=witness(state, when),
    )
    change = {
        "other_connection": dict(
            readback=replace(receipt, trigger=PanelInstant("two", stamp.ns))
        ),
        "other_trigger": dict(
            readback=replace(receipt, trigger=replace(stamp, ns=stamp.ns - 1))
        ),
        "reconnect": dict(received=PanelInstant("two", when.ns)),
        "premature": dict(received=replace(when, ns=when.ns - 1)),
        "expired": dict(received=replace(when, ns=receipt.primary_ns + 30_000_000_000)),
        "untimed": dict(received=None),
        "ack_only": dict(readback=review_ptc_readback(trace[:3], requested=False)),
        "lost_ack": dict(acknowledged=False),
        "conflict": dict(readback=replace(receipt, control=True)),
        "reordered": dict(readback=replace(receipt, control_ns=receipt.primary_ns)),
        "too_early": dict(readback=replace(receipt, primary_ns=stamp.ns + 1)),
        "too_late": dict(readback=replace(receipt, control_ns=receipt.closed_ns - 1)),
        "short_cycle": dict(
            readback=replace(receipt, closed_ns=receipt.control_ns + 1)
        ),
        "other_mode": dict(readback=replace(receipt, mode="eco_winter")),
        "cooling_mismatch": dict(readback=replace(receipt, cooling_report=False)),
        "cooling_unknown": dict(observed=review_ptc_change(trace, requested=False)),
        "panel_changed": dict(observed=replace(state, cooling=False)),
        "permission_revoked": dict(rights={"ptc"}),
    }[fault]
    plan.confirm_step(step, **(evidence | change))
    plan.confirm_step(step, **evidence)
    assert plan.begin_step(state, RIGHTS) is None
    assert plan.result() == {
        "confirmed": [],
        "uncertain": ["ptc"],
        "unsent": ["mode"],
        "reason": {
            "panel_changed": "panel_change",
            "permission_revoked": "permission",
        }.get(fault, "missing"),
    }


@pytest.mark.parametrize(
    ("name", "at"), [("", 1), (None, 1), ("one", True), ("one", -1), ("one", 1.0)]
)
def test_invalid_timestamp(name, at):
    with pytest.raises(ValueError):
        PanelInstant(name, at)
