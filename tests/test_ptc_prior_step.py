"""Simulated PTC handover after another setting. No live qualification."""

from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    PanelInstant,
    PanelSettings,
    SettingReadback,
    plan_change,
)
from custom_components.proxon_hesp.hesp.bde_ptc import review_ptc_panel
from tests.test_bde_mode_change import witness
from tests.test_bde_ptc import trial as trial
from tests.test_ptc_panel_trace import PERIOD, _sequence, _shift


def _plan(initial, request):
    rights = frozenset(request)
    case = ModeCase(initial, replace(initial, **request), rights)
    plan = plan_change(initial, request, rights, verified={case: tuple(request)})
    return plan, rights


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize(
    "first", [{"cooling": False}, {"mode": "eco_winter"}, {"mode": "stove"}]
)
def test_incompatible_ptc_context_stops_before_the_first_change(
    trial, requested, first
):
    items = _sequence(trial, requested)
    panel = review_ptc_panel(items[:4], connection="one", trigger=items[4].frames[0])
    assert panel.window_at == panel.ptc.trigger
    initial = PanelSettings("comfort", not requested, True)
    request = {**first, "ptc": requested}
    plan, rights = _plan(initial, request)
    step = plan.begin_step(initial, rights)
    assert step.field == next(iter(first))
    assert not plan.mark_attempted(
        step, initial, rights, trigger=panel.window_at, panel=panel
    )
    assert plan.result() == dict(
        confirmed=[], uncertain=[], unsent=list(request), reason="ptc_context"
    )
    assert plan.begin_step(initial, rights) is None


def _after_cooling(requested):
    # Synthetic permission change. The independent panel witnesses follow
    # convergence and precede the direct read, which occupies rotation 3.
    initial = PanelSettings("comfort", not requested, False)
    current = replace(initial, cooling=True)
    plan, rights = _plan(initial, {"cooling": True, "ptc": requested})
    step = plan.begin_step(initial, rights)
    trigger = PanelInstant("one", PERIOD)
    assert plan.mark_attempted(
        step, initial, rights, trigger=trigger, panel=witness(initial, trigger)
    )
    receipt = SettingReadback(
        trigger=trigger,
        field="cooling",
        value=True,
        ack_ns=PERIOD + 22_000_000,
        ack_closed_ns=PERIOD + 80_000_000,
        converged_ns=PERIOD + 4_800_000_000,
        intermediate_ns=(2 * PERIOD,),
        read_start_ns=3 * PERIOD,
        direct_ns=3 * PERIOD + 22_000_000,
        closed_ns=3 * PERIOD + 80_000_000,
    )
    plan.confirm_step(
        step,
        field="cooling",
        acknowledged=True,
        readback=receipt,
        observed=current,
        rights=rights,
        received=PanelInstant("one", receipt.closed_ns),
        panel=witness(current, PanelInstant("one", receipt.read_start_ns - 1_000_000)),
    )
    assert plan.result()["confirmed"] == ["cooling"]
    return plan, current, rights


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize(
    "start, drift",
    [(4, None), (5, None), (3, None), (4, 0), (4, 1), (4, 2), (4, 3)],
)
def test_ptc_preflight_must_match_distinct_rotations_after_cooling(
    trial, requested, start, drift
):
    plan, current, rights = _after_cooling(requested)
    step = plan.begin_step(current, rights)
    assert step == ("ptc", requested)
    # Start 3 reuses the cooling read for 0191. Start 5 has an extra idle
    # rotation before the four reads. A shifted trigger still passes the
    # nominal period check, but contradicts the actual packet time.
    rows = tuple(_shift(e, start * PERIOD) for e in _sequence(trial, requested)[:5])
    panel = review_ptc_panel(rows[:4], connection="one", trigger=rows[4].frames[0])
    assert panel.window_at == panel.ptc.trigger
    intervening = tuple(
        PanelInstant("one", i * PERIOD + (100_000_000 if i - start == drift else 0))
        for i in range(4, start + 4)
    )
    accepted = plan.mark_attempted(
        step,
        current,
        rights,
        trigger=panel.window_at,
        panel=panel,
        intervening=intervening,
    )
    if start >= 4 and drift is None:
        assert accepted
        assert plan.result()["uncertain"] == ["ptc"]
        return
    assert not accepted
    assert plan.result() == dict(
        confirmed=["cooling"], uncertain=[], unsent=["ptc"], reason="missing"
    )
    assert plan.begin_step(current, rights) is None
