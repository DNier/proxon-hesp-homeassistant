"""Bounded comparisons of the same two-second slices in complete, contiguous minutes."""

from math import isfinite

import pytest

from custom_components.proxon_hesp.hesp.bde_timing import BdeTiming
from custom_components.proxon_hesp.hesp.transport import ReadBatch
from tests.test_bde_window import REQUEST, TRIGGER


@pytest.mark.parametrize(("end", "over"), [(1000.350, 0), (1000.350001, 1)])
def test_exact_gap_and_timer_boundary(end, over):
    timing = BdeTiming()
    timing.feed(REQUEST, 1000.0, timer_active=True, wall_time=1000.0)
    timing.feed(TRIGGER, end, timer_active=True, wall_time=end)
    counts = timing.diagnostics()
    assert counts["gaps_over_350ms"] == over
    assert counts["gaps_with_timer_pause_over_350ms"] == over


def dispatch(timing, now, delivery, *, batch=None, wall=None):
    timing.feed(
        REQUEST,
        now,
        delivered_at=delivery,
        batch=batch,
        timer_active=True,
        wall_time=now if wall is None else wall,
    )


@pytest.mark.parametrize(
    ("arrival", "start", "hidden", "ordinary"),
    [
        (0.350, 0.350, 0, 0),
        (0.350000001, 0.350000001, 1, 0),
        (0.360, 0.370, 1, 0),
        (0.360, 0.370000001, 0, 1),
        (0.330, 0.390, 0, 1),
    ],
)
def test_hidden_pause_uses_unrounded_delivery_and_dispatch(
    arrival, start, hidden, ordinary
):
    timing = BdeTiming()
    dispatch(timing, 10.02, 10)
    timing.processed(0.001)
    timing.timer_tick(10.12)
    dispatch(timing, 10 + start, 10 + arrival)
    recent = timing.recent(10 + start)
    assert len(recent["delivery_only_gaps"]) == hidden
    assert len(recent["gaps"]) == ordinary
    assert not recent["bundles"]
    assert timing.diagnostics()["delivery_only_gaps_over_350ms"] == hidden
    if hidden:
        (gap,) = recent["delivery_only_gaps"]
        assert gap["callback_gap_ms"] == round(arrival * 1000, 3)
        assert gap["gap_ms"] == round(start * 1000 - 20, 3)
        assert gap["previous_queue_ms"] == 20
        assert gap["queue_ms"] == round((start - arrival) * 1000, 3)
        assert gap["previous_processing_ms"] == 1
        assert gap["timer_overdue_ms"] == round(start * 1000 - 220, 3)
        assert gap["frames"] == gap["previous_frames"] == gap["callbacks"] == 1


@pytest.mark.parametrize("kind", ["unknown", "batch", "partial", "invalid"])
@pytest.mark.parametrize("first", [True, False])
def test_hidden_pause_requires_two_consecutive_known_deliveries(kind, first):
    timing = BdeTiming()
    for i, (start, receipt) in enumerate(((10.05, 10), (10.4, 10.39))):
        batch = None
        if (i == 0) == first:
            if kind == "batch":
                batch = ReadBatch(2, receipt, receipt + 0.005)
            elif kind == "partial":
                batch = ReadBatch()
            receipt = start + 0.01 if kind == "invalid" else None
        dispatch(timing, start, receipt, batch=batch)
    assert not timing.recent(10.4)["delivery_only_gaps"]
    assert timing.diagnostics()["delivery_only_gaps_over_350ms"] == 0


def test_hidden_pauses_are_bounded_by_count_age_and_series():
    timing = BdeTiming()
    for index in range(10):
        dispatch(timing, 10.02 + index, 10 + index)
        dispatch(timing, 10.36 + index, 10.36 + index)
    before = timing.recent(19.36)
    assert [gap["age_s"] for gap in before["delivery_only_gaps"]] == list(
        range(7, -1, -1)
    )
    for second in range(20, 613, 10):
        dispatch(timing, second, second)
    assert len(timing.recent(612.36)["delivery_only_gaps"]) == 7
    dispatch(timing, 613.02, 613)
    dispatch(timing, 613.36, 613.36, wall=623.36)
    after = timing.recent(613.36)
    assert before["series"] != after["series"]
    assert not after["delivery_only_gaps"]
    assert timing.diagnostics()["delivery_only_gaps_over_350ms"] == 11


def sample(timing, seconds, *, local=0.001):
    timing.feed(REQUEST, 1000 + seconds, timer_active=True, wall_time=60 + seconds)
    timing.processed(local)


def counts(n, gap=0, pause=0, slow=0):
    return dict(
        windows=n, with_gap=gap, with_timer_pause=pause, with_slow_processing=slow
    )


def test_ten_full_minutes_expire_together_and_ignore_unfinished_minutes():
    timing = BdeTiming()
    sample(timing, 0, local=0.4)
    for i in range(1, 12 * 240 + 1):
        t = i / 4
        # First minute, two blocked receives in the same start window.
        if 0 < t < 1 or 1 < t < 2:
            continue
        # The timer still runs inside a different window of the first minute.
        timing.timer_tick(1000 + t)
        if 5 < t < 6 or 60 < t < 61 or 115 < t < 116:
            continue
        sample(timing, t)
        if t == 59.75:
            first = timing.recent(1000 + t)
            assert first["complete_minutes"] == 0
            assert first["other_windows"] == counts(0)
        if t == 60:
            report = timing.recent(1000 + t)
            assert report["minute_start"] == counts(1, 1, 1, 1)
            assert report["other_windows"] == counts(11, 1)
            report["other_windows"]["windows"] = -1
            assert timing.recent(1000 + t)["other_windows"]["windows"] == 11
        if t in (600, 660, 720):
            report = timing.recent(1000 + t)
            assert report["series"] == first["series"]
            assert report["complete_minutes"] == 10
            assert (
                report["minute_start"]
                == {600: counts(10, 2, 1, 1), 660: counts(10, 1), 720: counts(10)}[t]
            )
            assert report["other_windows"] == counts(110, (720 - t) // 60)
    assert timing.diagnostics()["minute_start_windows_with_1s_gap"] == 2


def test_partial_leading_minute_and_gaps_ending_exactly_at_lower_edge():
    timing = BdeTiming()
    for i in range(1, 481):
        t = i / 4
        if 59 < t < 60 or 62 < t < 65 or 67 < t < 70:
            continue
        sample(timing, t)
    report = timing.recent(1120)
    assert report["minute_start"] == counts(1)
    assert report["other_windows"] == counts(11)


def test_one_receive_pause_can_overlap_multiple_windows_across_two_minutes():
    timing = BdeTiming()
    for i in range(481):
        if not 54 < i / 4 < 66:
            sample(timing, i / 4)
    report = timing.recent(1120)
    assert report["minute_start"] == counts(2, 1, 1)
    assert report["other_windows"] == counts(22, 2, 2)


@pytest.mark.parametrize(
    ("delay", "wall", "timer"),
    [
        (60, 180, True),
        (1, 121.1, True),
        (1, 119, True),
        (1, None, True),
        (1, float("nan"), True),
        (1, 121, False),
    ],
)
def test_series_breaks_are_not_clean_minutes(delay, wall, timer):
    timing = BdeTiming()
    for i in range(241):
        sample(timing, i / 4)
    original = timing.recent(1060)
    assert original["complete_minutes"] == 1
    assert timing.recent(1120) is None
    assert timing.recent(1059) is None
    timing.feed(REQUEST, 1060 + delay, timer_active=timer, wall_time=wall)
    if not timer or wall is None or not isfinite(wall):
        assert timing.recent(1060 + delay) is None
    sample(timing, 60 + delay + 0.25)
    report = timing.recent(1060 + delay + 0.25)
    assert report["series"] != original["series"]
    assert report["complete_minutes"] == 0
    assert timing.diagnostics()["minute_start_windows"] == 1
    timing.interrupt()
    assert timing.recent(1060 + delay + 0.25) is None
