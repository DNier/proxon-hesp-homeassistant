"""Preserve delivery provenance without assigning times to split or merged reads."""

from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp.hesp import transport
from custom_components.proxon_hesp.hesp.bde_timing import BdeTiming
from custom_components.proxon_hesp.hesp.transport import ReadBatch, ReceiptReader
from tests.test_bde_window import REQUEST, TRIGGER


async def test_batch_is_opaque_through_last_partial_read(monkeypatch):
    stamps = iter([1.0, 1.1, 1.2, 1.3, 1.4])
    monkeypatch.setattr(
        transport, "time", SimpleNamespace(monotonic=lambda: next(stamps))
    )
    reader = ReceiptReader()
    reader.feed_data(REQUEST)
    reader.feed_data(b"")
    reader.feed_data(TRIGGER)
    assert await reader.read(4096) == REQUEST + TRIGGER
    assert reader.received_at is None
    assert reader.batch == ReadBatch(2, 1.0, 1.1)
    reader.feed_data(REQUEST + TRIGGER)
    assert await reader.read(len(REQUEST)) == REQUEST
    assert reader.batch == ReadBatch()
    assert reader.received_at is None
    reader.feed_data(REQUEST)
    assert await reader.read(4096) == TRIGGER + REQUEST
    assert reader.received_at is None
    assert reader.batch == ReadBatch()
    reader.feed_data(REQUEST)
    assert await reader.read(4096) == REQUEST
    assert reader.received_at == 1.4 and reader.batch is None


def observe(timing, now, data=REQUEST, *, batch=None, delivery=None, wall=None):
    timing.feed(
        data,
        now,
        timer_active=True,
        wall_time=now if wall is None else wall,
        delivered_at=delivery,
        batch=batch,
    )
    timing.processed(0.001, finished_at=now + 0.001)
    return timing.recent(now)


def test_outer_bounds_never_replace_a_missing_receipt():
    timing = BdeTiming()
    observe(timing, 11.0, delivery=10.996)
    for i in range(1, 11):
        timing.timer_tick(11 + i / 10)
    r = observe(timing, 12.1, REQUEST + TRIGGER, batch=ReadBatch(2, 11.1, 11.6))
    assert r["gaps"] == [
        dict(
            gap_ms=1100.0,
            age_s=0,
            frames=2,
            callbacks=2,
            callback_gap_ms=104.0,
            span_ms=500.0,
            queue_ms=1000.0,
            timer_ms=100.0,
            previous_processing_ms=1.0,
            previous_gap_ms=None,
            previous_frames=1,
            next_gap_ms=None,
            next_frames=None,
            timer_overdue_ms=0.0,
            previous_timer_overdue_ms=None,
        )
    ]
    assert not r["bundles"]
    assert timing.ambiguous_deliveries == 1
    assert timing.delivery_samples == 1
    assert timing.max_dispatch_delay == 0.004
    r = observe(timing, 12.5, TRIGGER, delivery=12.4)
    assert r["gaps"][-1]["callback_gap_ms"] == 800
    assert r["gaps"][-1]["queue_ms"] == 100
    assert r["gaps"][0]["age_s"] == 0.4


@pytest.mark.parametrize(
    "batch", [None, ReadBatch(), ReadBatch(2, 13.0, 12.0), ReadBatch(1, 11.0, 11.5)]
)
def test_unresolved_delivery_cannot_borrow_the_last_timestamp(batch):
    timing = BdeTiming()
    observe(timing, 10.0, delivery=9.9)
    observe(timing, 12.0, REQUEST + TRIGGER, batch=batch)
    r = observe(timing, 13.0, delivery=12.98)
    first, second = r["gaps"]
    assert first["callbacks"] is first["queue_ms"] is first["span_ms"] is None
    assert timing.diagnostics()["bundles_unknown_callbacks"] == 1
    assert first["callback_gap_ms"] is second["callback_gap_ms"] is None
    assert second["callbacks"] == 1 and second["queue_ms"] == 20


@pytest.mark.parametrize(("now", "wall"), [(12.0, 9.0), (12.0, 20.0), (70.0, 70.0)])
def test_new_series_never_borrows_a_pause_from_the_previous_one(now, wall):
    timing = BdeTiming()
    before = observe(timing, 10.0, delivery=10.0)
    after = observe(timing, now, REQUEST + TRIGGER, delivery=now - 0.01, wall=wall)
    assert before["series"] != after["series"]
    assert not after["gaps"]
    (first,) = after["bundles"]
    assert first["frames"] == 2 and first["queue_ms"] == 10
    assert first["gap_ms"] is first["callback_gap_ms"] is None
    assert first["timer_ms"] is first["previous_processing_ms"] is None
    assert first["previous_frames"] is first["previous_gap_ms"] is None
    assert first["timer_overdue_ms"] is first["previous_timer_overdue_ms"] is None
    assert timing.diagnostics()["short_bundles_with_timer_monitor"] == 0
    following = observe(timing, now + 1, delivery=now + 1, wall=wall + 1)
    (gap,) = following["gaps"]
    assert gap["gap_ms"] == 1000 and gap["callback_gap_ms"] == 1010
    assert gap["previous_processing_ms"] == 1


@pytest.mark.parametrize(
    ("delta", "lag"), [(0.099999999, None), (0.100, 0), (0.100001, 0.001)]
)
def test_due_time_uses_real_ticks_across_read_boundaries(delta, lag):
    timing = BdeTiming()
    observe(timing, 10.0, delivery=10.0)
    timing.timer_tick(10.01)
    observe(timing, 10.08, delivery=10.08)
    at = 10.01 + delta
    event = observe(timing, at, REQUEST + TRIGGER, delivery=at)["bundles"][-1]
    assert event["timer_overdue_ms"] == lag
    assert event["previous_timer_overdue_ms"] is None


def test_two_short_reads_share_an_overdue_timer_until_it_actually_runs():
    timing = BdeTiming()
    observe(timing, 10.0, delivery=10.0)
    timing.timer_tick(10.01)
    observe(timing, 10.09, delivery=10.09)
    snapshot = observe(timing, 10.13, REQUEST + TRIGGER, delivery=10.13)
    first = snapshot["bundles"][-1]
    assert first["previous_frames"] == 1 and first["previous_gap_ms"] == 90
    assert first["previous_timer_overdue_ms"] is None
    assert first["timer_ms"] == 40 and first["timer_overdue_ms"] == 20
    timing.timer_tick(10.14)
    after = observe(timing, 10.16, REQUEST + TRIGGER, delivery=10.16)
    earlier, later = after["bundles"]
    assert earlier["next_frames"] == 2 and earlier["next_gap_ms"] == 30
    assert first["next_frames"] is first["next_gap_ms"] is None
    assert later["previous_frames"] == 2 and later["previous_gap_ms"] == 40
    assert later["timer_overdue_ms"] == 30 and later["previous_timer_overdue_ms"] == 20
    final = observe(timing, 10.18, delivery=10.18)
    last = final["bundles"][-1]
    assert last["next_gap_ms"] == 20 and last["next_frames"] == 1
    assert later["next_gap_ms"] is None
    fresh = observe(timing, 10.20, REQUEST + TRIGGER, delivery=10.20)["bundles"][-1]
    assert fresh["timer_overdue_ms"] is fresh["previous_timer_overdue_ms"] is None


def test_an_event_after_a_gap_keeps_only_its_immediate_neighbours():
    timing = BdeTiming()
    observe(timing, 11.0, delivery=11.0)
    timing.timer_tick(11.02)
    timing.timer_tick(11.30)
    timing.timer_tick(11.40)
    observe(timing, 11.45, REQUEST + TRIGGER, delivery=11.45)
    observe(timing, 11.48, REQUEST + TRIGGER, delivery=11.48)
    observe(timing, 11.49, REQUEST[:3], delivery=11.49)
    after = observe(timing, 11.53, delivery=11.53)
    (gap,), (bundle,) = after["gaps"], after["bundles"]
    assert gap["timer_overdue_ms"] == 180
    assert gap["next_frames"] == 2 and gap["next_gap_ms"] == 30
    assert bundle["previous_gap_ms"] == 450 and bundle["previous_frames"] == 2
    assert bundle["previous_timer_overdue_ms"] == 180
    assert bundle["timer_overdue_ms"] is None
    assert bundle["next_frames"] is None and bundle["next_gap_ms"] == 10


def test_interrupt_and_clock_jump_clear_the_outstanding_timer_and_neighbors():
    timing = BdeTiming()
    observe(timing, 10.0, delivery=10.0)
    timing.timer_tick(10.01)
    old = observe(timing, 10.15, REQUEST + TRIGGER, delivery=10.15)
    for wall in (9.0, 9.02):
        first = observe(timing, 10.2, REQUEST + TRIGGER, delivery=10.2, wall=wall)
        assert first["series"] != old["series"]
        (event,) = first["bundles"]
        assert event["previous_frames"] is event["previous_gap_ms"] is None
        assert event["timer_overdue_ms"] is event["previous_timer_overdue_ms"] is None
        assert old["bundles"][-1]["next_frames"] is None
        old = first
        timing.interrupt()


@pytest.mark.parametrize(
    ("ticks", "processing", "ms"),
    [
        ([], 0.001, 180),
        ([10.1], 0.001, 100),
        ([10.04, 10.14], 0.001, 100),
        ([10.04], 0.001, 140),
        ([10.16], 0.150, 160),
    ],
)
def test_short_bundle_preserves_actual_timer_and_previous_work(ticks, processing, ms):
    timing = BdeTiming()
    timing.feed(REQUEST, 10, delivered_at=10, timer_active=True, wall_time=10)
    timing.processed(processing)
    for tick in ticks:
        timing.timer_tick(tick)
    r = observe(timing, 10.18, REQUEST + TRIGGER, delivery=10.179)
    (event,) = r["bundles"]
    assert event["timer_ms"] == ms
    assert event["previous_processing_ms"] == processing * 1000
    assert event["queue_ms"] == 1
    assert not r["gaps"]
    counts = timing.diagnostics()
    assert counts["max_timer_interval_in_short_bundle_ms"] == ms
    assert counts["gaps_with_timer_monitor"] == 0
    assert counts["max_timer_interval_in_gap_ms"] is None
    timing.interrupt()
    fresh = observe(timing, 10.35, REQUEST + TRIGGER, delivery=10.349)
    assert fresh["bundles"][0]["timer_ms"] is None
    assert timing.diagnostics()["short_bundles_with_timer_monitor"] == 1
    assert timing.diagnostics()["bundles_one_callback"] == 2


def test_without_transport_or_timer_no_callback_attribution_or_timer_guess():
    timing = BdeTiming()
    for i in range(10):
        timing.feed(REQUEST + TRIGGER, 10 + i * 0.1)
    counts = timing.diagnostics()
    assert counts["bundles_unknown_callbacks"] == counts["complete_bundles"] == 10
    assert counts["bundles_one_callback"] == counts["bundles_multiple_callbacks"] == 0
    assert counts["short_bundles_with_timer_monitor"] == 0
    assert counts["max_timer_interval_in_short_bundle_ms"] is None


def test_last_eight_events_are_copied_expire_and_reset_with_series():
    timing = BdeTiming()
    observe(timing, 0.0, delivery=0.0)
    for i in range(1, 11):
        observe(timing, i, delivery=i)
        r = observe(timing, i + 0.1, REQUEST + TRIGGER, delivery=i + 0.099)
    for key in ("gaps", "bundles"):
        assert len(r[key]) == 8
        r[key][0]["frames"] = -1
        assert timing.recent(10.1)[key][0]["frames"] > 0
    for i in range(102, 6101):
        r = observe(timing, i / 10, delivery=i / 10)
    assert not r["gaps"] and len(r["bundles"]) == 1
    r = observe(timing, 610.1, delivery=610.1)
    assert not r["bundles"]
    series = r["series"]
    observe(timing, 610.2, REQUEST + TRIGGER, delivery=610.2)
    r = observe(timing, 610.3, delivery=610.3, wall=591.0)
    assert series != r["series"]
    assert not r["bundles"] and not r["gaps"]
    timing.interrupt()
    assert timing.recent(610.3) is None
