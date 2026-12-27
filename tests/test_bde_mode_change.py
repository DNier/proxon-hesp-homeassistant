"""Exercise mode logic with invented proof cases. None qualifies the real P2."""

from dataclasses import replace
from itertools import permutations, product

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    ModeRejected,
    PanelSettings,
    plan_change,
)
from custom_components.proxon_hesp.hesp.decoder import MODES

ALL = frozenset({"mode", "ptc", "cooling"})
START = PanelSettings("comfort", True, False)
SUMMER = PanelSettings("eco_summer", False, True)
BOTH = {"mode": "eco_summer", "ptc": False, "cooling": True}
ORDER = ("ptc", "mode", "cooling")
PROOF = {ModeCase(START, SUMMER, ALL): ORDER}


def attempt(action, current, rights):
    step = action.begin_step(current, rights)
    assert step is not None
    assert action.mark_attempted(step, current, rights)
    return step


def confirm(action, step, state):
    key, value = step
    action.confirm_step(
        step, field=key, acknowledged=True, readback=value, observed=state
    )


def test_every_mode_direction_and_both_preserved_bits_require_exact_proof():
    assert set(MODES.values()) == {
        "off",
        "comfort",
        "eco_summer",
        "eco_winter",
        "stove",
    }
    for source, target in permutations(MODES.values(), 2):
        for ptc, cooling in product((False, True), repeat=2):
            start = PanelSettings(source, ptc, cooling)
            end = replace(start, mode=target)
            data = {"mode": target}
            rights = frozenset(data)
            proof = {ModeCase(start, end, rights): ("mode",)}
            for wrong in (
                replace(start, ptc=not ptc),
                replace(start, cooling=not cooling),
            ):
                with pytest.raises(ModeRejected) as error:
                    plan_change(wrong, data, rights, verified=proof)
                assert error.value.reason == "preservation"
                assert error.value.fields == ("ptc", "cooling")
            with pytest.raises(ModeRejected):
                plan_change(end, {"mode": source}, rights, verified=proof)
            action = plan_change(start, data, rights, verified=proof)
            step = attempt(action, start, rights)
            assert step == ("mode", target)
            assert action.begin_step(start, rights) is None
            confirm(action, step, end)
            assert action.complete
            assert action.observed == end
            assert action.begin_step(end, rights) is None
            assert action.result() == {
                "confirmed": ["mode"],
                "uncertain": [],
                "unsent": [],
                "reason": None,
            }


@pytest.mark.parametrize("key", ("ptc", "cooling"))
@pytest.mark.parametrize("value", (True, False))
def test_switch_alone_needs_its_own_right_and_its_own_evidence(key, value):
    data = {key: value}
    start = replace(START, **{key: not value})
    end = replace(start, **data)
    proof = {ModeCase(start, end, frozenset(data)): (key,)}
    with pytest.raises(ModeRejected) as error:
        plan_change(start, data, ALL - {key}, verified=proof)
    assert error.value.fields == (key,)
    assert error.value.reason == "permission"
    with pytest.raises(ModeRejected, match="unverified"):
        plan_change(start, data, ALL, verified=PROOF)
    action = plan_change(start, data, {key}, verified=proof)
    step = attempt(action, start, {key})
    assert step == (key, value)
    confirm(action, step, end)
    assert action.observed.mode == START.mode
    assert action.complete


def test_explicit_cooling_in_eco_summer_does_not_authorize_ptc_or_relax_other_checks():
    requested = {"mode": "eco_summer", "cooling": True}
    end = replace(START, **requested)
    proof = {ModeCase(START, end, frozenset(requested)): ("mode", "cooling")}
    with pytest.raises(ModeRejected) as error:
        plan_change(START, requested, ALL, verified=PROOF)
    assert error.value.fields == ("ptc",)
    with pytest.raises(ModeRejected) as error:
        plan_change(START, requested, {"mode"}, verified=proof)
    assert error.value.fields == ("cooling",)
    action = plan_change(START, requested, {"mode", "cooling"}, verified=proof)
    mid = replace(START, mode="eco_summer")
    confirm(action, attempt(action, START, ALL), mid)
    confirm(action, attempt(action, mid, ALL), end)
    assert action.complete and action.observed.ptc is True
    assert action.result()["confirmed"] == ["mode", "cooling"]


@pytest.mark.parametrize("unknown", ["ptc", "cooling"])
def test_unknown_is_never_an_off_value_even_with_explicit_choices(unknown):
    start = replace(START, **{unknown: None})
    with pytest.raises(ModeRejected) as error:
        plan_change(start, BOTH, ALL, verified=PROOF)
    assert error.value.reason == "unknown_permissions"
    assert error.value.fields == (unknown,)


def test_same_value_requires_no_evidence_but_still_checks_authority():
    current = PanelSettings("comfort")
    action = plan_change(current, {"mode": "comfort"}, {"mode"}, verified={})
    assert action.complete and action.begin_step(current, ALL) is None
    with pytest.raises(ModeRejected, match="permission"):
        plan_change(START, {"ptc": True}, {"mode"}, verified={})
    with pytest.raises(ModeRejected, match="permission"):
        plan_change(START, {"mode": "eco_winter"}, "mode", verified={})


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"mode": "winter"},
        {"mode": 2},
        {"mode": None},
        {"ptc": 1},
        {"cooling": 0},
        {"ptc": None},
        {"cooling": "false"},
        {"ptc_wohnen": True},
        {"mode": "comfort", "extra": False},
    ],
)
def test_invalid_input_never_becomes_a_qualified_request(data):
    with pytest.raises(ModeRejected, match="invalid"):
        plan_change(START, data, ALL, verified=PROOF)


@pytest.mark.parametrize(
    "order", [(), ("mode", "mode"), ("mode", "ptc"), ("cooling",), ("mode", None)]
)
def test_bad_proof_cannot_inject_or_drop_an_action(order):
    end = replace(START, mode="eco_winter")
    proof = {ModeCase(START, end, frozenset({"mode"})): order}
    with pytest.raises(ModeRejected, match="invalid_order"):
        plan_change(START, {"mode": end.mode}, ALL, verified=proof)


def test_full_order_and_recheck_of_permission_for_later_steps():
    for key in ALL:
        with pytest.raises(ModeRejected, match="permission"):
            plan_change(START, BOTH, ALL - {key}, verified=PROOF)
    working = plan_change(START, BOTH, ALL, verified=PROOF)
    state = START
    for key in ORDER:
        step = attempt(working, state, ALL)
        assert step == (key, BOTH[key])
        state = replace(state, **{key: BOTH[key]})
        confirm(working, step, state)
    assert working.complete and working.observed == SUMMER
    assert working.result()["confirmed"] == list(ORDER)
    # Revocation before the second step must prevent even the mode change.
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    mid = replace(START, ptc=False)
    confirm(action, attempt(action, START, ALL), mid)
    assert action.begin_step(mid, ALL - {"cooling"}) is None
    assert action.begin_step(mid, ALL) is None
    assert action.result() == {
        "confirmed": ["ptc"],
        "uncertain": [],
        "unsent": ["mode", "cooling"],
        "reason": "permission",
    }


def test_panel_intervention_between_steps_cancels_the_remainder():
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    mid = replace(START, ptc=False)
    confirm(action, attempt(action, START, ALL), mid)
    manual = replace(mid, mode="stove")
    assert action.begin_step(manual, ALL) is None
    assert action.observed == manual
    assert action.result() == {
        "confirmed": ["ptc"],
        "uncertain": [],
        "unsent": ["mode", "cooling"],
        "reason": "panel_change",
    }
    assert action.begin_step(mid, ALL) is None


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ({"acknowledged": False}, "missing"),
        ({"readback": None}, "missing"),
        ({"observed": None}, "missing"),
        ({"readback": "comfort"}, "panel_change"),
        ({"field": "ptc"}, "wrong_readback"),
        ({"observed": replace(SUMMER, ptc=True)}, "panel_change"),
    ],
)
def test_failure_mid_sequence_preserves_confirmations_and_never_resumes(fault, reason):
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    mid = replace(START, ptc=False)
    confirm(action, attempt(action, START, ALL), mid)
    step = attempt(action, mid, ALL)
    expected = replace(mid, mode="eco_summer")
    response = dict(
        field="mode", acknowledged=True, readback=expected.mode, observed=expected
    )
    action.confirm_step(step, **(response | fault))
    assert action.observed == fault.get("observed", expected)
    confirm(action, step, expected)
    assert action.begin_step(expected, ALL) is None
    assert not action.complete
    assert action.result() == {
        "confirmed": ["ptc"],
        "uncertain": ["mode"],
        "unsent": ["cooling"],
        "reason": reason,
    }


def test_permission_readback_cannot_use_an_integer_or_a_different_switch():
    for field, readback in [("ptc", 0), ("cooling", False)]:
        action = plan_change(START, BOTH, ALL, verified=PROOF)
        step = attempt(action, START, ALL)
        action.confirm_step(
            step,
            field=field,
            acknowledged=True,
            readback=readback,
            observed=replace(START, ptc=False),
        )
        assert not action.complete
        assert action.result()["uncertain"] == ["ptc"]


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("other_setting", "panel_change"),
        ("undo", "panel_change"),
        ("revoked", "permission"),
        ("stale", "missing"),
    ],
)
def test_intervention_during_pending_step_latches_before_late_echo(failure, reason):
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    step = attempt(action, START, ALL)
    mid = replace(START, ptc=False)
    action.observe(START, ALL)
    assert action.reason is None
    action.observe(mid, ALL)
    assert action.result()["confirmed"] == []
    assert action.result()["uncertain"] == ["ptc"]
    actual = {
        "other_setting": replace(mid, mode="stove"),
        "undo": START,
        "revoked": mid,
        "stale": None,
    }[failure]
    rights = ALL - {"cooling"} if failure == "revoked" else ALL
    action.observe(actual, rights)
    action.observe(mid, ALL)
    confirm(action, step, mid)
    assert action.observed == actual
    assert action.begin_step(mid, ALL) is None
    assert action.result() == {
        "confirmed": [],
        "uncertain": ["ptc"],
        "unsent": ["mode", "cooling"],
        "reason": reason,
    }


def test_interrupted_attempt_stays_uncertain_even_with_late_success():
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    step = attempt(action, START, ALL)
    action.abort("disconnect", None)
    confirm(action, step, replace(START, ptc=False))
    assert action.observed is None
    assert action.begin_step(START, ALL) is None
    assert action.result() == {
        "confirmed": [],
        "uncertain": ["ptc"],
        "unsent": ["mode", "cooling"],
        "reason": "disconnect",
    }


@pytest.mark.parametrize("unknown", ["ptc", "cooling"])
@pytest.mark.parametrize("phase", ["dispatch", "echo", "confirmation"])
def test_missing_permission_feedback_is_not_a_panel_change(unknown, phase):
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    mid = replace(START, ptc=False)
    confirm(action, attempt(action, START, ALL), mid)
    target = replace(mid, mode="eco_summer")
    current = mid if phase == "dispatch" else target
    partial = replace(current, **{unknown: None})
    step = action.begin_step(mid, ALL)
    if phase == "dispatch":
        assert not action.mark_attempted(step, partial, ALL)
    else:
        assert action.mark_attempted(step, mid, ALL)
        if phase == "echo":
            action.observe(partial, ALL)
        else:
            confirm(action, step, partial)
    confirm(action, step, target)
    assert action.begin_step(target, ALL) is None
    assert action.observed == partial
    assert action.result() == {
        "confirmed": ["ptc"],
        "uncertain": [] if phase == "dispatch" else ["mode"],
        "unsent": ["mode", "cooling"] if phase == "dispatch" else ["cooling"],
        "reason": "missing",
    }


@pytest.mark.parametrize("during_echo", [True, False])
@pytest.mark.parametrize(
    "partial",
    [PanelSettings("stove", False, None), PanelSettings("comfort", None, True)],
)
def test_missing_permission_does_not_hide_panel_intervention(during_echo, partial):
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    step = attempt(action, START, ALL)
    if during_echo:
        action.observe(partial, ALL)
    else:
        confirm(action, step, partial)
    assert action.observed == partial
    assert action.reason == "panel_change"
    assert action.result()["uncertain"] == ["ptc"]


def test_interrupted_reservation_has_no_uncertain_step():
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    step = action.begin_step(START, ALL)
    assert step == ("ptc", False)
    assert action.begin_step(START, ALL) is None
    action.abort("disconnect", None)
    assert not action.mark_attempted(step, START, ALL)
    confirm(action, step, replace(START, ptc=False))
    assert action.result() == {
        "confirmed": [],
        "uncertain": [],
        "unsent": list(ORDER),
        "reason": "disconnect",
    }


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("same_target", "panel_change"),
        ("other_setting", "panel_change"),
        ("unknown", "missing"),
        ("revoked", "permission"),
        ("later_revoked", "permission"),
    ],
)
@pytest.mark.parametrize("during_wait", [False, True], ids=["at_dispatch", "transient"])
def test_reservation_rechecks_and_latches_before_set(failure, reason, during_wait):
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    mid = replace(START, ptc=False)
    confirm(action, attempt(action, START, ALL), mid)
    step = action.begin_step(mid, ALL)
    assert step == ("mode", "eco_summer")
    target = replace(mid, mode="eco_summer")
    current, rights = {
        "same_target": (target, ALL),
        "other_setting": (START, ALL),
        "unknown": (None, ALL),
        "revoked": (mid, ALL - {"mode"}),
        "later_revoked": (mid, ALL - {"cooling"}),
    }[failure]
    if during_wait:
        action.observe(current, rights)
        action.observe(mid, ALL)
    else:
        assert not action.mark_attempted(step, current, rights)
    assert not action.mark_attempted(step, mid, ALL)
    confirm(action, step, target)
    assert action.observed == current
    assert action.result() == {
        "confirmed": ["ptc"],
        "uncertain": [],
        "unsent": ["mode", "cooling"],
        "reason": reason,
    }


def test_confirmation_before_attempt_cannot_authorize_the_next_setting():
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    step = action.begin_step(START, ALL)
    mid = replace(START, ptc=False)
    confirm(action, step, mid)
    assert not action.mark_attempted(step, START, ALL)
    assert action.begin_step(mid, ALL) is None
    assert action.observed == mid
    assert action.result() == {
        "confirmed": [],
        "uncertain": [],
        "unsent": list(ORDER),
        "reason": "premature_confirmation",
    }


def test_only_the_current_reservation_can_dispatch_and_confirm_once():
    old = plan_change(START, BOTH, ALL, verified=PROOF)
    previous = attempt(old, START, ALL)
    old.abort("disconnect", None)
    action = plan_change(START, BOTH, ALL, verified=PROOF)
    step = action.begin_step(START, ALL)
    assert previous == step
    assert not action.mark_attempted(previous, START, ALL)
    assert action.result()["unsent"] == list(ORDER)
    assert action.mark_attempted(step, START, ALL)
    assert not action.mark_attempted(step, START, ALL)
    mid = replace(START, ptc=False)
    confirm(action, previous, mid)
    assert action.result()["uncertain"] == ["ptc"]
    confirm(action, step, mid)
    assert not action.mark_attempted(step, mid, ALL)
    next_step = action.begin_step(mid, ALL)
    confirm(action, step, mid)
    assert not action.mark_attempted(step, mid, ALL)
    assert action.mark_attempted(next_step, mid, ALL)
    assert action.result() == {
        "confirmed": ["ptc"],
        "uncertain": ["mode"],
        "unsent": ["cooling"],
        "reason": None,
    }
