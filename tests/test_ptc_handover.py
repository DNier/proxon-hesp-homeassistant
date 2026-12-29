"""Separate PTC-first proposal. No order has been qualified for live use."""

from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    ModeRejected,
    PanelInstant,
    PanelSettings,
    PtcFirst,
    SettingReadback,
    plan_change,
)
from custom_components.proxon_hesp.hesp.bde_ptc import (
    prepare_ptc_handover,
    prepare_ptc_panel,
    review_ptc_panel,
    review_ptc_trial,
)
from tests.test_bde_mode_change import witness
from tests.test_bde_ptc import trial as trial
from tests.test_ptc_panel_trace import END, PERIOD, _sequence, _shift
from tests.test_ptc_panel_window import _retime

MODE = PtcFirst.THEN_MODE
COOLING = PtcFirst.THEN_COOLING


def _plan(requested, protocol):
    initial = PanelSettings("comfort", not requested, True)
    desired = {
        "ptc": requested,
        protocol.value: "eco_winter" if protocol is MODE else False,
    }
    case = ModeCase(initial, replace(initial, **desired), frozenset(desired))
    return plan_change(initial, desired, case.specified, verified={case: protocol})


def _first(items, requested=False, protocol=MODE, fault=None):
    plan = _plan(requested, protocol)
    rights = plan.case.specified
    initial = plan.case.before
    step = plan.begin_step(initial, rights)
    # Decide from only the four completed reads and the current 02D9.
    trigger = items[4].frames[0]
    init = prepare_ptc_panel(items[:4], connection="one")
    panel = init.finish(connection="one", trigger=trigger)
    if fault == "no_series":
        panel = replace(panel, sequence=None)
    if fault == "synthetic":
        panel = witness(initial, panel.window_at)
    if not plan.mark_attempted(
        step, initial, rights, trigger=panel.window_at, panel=panel
    ):
        return plan, None
    # Neither a predicted next trigger nor a later frame is used here.
    reviewed, pending = prepare_ptc_handover(items, requested=requested)
    assert reviewed.before == panel
    after = reviewed.after
    assert after.window_at is None
    closed = after.sequence.closed
    assert closed == PanelInstant("one", items[-1].frames[-1][0])
    state = replace(initial, ptc=requested)
    if fault == "moved":
        closed = replace(closed, ns=closed.ns + 1)
    if fault == "prior_ending":
        after = review_ptc_trial(items, requested=requested, end=END).after
        closed = after.ptc.trigger
    if fault == "copied":
        after = witness(state, closed)
    if fault == "no_report":
        reviewed = reviewed._replace(
            change=replace(reviewed.change, cooling_report=None)
        )
    if fault == "different_start":
        # A second log with the same four returned values and step trigger.
        reviewed, _ = prepare_ptc_handover(_retime(items, 1, 1, 1), requested=requested)
    plan.confirm_step(
        step,
        field="ptc",
        acknowledged=fault != "lost_ack",
        readback=reviewed.change if fault == "pair_only" else reviewed,
        observed=state,
        rights=rights,
        received=closed,
        panel=after,
    )
    return plan, pending


def _next(plan, items, end=END, fault=None, pending=None):
    assert plan.result()["confirmed"] == ["ptc"]
    state = plan.observed
    rights = plan.case.specified
    step = plan.begin_step(state, rights)
    start = PanelInstant("one", end[0])
    if pending is None:
        pending = prepare_ptc_panel(items[7:], connection="one")
    panel = pending.finish(connection="one", trigger=end)
    seen = tuple(PanelInstant("one", row.frames[0][0]) for row in items[7:])
    if fault == "drift":
        seen = (*seen[:2], replace(seen[2], ns=seen[2].ns + 1), seen[3])
    if fault == "missing":
        seen = seen[1:]
    if fault == "rights":
        rights = rights - {"ptc"}
    if fault == "interference":
        state = replace(state, ptc=not state.ptc)
    if fault == "reconnect":
        start = replace(start, connection="two")
    if fault == "synthetic":
        panel = witness(state, start)
    accepted = plan.mark_attempted(
        step,
        state,
        rights,
        trigger=start,
        panel=panel,
        intervening=seen,
    )
    return step if accepted else None


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize("protocol", [MODE, COOLING])
def test_two_independent_confirmations_before_and_after_a_new_slot(
    trial, requested, protocol
):
    items = _sequence(trial, requested)
    plan, pending = _first(items, requested, protocol)
    step = _next(plan, items, pending=pending)
    assert step.field == protocol.value
    assert plan.result()["uncertain"] == [step.field]
    rights = plan.case.specified
    assert not plan.mark_attempted(step, plan.observed, rights)
    # This second step uses synthetic witnesses only, not a P2 trace.
    t = END[0]
    receipt = SettingReadback(
        PanelInstant("one", t),
        step.field,
        step.value,
        t + 22_000_000,
        t + 80_000_000,
        t + 4_800_000_000,
        (t + PERIOD,),
        t + 2 * PERIOD,
        t + 2 * PERIOD + 22_000_000,
        t + 2 * PERIOD + 80_000_000,
    )
    end = PanelInstant("one", receipt.closed_ns)
    plan.confirm_step(
        step,
        field=step.field,
        acknowledged=True,
        readback=receipt,
        observed=plan.case.after,
        rights=rights,
        received=end,
        panel=witness(plan.case.after, end),
    )
    assert plan.complete
    assert plan.result() == dict(
        confirmed=["ptc", step.field], uncertain=[], unsent=[], reason=None
    )


def _paced(items, extra):
    """Lengthen six rotations evenly, keeping a 20 ms final lead."""
    stretched = list(items[:5])
    for i, row in enumerate(items[5:]):
        offset = i * extra // 6
        span = (i + 1) * extra // 6 - offset
        moved = _shift(row, offset)
        frames = tuple(
            (ns + (span if j >= 12 else 0), b) for j, (ns, b) in enumerate(moved.frames)
        )
        stretched.append(moved._replace(frames=frames))
    return tuple(stretched), (END[0] + extra, END[1])


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_first_023f_deadline_is_not_refreshed_by_the_second_pair(trial, delta):
    items, end = _paced(_sequence(trial, False), 622_000_000 + delta)
    assert end[0] - items[5].frames[1][0] == 30_000_000_000 + delta
    plan, pending = _first(items)
    assert (_next(plan, items, end, pending=pending) is not None) is (delta < 0)
    if delta >= 0:
        assert plan.result() == dict(
            confirmed=["ptc"], uncertain=[], unsent=["mode"], reason="missing"
        )


def test_slow_sequence_expires_even_before_the_last_request(trial):
    items, _ = _paced(_sequence(trial, False), 900_000_000)
    assert items[-1].frames[-1][0] - items[5].frames[1][0] == 30_258_000_000
    assert prepare_ptc_handover(items, requested=False) is None


@pytest.mark.parametrize(
    "fault",
    [
        "no_series",
        "synthetic",
        "moved",
        "prior_ending",
        "copied",
        "lost_ack",
        "no_report",
        "different_start",
        "pair_only",
    ],
)
def test_explicit_compact_order_needs_its_own_complete_evidence(trial, fault):
    plan, _ = _first(_sequence(trial, False), fault=fault)
    assert plan.reason == "missing"
    if fault in ("no_series", "synthetic"):
        assert plan.result()["unsent"] == ["ptc", "mode"]
    else:
        assert plan.result()["uncertain"] == ["ptc"]
        assert plan.result()["unsent"] == ["mode"]


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("drift", "missing"),
        ("missing", "missing"),
        ("rights", "permission"),
        ("interference", "panel_change"),
        ("reconnect", "missing"),
        ("synthetic", "missing"),
        ("late", "window"),
        ("changed_read", "missing"),
        ("changed_close", "missing"),
        ("changed_control", "missing"),
    ],
)
def test_first_confirmation_survives_abandoned_follow_up(trial, fault, reason):
    items = _sequence(trial, False)
    if fault == "late":
        items = _retime(items, 10, -1, -5_000_000)
    plan, _ = _first(items)
    if fault == "changed_read":
        items = _retime(items, 7, 1, 1)
    if fault == "changed_close":
        items = _retime(items, 10, -1, 1)
    if fault == "changed_control":
        items = _retime(items, 10, 1, 1)
    assert _next(plan, items, fault=fault) is None
    assert plan.result() == dict(
        confirmed=["ptc"], uncertain=[], unsent=["mode"], reason=reason
    )
    assert plan.begin_step(plan.observed, plan.case.specified) is None


@pytest.mark.parametrize("index", [8, 9, 10])
def test_cannot_borrow_a_clean_window_from_another_capture(trial, index):
    clean = _sequence(trial, False)
    original = _retime(clean, index, -2, -10_000_001)
    assert (
        review_ptc_panel(original[7:], connection="one", trigger=END).window_at is None
    )
    plan, _ = _first(original)
    assert _next(plan, clean) is None
    assert plan.result() == dict(
        confirmed=["ptc"], uncertain=[], unsent=["mode"], reason="missing"
    )


@pytest.mark.parametrize("index", range(11))
def test_no_shortcut_around_a_missing_last_regular_packet(trial, index):
    items = list(_sequence(trial, False))
    items[index] = items[index]._replace(frames=items[index].frames[:-1])
    assert prepare_ptc_handover(tuple(items), requested=False) is None


@pytest.mark.parametrize("index", [0, 7])
@pytest.mark.parametrize(
    "fault", [None, "reconnected", "other_packet", "bundled", "late", "checksum"]
)
def test_prepared_comparison_only_consumes_its_immediate_next_frame(
    trial, index, fault
):
    items = _sequence(trial, False)
    if index == 0:
        pending = prepare_ptc_panel(items[:4], connection="one")
        start = items[4].frames[0]
    else:
        result, pending = prepare_ptc_handover(items, requested=False)
        assert result.after == pending.panel
        start = END
    assert pending.panel.window_at is None
    t, b = start
    raw = {
        "other_packet": items[0].frames[2],
        "bundled": (t, b + b),
        "late": (t + PERIOD, b),
        "checksum": (t, b[:-1] + bytes([b[-1] ^ 1])),
    }.get(fault, start)
    captured = pending.finish(
        connection="two" if fault == "reconnected" else "one", trigger=raw
    )
    if fault:
        assert captured is None
    else:
        assert captured.window_at == PanelInstant("one", t)
        assert captured.sequence == pending.panel.sequence
    assert pending.finish(connection="one", trigger=start) is None


@pytest.mark.parametrize(
    "mode,cooling,desired,protocol,reason",
    [
        ("eco_winter", True, {"ptc": False, "mode": "comfort"}, MODE, "ptc_context"),
        ("comfort", False, {"ptc": False, "mode": "eco_winter"}, MODE, "ptc_context"),
        (
            "comfort",
            True,
            {"ptc": False, "mode": "eco_winter"},
            COOLING,
            "invalid_order",
        ),
        ("comfort", True, {"ptc": False}, MODE, "invalid_order"),
    ],
)
def test_no_implicit_compact_protocol(mode, cooling, desired, protocol, reason):
    state = PanelSettings(mode, True, cooling)
    case = ModeCase(state, replace(state, **desired), frozenset(desired))
    with pytest.raises(ModeRejected, match=reason):
        plan_change(state, desired, case.specified, verified={case: protocol})
