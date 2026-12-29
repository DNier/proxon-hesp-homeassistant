"""Proposed four-read sequence. No combined panel capture or live controls."""

from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    ModeRejected,
    PanelInstant,
    PanelSettings,
    plan_change,
)
from custom_components.proxon_hesp.hesp.bde_ptc import (
    review_ptc_panel,
    review_ptc_readback,
    review_ptc_trial,
)
from tests.test_bde_ptc import trial as trial
from tests.test_bde_transaction import TRIGGER, frame

PERIOD = 4_900_000_000
RIGHTS = frozenset({"ptc"})


def _shift(item, delta):
    return item._replace(
        attempted_ns=item.attempted_ns + delta,
        frames=tuple((ns + delta, data) for ns, data in item.frames),
    )


def _change_frame(item, index, data):
    rows = list(item.frames)
    rows[index] = (rows[index][0], data)
    return item._replace(frames=tuple(rows))


def _read(item, dp, word):
    answer = frame("124000", dp, word.to_bytes(2, "little"))
    return _change_frame(item, 1, answer)._replace(address=dp, setting=None)


def _sequence(trial, requested):
    changes = trial[3:] if requested else trial[:5]
    reference = _read(changes[0], 0x0191, 3), _read(changes[0], 0x022A, 1)
    items = (*reference, *changes, *reference, *changes[3:])
    return tuple(
        _shift(item, index * PERIOD - item.frames[0][0])
        for index, item in enumerate(items)
    )


END = (11 * PERIOD, TRIGGER)


@pytest.mark.parametrize("requested", [False, True])
def test_joint_panel_before_and_after_a_single_simulated_change(trial, requested):
    items = _sequence(trial, requested)
    start = items[4].frames[0]
    # Preflight uses only evidence already available at the trigger.
    before = review_ptc_panel(items[:4], connection="one", trigger=start)
    assert before.mode.at.ns == items[0].frames[1][0]
    assert before.cooling.at.ns == items[1].frames[1][0]
    assert before.ptc.at.ns == items[2].frames[1][0]
    assert before.ptc.trigger == PanelInstant("one", start[0])

    initial = PanelSettings("comfort", not requested, True)
    expected = replace(initial, ptc=requested)
    case = ModeCase(initial, expected, RIGHTS)
    with pytest.raises(ModeRejected, match="unverified"):
        plan_change(initial, {"ptc": requested}, RIGHTS, verified={})
    plan = plan_change(initial, {"ptc": requested}, RIGHTS, verified={case: ("ptc",)})
    step = plan.begin_step(initial, RIGHTS)
    assert plan.mark_attempted(
        step, initial, RIGHTS, trigger=before.ptc.trigger, panel=before
    )
    result = review_ptc_trial(items, requested=requested, end=END)
    assert result.before == before
    assert result.change.control_ns < result.after.mode.at.ns
    assert result.after.ptc.value is requested
    assert result.after.cooling.value is True
    plan.confirm_step(
        step,
        field="ptc",
        acknowledged=True,
        readback=result.change,
        observed=expected,
        rights=RIGHTS,
        received=PanelInstant("one", END[0]),
        panel=result.after,
    )
    assert plan.complete and plan.result()["confirmed"] == ["ptc"]


def test_old_two_word_experiment_cannot_prove_an_unchanged_cooling_choice(trial):
    assert review_ptc_readback(trial[:5], requested=False)
    assert (
        review_ptc_panel(trial[:4], connection="one", trigger=trial[4].frames[0])
        is None
    )
    assert review_ptc_trial(trial, requested=False, end=END) is None


@pytest.mark.parametrize("index", range(11))
@pytest.mark.parametrize("fault", ["connection", "handoff", "missing", "corrupt"])
def test_every_exchange_must_be_continuous_complete_and_timed(trial, index, fault):
    items = list(_sequence(trial, False))
    item = items[index]
    if fault == "connection":
        item = item._replace(connection="reconnected")
    elif fault == "handoff":
        item = item._replace(total_ns=1_500_000)
    elif fault == "missing":
        item = item._replace(frames=item.frames[:-1])
    else:
        reply = item.frames[1][1]
        item = _change_frame(item, 1, reply[:-1] + bytes([reply[-1] ^ 1]))
    items[index] = item
    assert review_ptc_trial(tuple(items), requested=False, end=END) is None


@pytest.mark.parametrize("base", [0, 7])
@pytest.mark.parametrize(
    ("index", "position", "value"),
    [
        (0, 1, frame("124000", 0x0191, b"\x02\0")),
        (0, 1, frame("118007", 0x0191, b"\x03\0")),
        (1, 1, frame("118000", 0x022A, bytes(4))),
        (1, 1, frame("118000", 0x022C, b"\x01\0")),
        (1, 1, frame("13c000", 0x022A)),
        (1, 1, frame("124000", 0x022A, b"\0\0")),
        (1, 1, frame("124000", 0x022A, b"\x02\0")),
        (1, 1, frame("124000", 0x022A, b"\x01\0\0\0")),
        (0, 62, frame("118000", 0x022C, b"\0\0")),
        (1, 62, frame("118000", 0x022C, b"\0\0")),
        (1, 60, frame("118000", 0x020A, b"\x02\0")),
        (2, 35, frame("224000", 0x051C, b"\0\0\x80\x3f")),
    ],
)
def test_report_is_only_a_veto_and_routes_are_distinct(
    trial, base, index, position, value
):
    items = list(_sequence(trial, False))
    items[base + index] = _change_frame(items[base + index], position, value)
    assert review_ptc_trial(tuple(items), requested=False, end=END) is None


def test_late_panel_on_same_connection_cannot_complete_old_action(trial):
    items = _sequence(trial, False)
    later = tuple(_shift(item, PERIOD) for item in items[7:])
    end = (END[0] + PERIOD, TRIGGER)
    assert review_ptc_panel(later, connection="one", trigger=end) is not None
    assert review_ptc_trial(items[:7] + later, requested=False, end=end) is None


def test_reverted_choice_after_control_reply_vetoes_success(trial):
    items = _sequence(trial, False)
    rows = items[:9] + tuple(_shift(item, 7 * PERIOD) for item in items[2:4])
    assert review_ptc_readback(rows[2:7], requested=False)
    assert review_ptc_panel(rows[7:], connection="one", trigger=END).ptc.value is True
    assert review_ptc_trial(rows, requested=False, end=END) is None


@pytest.mark.parametrize("base", [0, 7])
@pytest.mark.parametrize("gap_ns", [500_000_000, 500_000_001])
def test_joint_review_uses_the_same_report_gap_as_the_display(trial, base, gap_ns):
    items = list(_sequence(trial, False))
    sample = items[base]
    rows = list(sample.frames)
    mode_at = rows[60][0]
    # Spread the shift so that no two neighbours exceed the 350 ms limit.
    for offset in range(1, 3):
        i = 60 + offset
        rows[i] = mode_at + gap_ns * offset // 2, rows[i][1]
    for i in range(63, 72):
        rows[i] = mode_at + gap_ns + (i - 62) * 10_000_000, rows[i][1]
    items[base] = sample._replace(frames=tuple(rows))
    result = review_ptc_trial(tuple(items), requested=False, end=END)
    assert (result is not None) == (gap_ns == 500_000_000)


@pytest.mark.parametrize("boundary", [1, 2, 4, 7, 9, 11])
def test_lost_rotation_cannot_be_hidden_by_a_matching_next_snapshot(trial, boundary):
    items = _sequence(trial, True)
    rows = items[:boundary] + tuple(_shift(e, PERIOD) for e in items[boundary:])
    end = (END[0] + PERIOD, TRIGGER)
    assert review_ptc_trial(rows, requested=True, end=end) is None


def test_correct_ack_for_wrong_choice_and_invalid_log_rows_are_insufficient(trial):
    items = _sequence(trial, False)
    assert review_ptc_trial(items, requested=True, end=END) is None
    for index in range(len(items)):
        part = items[index]
        damaged = part._replace(frames=(*part.frames[:1], (), *part.frames[2:]))
        rows = (*items[:index], damaged, *items[index + 1 :])
        assert review_ptc_trial(rows, requested=False, end=END) is None
