"""Receive-only synthetic P2 timing tests. No captured installation streams."""

import hashlib

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_window import BdeWindow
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
@pytest.mark.parametrize("index", [99, 197, 295, 292, 390, 391, 392])
def test_three_consistent_intervals_and_pristine_lead_ins(cycle, delta, index):
    gate = BdeWindow()
    _feed(gate, cycle, 0, index)
    gate.feed(cycle[index % 98], _time(index) + delta)
    _feed(gate, cycle, index + 1, 393)
    assert not gate.ready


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
    _feed(qualified, cycle, 490, 589)
    assert not qualified.ready
    with pytest.raises(ValueError, match="qualified"):
        qualified.expect(ACK[:8])
