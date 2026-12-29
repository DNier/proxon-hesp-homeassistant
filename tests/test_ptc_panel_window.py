"""A correct stored setting alone cannot establish the slot for a P2 change."""

from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    PanelInstant,
    PanelSettings,
    plan_change,
)
from custom_components.proxon_hesp.hesp.bde_ptc import (
    review_ptc_change,
    review_ptc_panel,
    review_ptc_trial,
)
from tests.test_bde_ptc import trial as trial
from tests.test_ptc_panel_trace import END, PERIOD, RIGHTS, _sequence, _shift


def _retime(items, index, offset, delta):
    rows = list(items[index].frames)
    rows[offset] = (rows[offset][0] + delta, rows[offset][1])
    return (
        items[:index]
        + (items[index]._replace(frames=tuple(rows)),)
        + items[index + 1 :]
    )


def _prepare(panel, requested, at):
    initial = PanelSettings("comfort", not requested, True)
    case = ModeCase(initial, replace(initial, ptc=requested), RIGHTS)
    change = plan_change(initial, {"ptc": requested}, RIGHTS, verified={case: ("ptc",)})
    step = change.begin_step(initial, RIGHTS)
    allowed = change.mark_attempted(step, initial, RIGHTS, trigger=at, panel=panel)
    return change, step, allowed


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize(
    "gap, valid",
    [
        (1, False),
        (13_999_999, False),
        (14_000_000, True),
        (24_000_000, True),
        (24_000_001, False),
        (90_000_000, False),
    ],
)
def test_received_setting_does_not_authorize_an_ill_timed_first_set(
    trial, requested, gap, valid
):
    # Keep nanosecond boundaries even on a large monotonic clock.
    origin = 2**56 + 17
    items = tuple(_shift(e, origin) for e in _sequence(trial, requested))
    items = _retime(items, 3, -1, 20_000_000 - gap)
    start = items[4].frames[0]
    trigger = PanelInstant("one", start[0])
    # Earlier direct reads and external evidence remain observations.
    before = review_ptc_panel(items[:4], connection="one", trigger=start)
    assert before.ptc.value is not requested
    assert review_ptc_change(items[2:7], requested=requested).ptc is requested
    plan, step, accepted = _prepare(before, requested, trigger)
    assert accepted is valid
    if not valid:
        assert plan.result() == dict(
            confirmed=[], uncertain=[], unsent=["ptc"], reason="window"
        )
        # A later clean reading cannot restart the aborted plan.
        original = _retime(items, 3, -1, gap - 20_000_000)
        retry = review_ptc_panel(original[:4], connection="one", trigger=start)
        assert not plan.mark_attempted(
            step, plan.observed, RIGHTS, trigger=trigger, panel=retry
        )
    end = origin + END[0], END[1]
    assert (review_ptc_trial(items, requested=requested, end=end) is not None) is valid


@pytest.mark.parametrize("index", range(4))
@pytest.mark.parametrize(
    "offset,delta",
    [(-1, 6_000_001), (-2, -10_000_001), (-4, 10_000_001), (-2, 9_000_001)],
)
def test_three_clean_leads_and_two_regular_pairs_before_change(
    trial, index, offset, delta
):
    items = _retime(_sequence(trial, False), index, offset, delta)
    before = review_ptc_panel(items[:4], connection="one", trigger=items[4].frames[0])
    assert before.ptc.value is True
    # A bad first lead can age out after the following three pristine leads.
    assert _prepare(before, False, before.ptc.trigger)[2] is (index == 0)


@pytest.mark.parametrize(
    "error", ["missing", "other_connection", "other_trigger", "wrong_type"]
)
def test_window_is_specific_to_one_trigger_on_one_connection(trial, error):
    items = _sequence(trial, True)
    panel = review_ptc_panel(items[:4], connection="one", trigger=items[4].frames[0])
    at = panel.ptc.trigger
    incorrect = {
        "missing": None,
        "other_connection": replace(at, connection="two"),
        "other_trigger": replace(at, ns=at.ns + PERIOD),
        "wrong_type": True,
    }[error]
    bad = replace(panel, window_at=incorrect)
    plan, _, accepted = _prepare(bad, True, at)
    assert not accepted and plan.reason == "window"
    assert plan.result()["unsent"] == ["ptc"]


def test_manual_change_precedes_missed_window_and_final_observation_needs_no_slot(
    trial,
):
    items = _retime(_sequence(trial, False), 3, -1, -6_000_000)
    panel = review_ptc_panel(items[:4], connection="one", trigger=items[4].frames[0])
    plan, _, accepted = _prepare(panel, True, panel.ptc.trigger)
    assert not accepted and plan.reason == "panel_change"
    end_only = _retime(_sequence(trial, False), 10, -1, -6_000_000)
    result = review_ptc_trial(end_only, requested=False, end=END)
    assert result.after.ptc.value is False and result.after.window_at is None


@pytest.mark.parametrize("requested", [False, True])
@pytest.mark.parametrize("following", ["mode", "cooling"])
def test_serial_confirmation_leaves_no_fresh_slot_for_a_following_change(
    trial, requested, following
):
    items = _sequence(trial, requested)
    sample = review_ptc_trial(items, requested=requested, end=END)
    initial = PanelSettings("comfort", not requested, True)
    extra = {"mode": "eco_winter"} if following == "mode" else {"cooling": False}
    request = {"ptc": requested, **extra}
    rights = frozenset(request)
    case = ModeCase(initial, replace(initial, **request), rights)
    plan = plan_change(initial, request, rights, verified={case: tuple(request)})
    step = plan.begin_step(initial, rights)
    assert not plan.mark_attempted(
        step, initial, rights, trigger=sample.change.trigger, panel=sample.before
    )
    assert plan.result() == dict(
        confirmed=[], uncertain=[], unsent=list(request), reason="ptc_follow_up"
    )
    assert plan.begin_step(initial, rights) is None


def test_even_fastest_reference_sequence_expires_before_the_next_fresh_slot():
    from custom_components.proxon_hesp.hesp.bde_mode import PANEL_MAX_AGE_SECONDS
    from custom_components.proxon_hesp.hesp.bde_window import (
        MIN_ROTATION_MS,
        reply_in_time,
    )

    # From the 023F readback trigger: 028F, four final reads, closure,
    # then the earliest independent new trigger for a follow-up.
    latest_reply = 59_999_999
    assert reply_in_time(latest_reply) and not reply_in_time(latest_reply + 1)
    earliest = 7 * MIN_ROTATION_MS * 1_000_000 - latest_reply
    assert earliest > PANEL_MAX_AGE_SECONDS * 1_000_000_000
