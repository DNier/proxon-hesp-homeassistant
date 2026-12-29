"""Receive-only checks. No sockets or requests to physical equipment."""

import asyncio
from unittest.mock import Mock, patch

import pytest

from custom_components.proxon_hesp.hesp.bde_timing import BdeTiming
from custom_components.proxon_hesp.hesp.decoder import Decoder
from custom_components.proxon_hesp.hesp.transport import receive
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import COMFORT
from tests.test_bde_window import NEXT, REQUEST, TRIGGER, _time


@pytest.mark.parametrize(
    ("delay", "arrival", "dispatch", "delivery_only", "reader_gap"),
    [
        (0.020, 0.360, 0.360, 1, 0),
        (0.020, 0.350, 0.350, 0, 0),
        (0.020, 0.370, 0.370, 1, 0),
        (0.000, 0.340, 0.360, 0, 1),
        (0.000, 0.360, 0.360, 0, 1),
    ],
)
def test_delivery_gap_can_be_hidden_by_dispatch_delay(
    delay, arrival, dispatch, delivery_only, reader_gap
):
    timing = BdeTiming()
    timing.feed(TRIGGER, 10 + delay, delivered_at=10)
    timing.feed(NEXT, 10 + dispatch, delivered_at=10 + arrival)
    report = timing.diagnostics()
    assert report["gaps_over_350ms"] == reader_gap
    assert report["delivery_only_gaps_over_350ms"] == delivery_only
    assert report["window_resets"] == reader_gap + delivery_only


@pytest.mark.parametrize("reason", ["ambiguous", "missing", "interrupt", "invalid"])
def test_delivery_gap_requires_two_adjacent_unambiguous_receipts(reason):
    timing = BdeTiming()
    timing.feed(
        TRIGGER,
        10.02,
        delivered_at={"missing": None, "invalid": 10.03}.get(reason, 10),
        ambiguous=reason == "ambiguous",
    )
    if reason == "interrupt":
        timing.interrupt()
    timing.feed(NEXT, 10.37, delivered_at=10.37)
    assert timing.diagnostics()["delivery_only_gaps_over_350ms"] == 0
    timing.feed(TRIGGER, 10.70, delivered_at=10.69)
    timing.feed(NEXT, 11.05, delivered_at=11.05, ambiguous=True)
    assert timing.diagnostics()["delivery_only_gaps_over_350ms"] == 0


@pytest.mark.parametrize(
    ("ticks", "longest", "stalled"),
    [
        ([], 800, 1),
        ([0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7], 100, 0),
        ([0.1, 0.2, 0.7], 500, 1),
        ([0.1, 0.2, 0.3], 500, 1),
    ],
)
def test_passive_timer_covers_both_ends_of_a_gap(ticks, longest, stalled):
    sample = BdeTiming()
    sample.feed(REQUEST, 0, timer_active=True)
    sample.processed(0.001)
    for now in ticks:
        sample.timer_tick(now)
    sample.feed(TRIGGER, 0.8, timer_active=True)
    result = sample.diagnostics()
    assert result["gaps_with_timer_monitor"] == 1
    assert result["gaps_with_timer_pause_over_350ms"] == stalled
    assert result["max_timer_interval_in_gap_ms"] == pytest.approx(longest)
    assert result["max_processing_before_gap_ms"] == 1
    assert not sample.candidates


@pytest.mark.parametrize(
    ("times", "expected"),
    [
        ([59, 60, 60.5, 61, 61.5, 62], (1, 0, 0)),  # gap ends at start
        ([59.5, 60.5, 61.5, 62], (1, 1, 1)),  # two gaps, one window
        ([60, 60.5, 61, 61.5, 62, 63], (1, 0, 0)),  # off-window gap
        ([60.1, 62], (0, 0, 0)),  # partial start
        ([59, 61.99], (0, 0, 0)),  # partial end
        ([59, 63], (1, 1, 1)),  # both edges inside the gap
        ([60, 61, 120.5, 122], (2, 2, 2)),
        ([59, 122], (0, 0, 0)),  # cannot attribute a minute-long outage
    ],
)
def test_complete_minute_windows_only_count_overlapping_gaps_once(times, expected):
    sample = BdeTiming()
    for now in times:
        sample.feed(REQUEST, now - 50, timer_active=True, wall_time=now)
    data = sample.diagnostics()
    assert (
        data["minute_start_windows"],
        data["minute_start_windows_with_1s_gap"],
        data["minute_start_windows_with_both_pauses"],
    ) == expected


def test_minute_window_timer_continues_during_quiet_peer():
    sample = BdeTiming()
    sample.feed(REQUEST, 0, timer_active=True, wall_time=59.9)
    for tick in range(1, 23):
        sample.timer_tick(tick * 0.1)
    sample.feed(TRIGGER, 2.3, timer_active=True, wall_time=62.2)
    data = sample.diagnostics()
    assert data["minute_start_windows"] == 1
    assert data["minute_start_windows_with_1s_gap"] == 1
    assert data["minute_start_windows_with_both_pauses"] == 0


@pytest.mark.parametrize("reason", ["interrupt", "clock", "inactive", "no_wall"])
def test_unobserved_minute_window_never_counts_as_complete(reason):
    sample = BdeTiming()
    sample.feed(REQUEST, 1, timer_active=True, wall_time=59)
    if reason == "interrupt":
        sample.interrupt()
    sample.feed(
        NEXT,
        2.5,
        timer_active=reason != "inactive",
        wall_time=None if reason == "no_wall" else (61 if reason == "clock" else 60.5),
    )
    sample.feed(TRIGGER, 4, timer_active=True, wall_time=62)
    assert sample.diagnostics()["minute_start_windows"] == 0


def test_old_captures_and_interruptions_never_imply_a_timer_stall():
    sample = BdeTiming()
    sample.feed(NEXT, 0)
    sample.feed(REQUEST, 1, timer_active=True)
    sample.interrupt()
    sample.feed(TRIGGER, 9)
    result = sample.diagnostics()
    assert result["gaps_over_350ms"] == 1
    assert result["gaps_with_timer_monitor"] == 0
    assert result["gaps_with_timer_pause_over_350ms"] == 0
    assert result["max_timer_interval_in_gap_ms"] is None


async def test_local_timer_stops_on_interrupt_disconnect_and_unload(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        first = session._timer
        assert first is not None
        session.interrupt_timing()
        assert first.cancelled() and session._timer is None
        await feed(102, NEXT)
        second = session._timer
        assert second is not None and second is not first
        session.runtime.configure_p2_reference_display(False)
        assert second.cancelled() and session._timer is None
        await feed(103, TRIGGER)
        assert session._timer is None and session.receive_timing() is None
        session.runtime.configure_p2_reference_display(True)
        await feed(104, REQUEST)
        last = session._timer
        assert last is not None
        writer.write.assert_not_called()
    assert last.cancelled() and session._timer is None


@pytest.mark.parametrize("slow", [0.013999, 0.014, 0.351])
def test_bundle_after_gap_is_measured_but_not_accepted(slow):
    sample = BdeTiming()
    sample.feed(NEXT, 10.0)
    sample.processed(slow)
    sample.feed(REQUEST + TRIGGER + NEXT, 10.5)
    sample.processed(0.9)
    result = sample.diagnostics()
    assert result["window_resets"] == result["gaps_over_350ms"] == 1
    assert result["complete_bundles"] == result["bundles_after_gap"] == 1
    assert result["frames_in_complete_bundles"] == result["largest_bundle_frames"] == 3
    assert result["bundled_triggers"] == result["bundled_triggers_after_gap"] == 1
    assert result["processing_samples_before_bundle"] == 1
    assert result["processing_at_least_14ms_before_bundle"] == int(slow >= 0.014)
    assert result["max_processing_before_bundle_ms"] == pytest.approx(slow * 1000)
    assert not result["isolated_triggers"] and not result["timing_candidates"]


def test_no_local_processing_claim_for_recording_or_after_interruption():
    sample = BdeTiming()
    sample.feed(NEXT, 1)
    sample.processed(0.8)
    sample.interrupt()
    sample.feed(REQUEST + TRIGGER, 5)
    sample.feed(NEXT + REQUEST, 5.1)
    result = sample.diagnostics()
    assert result["complete_bundles"] == 2
    assert not result["bundles_after_gap"]
    assert not result["processing_samples_before_bundle"]
    assert result["max_processing_before_bundle_ms"] is None


@pytest.mark.parametrize("gap", [0.05, 0.45])
@pytest.mark.parametrize(
    "raw",
    [
        REQUEST + TRIGGER[:-1],
        REQUEST + TRIGGER + NEXT[:1],
        REQUEST + TRIGGER[:-1] + bytes([TRIGGER[-1] ^ 1]),
        TRIGGER[5:] + NEXT,
    ],
)
def test_fragments_and_corrupt_blocks_do_not_count_as_bundles(raw, gap):
    sample = BdeTiming()
    sample.feed(TRIGGER[:5], 0)
    sample.feed(raw, gap)
    assert not sample.bundles and not sample.triggers and not sample.candidates


def test_isolated_trigger_after_gap_is_observed_but_has_no_timing_history():
    sample = BdeTiming()
    sample.feed(REQUEST, 0)
    sample.feed(TRIGGER, 0.4)
    assert sample.triggers == sample.rejections == 1
    assert not sample.bundles and not sample.candidates


async def test_whole_rotations_in_one_read_remain_passive(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        rotation = b"".join(cycle(COMFORT))
        for i in range(1, 5):
            await feed(100 + i * 4.9, rotation)
        result = session.diagnostics()["timing"]
        # The receiver fixture also starts with a complete bundled rotation.
        assert result["complete_bundles"] == result["bundled_triggers"] == 5
        assert result["frames_in_complete_bundles"] == 490
        assert result["largest_bundle_frames"] == 98
        assert result["processing_samples_before_bundle"] == 4
        assert result["bundled_triggers_after_gap"] == result["gaps_over_350ms"] == 4
        # A rejected block is never reused as the start of the next window.
        assert result["window_resets"] == 2
        assert result["timing_candidates"] == result["isolated_triggers"] == 0
        assert session.pending is None and session.journal.record is None
        writer.write.assert_not_called()


async def test_consumer_processing_excludes_next_reader_wait(frames):
    loop = asyncio.get_running_loop()
    reader = Mock()
    now = loop.time()
    payloads = iter([frames["0xe1"], b""])

    async def read(_size):
        nonlocal now
        now += 1
        return next(payloads)

    reader.read = read
    durations = []
    with patch.object(loop, "time", lambda: now):
        stream = receive(reader, Decoder(), on_processed=durations.append)
        assert (await anext(stream))[0].value == 3
        assert not durations
        now += 0.125
        with pytest.raises(ConnectionError):
            await anext(stream)
    assert durations == [0.125]


async def test_ha_passive_counters_never_start_or_authorize_a_command(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        runtime = session.runtime
        frames = cycle(COMFORT)
        for i in range(393):
            await feed(_time(i) + 1, frames[i % 98])
        result = runtime.diagnostics()["bde_controls"]["timing"]
        assert result["timing_candidates"] == 1
        assert result["longest_candidate_run"] == 1
        assert result["processing_samples"] > 390
        assert result["longest_possible_isolated_run"] == 393
        assert session.pending is None and session.journal.record is None
        assert runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        runtime._set_writer(None)
        assert session.diagnostics()["timing"]["receives"] == 0
        runtime.configure_p2_reference_display(False)
        assert session.diagnostics()["timing"] is None
