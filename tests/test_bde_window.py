"""Receive-only synthetic P2 timing tests. No captured installation streams."""

import hashlib

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_timing import BdeTiming
from custom_components.proxon_hesp.hesp.bde_window import (
    MIN_ISOLATED_RECEIVES,
    BdeWindow,
    DeliveryWindow,
)
from custom_components.proxon_hesp.hesp.checksum import checksum


def _frame(body: bytes) -> bytes:
    return body + checksum(body).to_bytes(2, "little")


TRIGGER = _frame(bytes.fromhex("224000d90200000800000000"))
NEXT = _frame(bytes.fromhex("108000df020000041c00"))
REQUEST = _frame(bytes.fromhex("108000d9020000040100"))
REPLY = _frame(bytes.fromhex("12400096010000040300"))
ACK = _frame(bytes.fromhex("13c0009a01000000"))


def _synthetic_cycle():
    # Deliberately different point numbers from any real installation.
    pairs = []
    for i in range(49):
        point = (0x7000 + i).to_bytes(4, "little")
        pairs.append(_frame(b"\x22\x40\0" + point + b"\x02\0"))
        pairs.append(_frame(b"\x10\x80\0" + point + b"\x04\x01\0"))
    pairs[0], pairs[1], pairs[-1] = TRIGGER, NEXT, REQUEST
    return pairs


@pytest.fixture
def cycle(monkeypatch):
    frames = _synthetic_cycle()
    identities = [f[:-2] if i % 2 else f[:8] for i, f in enumerate(frames)]
    digest = hashlib.sha256(b"".join(identities)).hexdigest()
    monkeypatch.setattr(bde_window, "_SIGNATURE", digest)
    return frames


def _time(i):
    # The regular request follows the response after 80 ms, then 20 ms.
    return 100 + (i // 2 * 100 + i % 2 * 80) / 1000


def _feed(gate, cycle, start, end):
    for i in range(start, end):
        frame = cycle[i % 98]
        assert gate.feed(frame, _time(i)) == [frame]


@pytest.fixture
def qualified(cycle):
    gate = BdeWindow()
    _feed(gate, cycle, 0, 393)
    assert gate.ready and not gate.pending
    return gate


def test_unknown_but_repeatable_cycle_is_rejected():
    with pytest.raises(ValueError, match="cycle"):
        _feed(BdeWindow(), _synthetic_cycle(), 0, 98)


@pytest.mark.parametrize("fault", ["short", "missing", "lead", "late", "pending"])
def test_panel_pause_only_allows_complete_interior_telemetry(cycle, fault):
    from custom_components.proxon_hesp.hesp.bde_settings import PanelChange

    # Combined mode changes still use the full delivery window for both grants.
    action = PanelChange(
        "mode", "eco_winter", 100, mode="comfort", previous="comfort", retained={}
    )
    assert action.latest_pre_read() == 149
    window = action._gate._delivery
    _feed(window, cycle, 0, 393)
    if fault == "pending":
        window.expect(REPLY[:8])
        with pytest.raises(ValueError):
            window.feed(REPLY, _time(392) + 0.4)
        return
    first = 84 if fault == "lead" else 10
    _feed(window, cycle, 393, 392 + first)
    batch = cycle[first : first + (12 if fault == "lead" else 8)]
    if fault == "short":
        batch = batch[:2]
    if fault == "missing":
        del batch[3]
    elapsed = 1.01 if fault == "late" else 0.4
    with pytest.raises(ValueError):
        window.feed(b"".join(batch), _time(391 + first) + elapsed)


def test_only_immutable_isolated_frames_share_one_integrity_check(cycle, monkeypatch):
    gate = DeliveryWindow()
    calls = []
    split = BdeWindow._split

    def counted(self, data):
        calls.append(data)
        return split(self, data)

    monkeypatch.setattr(BdeWindow, "_split", counted)
    for i, (data, expected, checks) in enumerate(
        [
            (TRIGGER, [TRIGGER], 1),
            (NEXT[:3], [], 2),
            (NEXT[3:] + cycle[2], [NEXT, cycle[2]], 2),
            (cycle[3] + cycle[4], cycle[3:5], 2),
            (bytearray(cycle[5]), [cycle[5]], 2),
            (cycle[6], [cycle[6]], 1),
        ]
    ):
        calls.clear()
        assert gate.feed(data, _time(i) + 0.0001, _time(i)) == expected
        assert calls == [data] * checks
        assert not gate.ready
        assert gate.at_frame_boundary == (i != 1)


@pytest.mark.parametrize("cut", range(1, len(TRIGGER)))
def test_both_clocks_match_standalone_windows_after_fragment(cycle, cut):
    gate, delivery, dispatch = DeliveryWindow(), BdeWindow(), BdeWindow()

    def compare(data, at):
        now = at + 0.0003
        observed = gate.feed(data, now, at)
        assert observed == delivery.feed(data, at) == dispatch.feed(data, now)
        assert gate.ready == delivery.ready == dispatch.ready
        assert gate.pending == delivery.pending == dispatch.pending
        assert gate.at_frame_boundary == delivery.at_frame_boundary
        assert gate.at_frame_boundary == dispatch.at_frame_boundary
        assert gate.silence_deadline_ns == dispatch.silence_deadline_ns

    for i in range(393):
        compare(cycle[i % 98], _time(i))
    assert gate.ready
    for window in (gate, delivery, dispatch):
        window.expect(REPLY[:8])
    compare(REPLY, _time(392) + 0.021)
    for i in range(393, 490):
        compare(cycle[i % 98], _time(i))
    compare(TRIGGER[:cut], _time(490))
    compare(TRIGGER[cut:], _time(490) + 0.001)
    assert not gate.ready
    for i in range(491, 883):
        compare(cycle[i % 98], _time(i))
    assert gate.ready


@pytest.mark.parametrize("fault", ["corrupt", "delivery", "dispatch"])
def test_shared_frame_still_rejects_bad_integrity_or_either_late_reply(cycle, fault):
    gate = DeliveryWindow()
    # A queued trigger makes a late arrival look timely on the dispatch clock.
    queue = 0.0005 if fault == "delivery" else 0
    for i in range(393):
        gate.feed(cycle[i % 98], _time(i) + queue, _time(i))
    gate.expect(REPLY[:8])
    reply = REPLY[:-1] + bytes([REPLY[-1] ^ 1]) if fault == "corrupt" else REPLY
    at = _time(392) + (0.060 if fault == "delivery" else 0.021)
    now = _time(392) + 0.060 if fault == "dispatch" else at
    with pytest.raises(ValueError, match="checksum" if fault == "corrupt" else "late"):
        gate.feed(reply, now, at)
    assert not gate.ready
    with pytest.raises(ValueError):
        gate.feed(REPLY, _time(392) + 0.022, _time(392) + 0.022)


@pytest.mark.parametrize("start", [0, 1, 16, 71, 97])
def test_phase_independent_full_lead_in(cycle, start):
    gate = BdeWindow()
    for i in range(start, 600):
        frame = cycle[i % 98]
        gate.feed(frame, _time(i))
        if gate.ready:
            assert i - start >= 300
            assert _time(i) - _time(start) >= 16
            assert frame == TRIGGER
            gate.feed(NEXT, _time(i + 1))
            assert not gate.ready
            break
    else:
        pytest.fail("No qualified window")


@pytest.mark.parametrize("response", [REPLY, ACK])
def test_exact_reply_needs_clean_following_frame(qualified, cycle, response):
    gate = qualified
    gate.expect(response[:8])
    assert gate.pending and not gate.ready
    assert gate.feed(response, _time(392) + 0.021) == [response]
    assert gate.pending and not gate.ready
    assert gate.feed(NEXT, _time(393)) == [NEXT]
    assert not gate.pending and not gate.ready
    _feed(gate, cycle, 394, 491)
    assert gate.ready


def test_telemetry_value_changes_without_changing_identity(qualified, cycle):
    gate = qualified
    gate.feed(NEXT, _time(393))
    gate.feed(_frame(cycle[2][:8] + b"\x03"), _time(394))
    _feed(gate, cycle, 395, 491)
    assert gate.ready


@pytest.mark.parametrize("delta", [-0.015, 0.016])
@pytest.mark.parametrize("index", [99, 197, 295, 390, 391, 392])
def test_three_consistent_intervals_and_pristine_current_lead(cycle, delta, index):
    gate = BdeWindow()
    _feed(gate, cycle, 0, index)
    gate.feed(cycle[index % 98], _time(index) + delta)
    _feed(gate, cycle, index + 1, 393)
    assert not gate.ready


def test_short_lead_skips_only_its_own_slot(cycle):
    gate = BdeWindow()
    _feed(gate, cycle, 0, 391)
    # 12 ms to the trigger, then an isolated 80 ms gap as recorded in HA.
    gate.feed(REQUEST, _time(391) + 0.008)
    gate.feed(TRIGGER, _time(392))
    assert not gate.ready
    _feed(gate, cycle, 393, 491)
    assert gate.ready


def test_drift_between_otherwise_clean_slots(cycle):
    gate = BdeWindow()
    _feed(gate, cycle, 0, 300)
    for i in range(300, 393):
        gate.feed(cycle[i % 98], _time(i) + 0.2)
    assert not gate.ready


@pytest.mark.parametrize("split", [1, 7, 9, 13])
def test_split_trigger_is_never_an_opportunity(cycle, split):
    gate = BdeWindow()
    _feed(gate, cycle, 0, 392)
    assert gate.feed(TRIGGER[:split], _time(392) - 0.001) == []
    assert gate.feed(TRIGGER[split:], _time(392)) == [TRIGGER]
    assert not gate.ready


def test_batch_and_trailing_partial_revoke_readiness(cycle):
    gate = BdeWindow()
    _feed(gate, cycle, 0, 391)
    assert gate.feed(REQUEST + TRIGGER, _time(392)) == [REQUEST, TRIGGER]
    assert not gate.ready
    _feed(gate, cycle, 393, 784)
    assert gate.feed(TRIGGER + NEXT[:1], _time(784)) == [TRIGGER]
    assert not gate.ready
    assert gate.feed(NEXT[1:], _time(785)) == [NEXT]
    assert not gate.ready


@pytest.mark.parametrize(
    "bad",
    [
        TRIGGER,
        REPLY,
        ACK,
        NEXT[:-1] + bytes([NEXT[-1] ^ 1]),
        _frame(NEXT[:8] + b"\x01\0"),
        _frame(b"\x23\x40\0" + NEXT[3:-2]),
        _frame(NEXT[:7] + b"\x03\x01\0"),
        _frame(b"\x99" + NEXT[1:-2]),
        b"",
        bytes(65537),
    ],
)
def test_foreign_duplicate_or_corrupt_regular_frame_is_terminal(qualified, bad):
    with pytest.raises(ValueError):
        qualified.feed(bad, _time(393))
    assert not qualified.ready
    with pytest.raises(ValueError):
        qualified.feed(NEXT, _time(393))


@pytest.mark.parametrize("dt", [-0.1, 0, 0.351, float("nan"), float("inf")])
def test_invalid_clock_is_terminal(qualified, dt):
    with pytest.raises(ValueError):
        qualified.feed(NEXT, _time(392) + dt)
    assert not qualified.ready


@pytest.mark.parametrize("header", [NEXT[:8], REPLY, REPLY[:7], b"\0" * 8])
def test_only_exact_known_response_headers(qualified, header):
    with pytest.raises(ValueError):
        qualified.expect(header)
    assert not qualified.ready


def test_one_reservation_per_slot(qualified):
    with pytest.raises(ValueError):
        BdeWindow().expect(REPLY[:8])
    qualified.expect(REPLY[:8])
    with pytest.raises(ValueError):
        qualified.expect(REPLY[:8])


@pytest.mark.parametrize(
    ("response", "delay"),
    [
        (REPLY, 0.060),
        (REPLY, 0.061),
        (REPLY, 0),
        (ACK, 0.02),
        (NEXT, 0.02),
        (REPLY + NEXT, 0.02),
        (REPLY[:9], 0.02),
        (REPLY + NEXT[:1], 0.02),
        (REPLY[:-1] + bytes([REPLY[-1] ^ 1]), 0.02),
    ],
)
def test_missing_wrong_late_or_ambiguous_reply(qualified, response, delay):
    qualified.expect(REPLY[:8])
    with pytest.raises(ValueError):
        qualified.feed(response, _time(392) + delay)
    assert not qualified.ready


@pytest.mark.parametrize(
    ("following", "delay"),
    [
        (REPLY, 0.080),
        (ACK, 0.080),
        (NEXT[:3], 0.080),
        (NEXT + ACK, 0.080),
        (_frame(NEXT[:8] + b"\x01\0"), 0.080),
        (NEXT, 0.101),
        (NEXT, 0.070999),
        (NEXT, 0.065),
    ],
)
def test_unclean_end_of_reply_window(qualified, following, delay):
    qualified.expect(REPLY[:8])
    qualified.feed(REPLY, _time(392) + 0.059)
    with pytest.raises(ValueError):
        qualified.feed(following, _time(392) + delay)
    assert not qualified.ready


def test_twelve_millisecond_margin_is_inclusive(qualified):
    qualified.expect(REPLY[:8])
    qualified.feed(REPLY, _time(392) + 0.059)
    qualified.feed(NEXT, _time(392) + 0.071)
    assert not qualified.pending


@pytest.mark.parametrize(
    ("index", "delta", "allowed"),
    [
        (391, -0.004, True),
        (391, -0.004001, False),
        (391, 0.006, True),
        (391, 0.006001, False),
        (390, -0.010, True),
        (390, -0.010001, False),
        (390, 0.009, True),
        (390, 0.009001, False),
        (388, 0.010, True),
        (388, 0.010001, False),
        (388, -0.020, True),
        (388, -0.020001, False),
        (295, -0.008, True),
        (295, -0.008001, False),
        (295, 0.015, True),
        (295, 0.015001, False),
    ],
)
def test_reference_jitter_bounds(cycle, index, delta, allowed):
    gate = BdeWindow()
    # Move the preceding request too for a 220 ms two-pair span. Keep
    # every receive separate, including at the upper boundary.
    if index == 388 and delta < 0:
        _feed(gate, cycle, 0, index - 1)
        gate.feed(cycle[(index - 1) % 98], _time(index - 1) + delta)
    else:
        _feed(gate, cycle, 0, index)
    gate.feed(cycle[index % 98], _time(index) + delta)
    _feed(gate, cycle, index + 1, 393)
    assert gate.ready is allowed


def _after_ack(gate, cycle):
    gate.expect(ACK[:8])
    gate.feed(ACK, _time(392) + 0.024)
    gate.feed(NEXT, _time(393))
    _feed(gate, cycle, 394, 489)
    # This one lead-in is out of bounds. Its following gap is still clean.
    gate.feed(REQUEST, _time(489) - 0.006)
    gate.feed(TRIGGER, _time(490))
    assert not gate.ready


@pytest.mark.parametrize("forbidden", [ACK[:8], REPLY[:8], None])
def test_after_ack_only_matching_read_can_use_recovered_slot(
    qualified, cycle, forbidden
):
    gate = qualified
    _after_ack(gate, cycle)
    _feed(gate, cycle, 491, 589)
    assert gate.ready
    if forbidden:
        with pytest.raises(ValueError, match="matching"):
            gate.expect(forbidden)
        assert not gate.ready
        return
    boost = _frame(bytes.fromhex("1240009a0100000201"))
    gate.expect(boost[:8])
    gate.feed(boost, _time(588) + 0.04414)
    gate.feed(NEXT, _time(589))
    assert not gate.pending


def test_readback_still_requires_three_clean_gaps(qualified, cycle):
    _after_ack(qualified, cycle)
    qualified.feed(NEXT, _time(491) - 0.010)
    _feed(qualified, cycle, 492, 589)
    assert not qualified.ready
    _feed(qualified, cycle, 589, 687)
    assert not qualified.ready
    _feed(qualified, cycle, 687, 785)
    assert not qualified.ready
    _feed(qualified, cycle, 785, 883)
    assert qualified.ready


def test_pre_read_does_not_relax_subsequent_write_slot(qualified, cycle):
    qualified.expect(REPLY[:8])
    qualified.feed(REPLY, _time(392) + 0.024)
    _feed(qualified, cycle, 393, 489)
    qualified.feed(REQUEST, _time(489) - 0.006)
    # Check the SET at the spoiled trigger itself, before the next clean one.
    _feed(qualified, cycle, 490, 491)
    assert not qualified.ready
    with pytest.raises(ValueError, match="qualified"):
        qualified.expect(ACK[:8])


@pytest.mark.parametrize(
    ("position", "count", "ready"),
    [
        (2, 2, True),
        (53, 4, True),
        (90, 4, True),
        (53, 5, True),
        (88, 6, True),
        (89, 6, False),
        (93, 2, False),
        (1, 2, False),
        (0, 2, False),
    ],
)
def test_interior_batch_cannot_supply_a_slot(cycle, position, count, ready):
    gate = DeliveryWindow()
    i = 0
    while i <= 392:
        n = count if i >= 98 and i % 98 == position else 1
        data = b"".join(cycle[j % 98] for j in range(i, i + n))
        at = _time(i + n - 1)
        gate.feed(data, at, at)
        if n > 1:
            assert not gate.ready
        i += n
    assert gate.ready is ready


def test_isolated_leads_still_require_three_completed_gaps(cycle):
    sample = BdeTiming()
    # Meet the independent 16 s requirement but deliberately combine
    # packets before the first of four consecutive isolated triggers.
    for i in range(0, 98, 2):
        sample.feed(cycle[i] + cycle[i + 1], _time(i))
    for i in range(98, 392):
        sample.feed(cycle[i % 98], _time(i))
        assert not sample.candidates
    assert sample.longest == 294 and MIN_ISOLATED_RECEIVES == 6
    sample.feed(cycle[0], _time(392))
    assert sample.longest == 295 and sample.candidates == 1
    assert not sample.candidates_with_fast_processing
    assert sample.non_single == 49
    assert sample.triggers == 4
    sample = BdeTiming()
    for i in range(393):
        sample.feed(cycle[i % 98], 100 + i * 0.05)
    assert sample.longest == 393 and not sample.candidates


@pytest.mark.parametrize("delay", [0.013999, 0.014, 0.019])
def test_candidate_distinguishes_receiver_delay_from_wire_timing(cycle, delay):
    sample = BdeTiming()
    for i in range(393):
        sample.feed(cycle[i % 98], _time(i))
        sample.processed(delay if i == 391 else 0.001)
    stats = sample.diagnostics()
    assert stats["timing_candidates"] == 1
    assert stats["candidates_with_fast_processing"] == int(delay < 0.014)


@pytest.mark.parametrize("delay", [None, 0.014, 0.013999])
def test_adjacent_candidates_need_adjacent_local_samples(cycle, delay):
    sample = BdeTiming()
    # Five consecutive candidates. With no measurement or slow processing
    # before the middle one only two consecutive fast ones survive.
    for i in range(8 * 98 + 1):
        sample.feed(cycle[i % 98], _time(i))
        processing = delay if i == 6 * 98 - 1 else 0.001
        if processing is not None:
            sample.processed(processing)
    stats = sample.diagnostics()
    fast = delay is not None and delay < 0.014
    assert stats["timing_candidates"] == stats["longest_candidate_run"] == 5
    assert stats["candidates_with_fast_processing"] == (5 if fast else 4)
    assert stats["longest_fast_candidate_run"] == (5 if fast else 2)


@pytest.mark.parametrize(
    ("lead_wait", "processing", "trigger_wait", "fast"),
    [
        (0.0, 0.001, 0.001499, True),
        (0.0, 0.001, 0.0015, False),
        (0.005, 0.009, 0.0, False),
        (0.005, 0.008999, 0.0, True),
    ],
)
def test_reader_delay_and_processing_share_the_slot_budget(
    cycle, lead_wait, processing, trigger_wait, fast
):
    sample = BdeTiming()
    for i in range(393):
        wait = {391: lead_wait, 392: trigger_wait}.get(i, 0.0)
        sample.feed(cycle[i % 98], _time(i) + wait, delivered_at=_time(i))
        sample.processed(processing if i == 391 else 0.001)
    stats = sample.diagnostics()
    assert stats["delivery_samples"] == 393
    assert stats["max_dispatch_delay_ms"] == pytest.approx(
        1000 * max(lead_wait, trigger_wait)
    )
    assert stats["timing_candidates"] == 1
    assert stats["candidates_late_on_dispatch"] == int(trigger_wait >= 0.0015)
    assert stats["candidates_with_fast_processing"] == int(fast)
    assert stats["longest_fast_candidate_run"] == int(fast)


@pytest.mark.parametrize("difference", ["unknown", "backwards", "dispatch", "delivery"])
def test_only_consistent_observations_can_qualify_a_slot(cycle, difference):
    sample = BdeTiming()
    for i in range(392):
        sample.feed(cycle[i % 98], _time(i), delivered_at=_time(i))
        sample.processed(0.001)
    t = _time(392)
    if difference == "unknown":
        sample.feed(TRIGGER, t, ambiguous=True)
    elif difference == "backwards":
        sample.feed(TRIGGER, t, delivered_at=t + 0.01)
    elif difference == "delivery":
        sample.feed(TRIGGER, t, delivered_at=t - 0.007)
    else:
        sample.feed(TRIGGER, t + 0.005, delivered_at=t)
    stats = sample.diagnostics()
    assert stats["window_resets"] == 1
    assert stats["ambiguous_deliveries"] == int(difference in ("unknown", "backwards"))
    assert stats["timing_candidates"] == stats["candidates_with_fast_processing"] == 0


def test_old_timeline_does_not_invent_reader_latency():
    sample = BdeTiming()
    sample.feed(TRIGGER, 100)
    stats = sample.diagnostics()
    assert stats["delivery_samples"] == stats["ambiguous_deliveries"] == 0
    assert stats["max_dispatch_delay_ms"] is None


@pytest.mark.parametrize("boundary", ["bundle", "interrupt", "gap", "lead", "corrupt"])
def test_candidate_runs_do_not_span_a_discontinuity(cycle, boundary):
    sample = BdeTiming()
    for i in range(6 * 98):
        sample.feed(cycle[i % 98], _time(i))
        sample.processed(0.001)
    assert sample.candidates == 2
    i = 6 * 98
    if boundary == "interrupt":
        sample.interrupt()
    if boundary == "bundle":
        sample.feed(cycle[0] + cycle[1], _time(i))
        i += 2
    if boundary == "corrupt":
        sample.feed(cycle[0][:-1] + bytes([cycle[0][-1] ^ 1]), _time(i))
        i += 1
    while sample.candidates < 4 and i < 13 * 98:
        offset = 0.5 if boundary == "gap" else 0.0
        if boundary == "lead" and i == 6 * 98:
            offset = 0.008
        sample.feed(cycle[i % 98], _time(i) + offset)
        sample.processed(0.001)
        i += 1
    stats = sample.diagnostics()
    assert stats["timing_candidates"] == stats["candidates_with_fast_processing"] == 4
    assert stats["longest_candidate_run"] == stats["longest_fast_candidate_run"] == 2


@pytest.mark.parametrize("event", ["bundle", "interrupt", "split", "gap", "corrupt"])
def test_discontinuities_do_not_lend_previous_windows(cycle, event):
    survey = BdeTiming()
    for i in range(392):
        survey.feed(cycle[i % 98], _time(i))
    if event == "bundle":
        survey.feed(cycle[0] + cycle[1], _time(392))
    if event == "interrupt":
        survey.interrupt()
        survey.feed(cycle[0], _time(392))
    if event == "split":
        survey.feed(cycle[0][:5], _time(392))
        survey.feed(cycle[0][5:], _time(392) + 0.001)
    if event == "gap":
        survey.processed(0.401)
        survey.feed(cycle[0], _time(392) + 0.5)
        stats = survey.diagnostics()
        assert stats["gaps_over_350ms"] == 1
        assert stats["processing_over_350ms"] == 1
        assert stats["max_processing_before_gap_ms"] == 401
        assert stats["max_gap_ms"] == 520
    if event == "corrupt":
        survey.feed(cycle[0][:-1] + bytes([cycle[0][-1] ^ 1]), _time(392))
    assert survey.candidates == 0
    assert survey.diagnostics()["window_resets"] == int(event in ("gap", "corrupt"))
