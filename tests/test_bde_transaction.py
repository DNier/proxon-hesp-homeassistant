"""One-shot BDE commands on synthetic regular cycles. No gateway or sockets."""

import struct
from dataclasses import dataclass, replace

import pytest

from custom_components.proxon_hesp.hesp.bde_transaction import BdeTransaction
from custom_components.proxon_hesp.hesp.bde_window import BdeWindow
from custom_components.proxon_hesp.hesp.checksum import checksum


def frame(route, dp, data=b""):
    body = (
        bytes.fromhex(route) + dp.to_bytes(4, "little") + bytes([len(data) * 2]) + data
    )
    return body + checksum(body).to_bytes(2, "little")


def query(dp):
    return frame("104000", dp, b"\x01\x00")


def reply(dp, value):
    fmt = {0x191: "<H", 0x194: "<f", 0x195: "<B", 0x196: "<H", 0x19A: "<B"}[dp]
    return frame("124000", dp, struct.pack(fmt, value))


FILLER = frame("224000", 0x2D1, bytes(4))
TRIGGER = frame("224000", 0x2D9, bytes(4))
NEXT = frame("108000", 0x2DF, b"\x1c\x00")


@dataclass(frozen=True)
class State:
    mode: int = 3
    level: int = 3
    boost: bool = False
    target: float = 21.0
    rpm: float = 0.0
    controller: int | None = None

    def telemetry(self):
        demand = {1: 2500, 2: 4000, 3: 5200, 4: 10000}[self.level]
        status = {1: "0a100080", 2: "12100080", 3: "1a100080", 4: "22100080"}[
            self.controller or self.level
        ]
        return (
            (1.7, frame("224000", 0x51C, struct.pack("<f", self.rpm))),
            (2.58, frame("118000", 0x227, struct.pack("<f", self.target))),
            (2.88, frame("118000", 0x20A, struct.pack("<H", self.mode))),
            (3.3, frame("224000", 0x208, bytes.fromhex(status))),
            (
                3.38,
                frame("118000", 0x1F8, struct.pack("<I", 0x40 if self.boost else 0)),
            ),
            (3.48, frame("118000", 0xE1, struct.pack("<H", self.level))),
            (3.8, frame("224000", 0xD7, struct.pack("<ff", demand, demand))),
        )


COMFORT = State()
ECO3 = State(mode=2)
ECO2 = State(mode=2, level=2)
BOOST = State(level=4, boost=True)
COOLER = State(target=20.5)


@pytest.fixture(autouse=True)
def slots(monkeypatch):
    # Skip unrelated periodic frames. Keep the actual reply identity, length,
    # checksum, margin, and pending-window checks in the real frame parser.
    def regular(self, data):
        if data[:3] in (bytes.fromhex("124000"), bytes.fromhex("13c000")):
            raise ValueError("Unsolicited response")

    def timing(self, data, at):
        if data == TRIGGER:
            self._trigger = at
            self._ready = True

    monkeypatch.setattr(BdeWindow, "_regular", regular)
    monkeypatch.setattr(BdeWindow, "_timing", timing)


class Trace:
    def __init__(self, key, value):
        self.tx = BdeTransaction(
            key, value, 100.0, previous_level=5 - value if key == "eco_level" else None
        )
        self.now = 100.0

    def cycle(self, state, *, slot=True):
        # Fill omitted traffic with unrelated valid frames to keep the stream
        # continuous. Trigger opportunities are 4.9 seconds apart.
        cursor = 0.08
        for offset, data in (*state.telemetry(), (4.9, TRIGGER if slot else FILLER)):
            while offset - cursor > 0.3:
                cursor += 0.25
                assert self.tx.feed(FILLER, self.now + cursor) is None
            cursor = offset
            if offset == 4.9:
                self.now += offset
                return self.tx.feed(data, self.now)
            assert self.tx.feed(data, self.now + offset) is None

    def start(self, state):
        for _ in range(3):
            assert self.cycle(state, slot=False) is None
        return self.cycle(state)

    def answer(self, data):
        assert self.tx.feed(data, self.now + 0.021) is None
        assert not self.tx.confirmed
        assert self.tx.feed(NEXT, self.now + 0.080) is None

    def answer_boundary(self):
        assert self.tx.feed(NEXT, self.now + 0.080) is None


@pytest.mark.parametrize(
    ("key", "value", "before", "after", "dp", "initial", "requested"),
    [
        ("mode", "eco_winter", COMFORT, ECO3, 0x191, 3, 2),
        ("mode", "comfort", ECO3, COMFORT, 0x191, 2, 3),
        ("eco_level", 2, ECO3, ECO2, 0x196, 3, 2),
        ("eco_level", 3, ECO2, ECO3, 0x196, 2, 3),
        ("target", 20.5, COMFORT, COOLER, 0x194, 21.0, 20.5),
        ("target", 21.0, COOLER, COMFORT, 0x194, 20.5, 21.0),
        ("boost", True, COMFORT, BOOST, 0x19A, 0, 1),
        ("boost", False, BOOST, COMFORT, 0x19A, 1, 0),
    ],
)
def test_all_observed_transitions(key, value, before, after, dp, initial, requested):
    trace = Trace(key, value)
    out = trace.start(before)
    if key in ("mode", "boost"):
        check, expected = (0x196, 3) if key == "mode" else (0x195, 30)
        assert out == query(check)
        trace.answer(reply(check, expected))
        out = trace.cycle(before)
    assert out == query(dp)
    trace.answer(reply(dp, initial))
    assert not trace.tx.write_attempted
    assert trace.cycle(before) == frame("314000", dp, reply(dp, requested)[8:-2])
    assert trace.tx.write_attempted
    assert trace.tx.missing_confirmation == "acknowledgement"
    trace.answer(frame("13c000", dp))
    assert trace.tx.missing_confirmation == "cyclic_values"
    assert not trace.tx.confirmed
    if key == "boost":
        assert trace.cycle(replace(after, controller=before.level)) == query(dp)
        assert trace.tx.missing_confirmation == "readback"
        trace.answer(reply(dp, requested))
        assert not trace.tx.confirmed
        assert trace.tx.missing_confirmation == "cyclic_values"
        # Wait for 0208 and the following demand and drive without querying again.
        cursor = 0.08
        for offset, raw in after.telemetry():
            while offset - cursor > 0.3:
                cursor += 0.25
                assert trace.tx.feed(FILLER, trace.now + cursor) is None
            cursor = offset
            assert trace.tx.feed(raw, trace.now + offset) is None
            if raw[3:5] == bytes.fromhex("d700"):
                break
            assert not trace.tx.confirmed
        assert trace.tx.confirmed
        assert trace.tx.missing_confirmation is None
        return
    if key == "eco_level":
        # The 0208 reply lags the request by one cycle in the captures.
        assert trace.cycle(replace(after, controller=before.level)) is None
        assert not trace.tx.confirmed
        trace.answer_boundary()
    assert trace.cycle(after) == query(dp)
    trace.answer(reply(dp, requested))
    assert trace.tx.confirmed


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("mode", "eco_summer"),
        ("mode", 3),
        ("eco_level", 0),
        ("eco_level", 5),
        ("eco_level", "2"),
        ("eco_level", True),
        ("target", 20.0),
        ("target", 21.5),
        ("target", float("nan")),
        ("boost", 1),
        ("boost", "on"),
        ("duration", 30),
        ("019D", 3),
        ("controller", 3),
    ],
)
def test_reject_unsupported_request(key, value):
    with pytest.raises(ValueError):
        BdeTransaction(key, value, 100.0)


@pytest.mark.parametrize(
    ("key", "value", "before", "invalid"),
    [
        ("mode", "eco_winter", COMFORT, reply(0x196, 2)),
        ("boost", True, COMFORT, reply(0x195, 61)),
        ("eco_level", 2, ECO3, reply(0x196, 2)),
        ("target", 20.5, COMFORT, reply(0x194, 20.5)),
    ],
)
def test_conflicting_precheck_never_writes(key, value, before, invalid):
    trace = Trace(key, value)
    assert trace.start(before) == query(int.from_bytes(invalid[3:7], "little"))
    with pytest.raises(ValueError):
        trace.answer(invalid)
    assert not trace.tx.write_attempted


def test_manual_change_between_pre_read_and_set():
    trace = Trace("eco_level", 2)
    assert trace.start(ECO3) == query(0x196)
    trace.answer(reply(0x196, 3))
    with pytest.raises(ValueError):
        trace.cycle(COMFORT)
    assert not trace.tx.write_attempted


@pytest.mark.parametrize("bad", ["missing", "wrong_point", "wrong_value", "bad_crc"])
def test_failed_set_or_readback_is_never_confirmed(bad):
    trace = Trace("eco_level", 2)
    assert trace.start(ECO3) == query(0x196)
    trace.answer(reply(0x196, 3))
    assert trace.cycle(ECO3) == frame("314000", 0x196, b"\x02\x00")
    with pytest.raises(ValueError):
        if bad == "missing":
            trace.answer_boundary()
        elif bad == "wrong_point":
            trace.answer(frame("13c000", 0x191))
        else:
            trace.answer(frame("13c000", 0x196))
            assert trace.cycle(ECO2) == query(0x196)
            final = reply(0x196, 2)
            trace.answer(
                reply(0x196, 3)
                if bad == "wrong_value"
                else final[:-1] + bytes([final[-1] ^ 1])
            )
    assert trace.tx.write_attempted and not trace.tx.confirmed


@pytest.mark.parametrize(
    ("key", "value", "before"),
    [
        ("mode", "eco_winter", BOOST),
        ("mode", "comfort", ECO2),
        ("boost", True, ECO3),
        ("target", 20.5, BOOST),
        ("target", 20.5, replace(COMFORT, rpm=2200.0)),
        ("eco_level", 2, COMFORT),
        ("eco_level", 2, replace(ECO3, controller=2)),
    ],
)
def test_incompatible_initial_context_blocks_even_a_read(key, value, before):
    trace = Trace(key, value)
    with pytest.raises(ValueError):
        trace.start(before)
    assert not trace.tx.write_attempted


def test_prerequisites_must_still_be_fresh_at_the_slot():
    trace = Trace("mode", "eco_winter")
    assert trace.start(COMFORT) == query(0x196)
    trace.answer(reply(0x196, 3))
    for _ in range(6):
        assert trace.cycle(COMFORT, slot=False) is None
    with pytest.raises(ValueError, match="prerequisite"):
        trace.cycle(COMFORT)
    assert not trace.tx.write_attempted


def test_expired_pre_read_prevents_write_without_retry():
    trace = Trace("target", 20.5)
    assert trace.start(COMFORT) == query(0x194)
    trace.answer(reply(0x194, 21.0))
    for _ in range(2):
        assert trace.cycle(COMFORT, slot=False) is None
    with pytest.raises(ValueError, match="pre-read"):
        trace.cycle(COMFORT)
    assert not trace.tx.write_attempted


def test_ack_without_forwarding_expires_without_a_second_write():
    trace = Trace("eco_level", 2)
    assert trace.start(ECO3) == query(0x196)
    trace.answer(reply(0x196, 3))
    assert trace.cycle(ECO3) == frame("314000", 0x196, b"\x02\x00")
    trace.answer(frame("13c000", 0x196))
    for _ in range(4):
        assert trace.cycle(ECO3) is None
        trace.answer_boundary()
    with pytest.raises(ValueError, match="confirmation"):
        trace.cycle(ECO3)
    assert trace.tx.write_attempted and not trace.tx.confirmed


def test_late_manual_reversal_does_not_trigger_a_corrective_write():
    trace = Trace("eco_level", 2)
    assert trace.start(ECO3) == query(0x196)
    trace.answer(reply(0x196, 3))
    assert trace.cycle(ECO3) == frame("314000", 0x196, b"\x02\x00")
    trace.answer(frame("13c000", 0x196))
    assert trace.cycle(ECO2, slot=False) is None
    with pytest.raises(ValueError):
        trace.cycle(ECO3)
    assert trace.tx.write_attempted and not trace.tx.confirmed


def test_slot_alone_cannot_skip_three_baseline_observations():
    trace = Trace("target", 20.5)
    for _ in range(2):
        assert trace.cycle(COMFORT) is None
        trace.answer_boundary()
    assert trace.cycle(COMFORT) == query(0x194)
    assert not trace.tx.write_attempted


def test_ambiguous_reply_closes_action_without_writing():
    trace = Trace("eco_level", 2)
    assert trace.start(ECO3) == query(0x196)
    with pytest.raises(ValueError, match="Ambiguous"):
        trace.tx.feed(reply(0x196, 3) + NEXT, trace.now + 0.08)
    with pytest.raises(ValueError, match="closed"):
        trace.tx.feed(TRIGGER, trace.now + 0.1)
    assert not trace.tx.write_attempted


def test_late_slot_rejects_even_the_first_read_when_set_is_impossible():
    trace = Trace("target", 20.5)
    for _ in range(12):
        assert trace.cycle(COMFORT, slot=False) is None
    with pytest.raises(ValueError, match="time left"):
        trace.cycle(COMFORT)
    assert not trace.tx.write_attempted


def test_late_slot_must_leave_time_for_independent_confirmation():
    trace = Trace("target", 20.5)
    for _ in range(3):
        assert trace.cycle(COMFORT, slot=False) is None
    # The earliest next rotation would fit, but the actual one is later.
    trace.tx.deadline = trace.now + 4.9 + 4.75 + 22
    assert trace.cycle(COMFORT) == query(0x194)
    trace.answer(reply(0x194, 21.0))
    with pytest.raises(ValueError, match="time left"):
        trace.cycle(COMFORT)
    assert not trace.tx.write_attempted


def _acknowledged_target():
    trace = Trace("target", 20.5)
    assert trace.start(COMFORT) == query(0x194)
    trace.answer(reply(0x194, 21.0))
    assert trace.cycle(COMFORT) == frame("314000", 0x194, struct.pack("<f", 20.5))
    trace.answer(frame("13c000", 0x194))
    return trace


def test_late_single_readback_requires_cyclic_echo_and_exact_direct_reply():
    trace = _acknowledged_target()
    for _ in range(9):
        assert trace.cycle(COOLER, slot=False) is None
        assert not trace.tx.confirmed
    # 49 seconds after SET, still inside both deadlines.
    assert trace.cycle(COOLER) == query(0x194)
    trace.answer(reply(0x194, 20.5))
    assert trace.tx.confirmed


@pytest.mark.parametrize("adjustment", [0.0, 0.000001])
def test_last_possible_readback_needs_a_full_closing_interval(adjustment):
    trace = _acknowledged_target()
    # Even the earliest possible 02DF must fit inside the overall deadline.
    trace.tx.deadline = trace.now + 4.9 + 0.066 + adjustment
    if not adjustment:
        with pytest.raises(ValueError, match="time left"):
            trace.cycle(COOLER)
        assert trace.tx.missing_confirmation == "readback"
    else:
        assert trace.cycle(COOLER) == query(0x194)
        trace.tx.feed(reply(0x194, 20.5), trace.now + 0.021)
        trace.tx.feed(NEXT, trace.now + 0.066)
        assert trace.tx.confirmed


def test_late_readback_expires_even_with_uninterrupted_echo():
    trace = _acknowledged_target()
    for _ in range(10):
        assert trace.cycle(COOLER, slot=False) is None
    with pytest.raises(ValueError, match="confirmation"):
        trace.cycle(COOLER)
    assert not trace.tx.confirmed


def test_change_during_extended_wait_blocks_readback():
    trace = _acknowledged_target()
    for _ in range(5):
        assert trace.cycle(COOLER, slot=False) is None
    with pytest.raises(ValueError, match="Unexpected change"):
        trace.cycle(COMFORT)
    assert not trace.tx.confirmed


@pytest.mark.parametrize("room", [float("nan"), float("inf"), -99.0, -20.01, 60.01])
def test_invalid_room_reading_after_precheck_aborts_target(room):
    trace = Trace("target", 20.5)
    assert trace.start(COMFORT) == query(0x194)
    trace.answer(reply(0x194, 21.0))
    sample = frame("118000", 0x226, struct.pack("<f", room))
    with pytest.raises(ValueError, match="room temperature"):
        trace.tx.feed(sample, trace.now + 0.10)
    assert not trace.tx.write_attempted
    with pytest.raises(ValueError, match="closed"):
        trace.cycle(COMFORT)


@pytest.mark.parametrize("desired", [True, False])
def test_unqualified_boost_flag_cannot_supply_or_bridge_an_echo(desired):
    from custom_components.proxon_hesp.hesp.bde_transaction import FeedbackMismatch

    before = COMFORT if desired else BOOST
    trace = Trace("boost", desired)
    assert trace.start(before) == query(0x195)
    trace.answer(reply(0x195, 30))
    assert trace.cycle(before) == query(0x19A)
    trace.answer(reply(0x19A, not desired))
    assert trace.cycle(before) == frame("314000", 0x19A, bytes([desired]))
    trace.answer(frame("13c000", 0x19A))
    unknown = frame("118000", 0x01F8, b"\xff" * 4)
    matching = frame("118000", 0x01F8, bytes([64 if desired else 0, 0, 0, 0]))
    with pytest.raises(FeedbackMismatch) as err:
        trace.tx.feed(unknown + matching, trace.now + 0.1)
    assert err.value.field == "boost"
    assert not trace.tx.confirmed
