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


@pytest.mark.parametrize("batch", [None, ReadBatch(), ReadBatch(2, 13.0, 12.0)])
def test_unresolved_delivery_cannot_borrow_the_last_timestamp(batch):
    timing = BdeTiming()
    observe(timing, 10.0, delivery=9.9)
    observe(timing, 12.0, batch=batch)
    r = observe(timing, 13.0, delivery=12.98)
    first, second = r["gaps"]
    assert first["callbacks"] is first["queue_ms"] is first["span_ms"] is None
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
    following = observe(timing, now + 1, delivery=now + 1, wall=wall + 1)
    (gap,) = following["gaps"]
    assert gap["gap_ms"] == 1000 and gap["callback_gap_ms"] == 1010
    assert gap["previous_processing_ms"] == 1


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
