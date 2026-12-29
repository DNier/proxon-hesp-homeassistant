"""HA must distinguish bundled reads from bundled transport callbacks."""

from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import bde_session
from custom_components.proxon_hesp.hesp import transport
from tests.test_bde_control_entities import GRANTS, edit
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import COMFORT, NEXT, TRIGGER, frame
from tests.test_bde_window import _time
from tests.test_p2_boost_timing import FIRST
from tests.test_p2_receive_timing import timing as timing


@pytest.fixture
async def receiver(hass, monkeypatch, tmp_path, timing):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        entry = session.entry
        await edit(hass, entry, {GRANTS["boost"]: False})
        # Keep the replay's wall and monotonic clocks in the same series.
        monkeypatch.setattr(bde_session, "wall_time", bde_session.time.monotonic)
        session.interrupt_timing()  # Discard the bundled setup rotation.
        runtime = session.runtime
        runtime.capture.start()

        async def report():
            return await timing(entry)

        async def dispatch(at, *callbacks):
            # The replay wakes the real reader once. Deliver each chunk first,
            # without giving its waiting task a chance to drain in between.
            deliver = transport.ReceiptReader.feed_data

            def enqueue(reader, data):
                with monkeypatch.context() as clock:
                    for stamp, chunk in callbacks:
                        clock.setattr(
                            transport,
                            "time",
                            SimpleNamespace(monotonic=lambda t=stamp: t),
                        )
                        deliver(reader, chunk)

            with monkeypatch.context() as batch:
                batch.setattr(transport.ReceiptReader, "feed_data", enqueue)
                await feed(at, b"".join(chunk for _, chunk in callbacks))

        yield feed, dispatch, report
        assert runtime.capture.reason == "recording" and runtime.capture.size > 0
        assert not runtime.bde_permissions and session.pending is None
        assert session.journal.record is None and runtime.application_bytes_sent == 0
        writer.write.assert_not_called()


def assert_aggregate(event):
    assert set(event) == {
        "age_s",
        "gap_ms",
        "frames",
        "callbacks",
        "callback_gap_ms",
        "span_ms",
        "queue_ms",
        "timer_ms",
        "previous_processing_ms",
        "previous_gap_ms",
        "previous_frames",
        "next_gap_ms",
        "next_frames",
        "timer_overdue_ms",
        "previous_timer_overdue_ms",
    }
    assert all(type(v) in (int, float, bool, type(None)) for v in event.values())


async def test_two_frames_in_one_callback_or_two_before_one_read(receiver):
    feed, dispatch, report = receiver
    before = (await report())["timing"]
    await feed(100.05, NEXT)
    await dispatch(100.4, (100.397, TRIGGER + NEXT))
    await dispatch(100.5, (100.479, TRIGGER), (100.499, NEXT))
    snapshot = await report()
    recent = snapshot["recent"]
    assert not recent["gaps"]  # Exactly 350 ms is still a regular interval.
    single, combined = recent["bundles"]
    for event in (single, combined):
        assert_aggregate(event)
        assert event["frames"] == 2
    assert single["callbacks"] == 1
    assert single["timer_ms"] == 350
    assert single["queue_ms"] == 3 and single["span_ms"] == 0
    assert single["callback_gap_ms"] == 347
    assert combined["callbacks"] == 2
    assert combined["timer_ms"] == 100
    assert combined["queue_ms"] == 21 and combined["span_ms"] == 20
    assert combined["callback_gap_ms"] == 82
    assert single["next_frames"] == combined["frames"] == 2
    assert single["next_gap_ms"] == combined["gap_ms"] == 100
    assert combined["previous_frames"] == 2 and combined["previous_gap_ms"] == 350
    assert combined["next_gap_ms"] is combined["next_frames"] is None
    counts = snapshot["timing"]
    # Connection totals include the setup rotation from the previous series.
    assert counts["bundles_one_callback"] == before["bundles_one_callback"] + 1
    assert counts["bundles_multiple_callbacks"] == 1
    assert counts["bundles_unknown_callbacks"] == 0
    assert counts["short_bundles_with_timer_monitor"] == 2
    assert counts["max_timer_interval_in_short_bundle_ms"] == 350
    assert counts["gaps_over_350ms"] == 0


async def test_hidden_pause_keeps_bundle_and_next_read_in_both_lists(receiver):
    feed, dispatch, report = receiver
    await dispatch(100.05, (100.03, NEXT))
    await dispatch(100.4, (100.39, TRIGGER + NEXT))
    before = await report()
    recent = before["recent"]
    assert not recent["gaps"]
    (pause,) = recent["delivery_only_gaps"]
    (bundle,) = recent["bundles"]
    assert_aggregate(bundle)
    assert pause == {**bundle, "previous_queue_ms": 20}
    assert pause["gap_ms"] == 350 and pause["callback_gap_ms"] == 360
    assert pause["queue_ms"] == 10 and pause["frames"] == 2
    assert pause["next_frames"] is None
    pause["queue_ms"] = -1
    assert bundle["queue_ms"] == 10
    await feed(100.45, NEXT)
    after = await report()
    assert after["timing"]["delivery_only_gaps_over_350ms"] == 1
    for key in ("delivery_only_gaps", "bundles"):
        (updated,) = after["recent"][key]
        assert updated["queue_ms"] == 10
        assert updated["next_frames"] == 1 and updated["next_gap_ms"] == 50
        assert recent[key][0]["next_gap_ms"] is None


async def test_gap_is_reported_once_and_uses_previous_last_callback(receiver):
    _, dispatch, report = receiver
    await dispatch(100.1, (100.07, TRIGGER), (100.09, NEXT))
    await dispatch(100.6, (100.55, TRIGGER), (100.59, NEXT))
    snapshot = await report()
    recent = snapshot["recent"]
    assert len(recent["bundles"]) == 1
    (gap,) = recent["gaps"]
    assert_aggregate(gap)
    assert gap["callbacks"] == 2 and gap["gap_ms"] == 500
    assert gap["callback_gap_ms"] == 460
    assert gap["queue_ms"] == 50 and gap["span_ms"] == 40
    assert gap["timer_ms"] == 500
    assert snapshot["timing"]["bundles_multiple_callbacks"] == 2
    assert snapshot["timing"]["short_bundles_with_timer_monitor"] == 0
    assert snapshot["timing"]["max_timer_interval_in_short_bundle_ms"] is None
    previous = gap["previous_processing_ms"]
    assert previous == snapshot["timing"]["max_processing_before_gap_ms"]
    assert previous >= 0


async def test_partial_drain_has_no_callback_identity_even_for_the_tail(receiver):
    feed, _, report = receiver
    before = (await report())["timing"]
    # One delivery crosses the receiver's 4096-byte read boundary, with a
    # complete pair of frames on the other side. Neither read owns the time.
    block = b"".join(frame("224000", 0x3000 + i, bytes(118)) for i in range(32))
    assert len(block) == 4096
    await feed(100.1, block + TRIGGER + NEXT)
    await feed(100.2, TRIGGER + NEXT)
    snapshot = await report()
    head, tail, fresh = snapshot["recent"]["bundles"]
    assert snapshot["timing"]["bundles_unknown_callbacks"] == 2
    assert (
        snapshot["timing"]["bundles_one_callback"] == before["bundles_one_callback"] + 1
    )
    assert snapshot["timing"]["bundles_multiple_callbacks"] == 0
    assert (head["frames"], tail["frames"], fresh["frames"]) == (32, 2, 2)
    for event in (head, tail):
        assert_aggregate(event)
        assert event["callbacks"] is None and event["callback_gap_ms"] is None
        assert event["queue_ms"] is None and event["span_ms"] is None
    assert fresh["callbacks"] == 1 and fresh["callback_gap_ms"] is None
    assert fresh["queue_ms"] == fresh["span_ms"] == 0


@pytest.mark.parametrize("split", [False, True], ids=["isolated", "reassembled"])
async def test_reassembled_trigger_never_counts_as_an_isolated_slot(receiver, split):
    feed, dispatch, report = receiver
    frames = cycle(COMFORT)
    for i in range(FIRST):
        await feed(_time(i) + 0.1, frames[i % len(frames)])
    at = _time(FIRST) + 0.1
    if split:
        await dispatch(at, (at - 0.0005, TRIGGER[:8]), (at, TRIGGER[8:]))
    else:
        await feed(at, TRIGGER)
    await feed(_time(FIRST + 1) + 0.1, NEXT)
    snapshot = await report()
    assert snapshot["timing"]["timing_candidates"] == (0 if split else 1)
    recent = snapshot["recent"]
    assert not recent["bundles"] and not recent["gaps"]
    assert recent["boost"]["action"] == (None if split else "turn_on")
