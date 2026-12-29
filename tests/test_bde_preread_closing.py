"""A final pre-read must leave time for a qualified SET on both clocks."""

from unittest.mock import call

import pytest

from custom_components.proxon_hesp.hesp.bde_transaction import BdeTransaction
from tests.test_bde_ha_boost_transitions import ACK, PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import BOOST, ECO3, NEXT, TRIGGER, frame, query, reply
from tests.test_bde_transaction_blocks import regular as regular
from tests.test_bde_window import _time


@pytest.mark.parametrize(
    ("wire_ns", "dispatch_ns", "valid"),
    [
        (72_000_000, 72_000_000, True),
        (95_000_000, 95_000_000, True),
        (71_999_999, 72_000_000, False),
        (72_000_000, 71_999_999, False),
        (95_000_001, 95_000_000, False),
        (95_000_000, 95_000_001, False),
    ],
)
@pytest.mark.usefixtures("regular")
def test_last_pre_read_needs_a_regular_close_on_each_clock(wire_ns, dispatch_ns, valid):
    action = BdeTransaction("eco_level", 2, _time(0), previous_level=3)
    frames = cycle(ECO3)
    start = 4 * 98
    for i in range(start):
        assert action.feed(frames[i % 98], _time(i)) is None
    # Dispatch follows the trigger's transport callback by one millisecond.
    at = _time(start)
    wire = at - 0.001
    assert action.feed(TRIGGER, at, delivered_at=wire) == query(0x196)
    assert action.feed(reply(0x196, 3), at + 0.021) is None
    close, delivered = at + dispatch_ns / 1e9, wire + wire_ns / 1e9
    if not valid:
        with pytest.raises(ValueError, match="pre-read"):
            action.feed(NEXT, close, delivered_at=delivered)
        with pytest.raises(ValueError, match="closed"):
            action.feed(frames[2], _time(start + 2))
        assert not action.write_attempted
        return
    assert action.feed(NEXT, close, delivered_at=delivered) is None
    for i in range(2, 98):
        assert action.feed(frames[i], _time(start + i)) is None
    assert action.feed(TRIGGER, _time(start + 98)) == frame("314000", 0x196, b"\x02\0")


async def test_second_boost_read_aborts_at_its_close_without_writing(change):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    at = 100 + change.turn * 4.9
    await change.receive(at, TRIGGER)
    change.expected.append(call(READ))
    await change.receive(at + 0.021, reply(0x19A, change.before.boost))
    assert not change.session.pending.done()
    await change.receive(at + 0.071, NEXT)
    assert change.session.pending is None or change.session.pending.done()
    await change.rejected()


async def test_last_trigger_before_eof_cannot_authorize_a_set(change):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    await change.rotation(change.before, READ, reply(0x19A, change.before.boost))
    await change.receive(100 + change.turn * 4.9, TRIGGER, final=True)
    assert change.writer.write.call_args_list == change.expected
    await change.rejected()


@pytest.mark.parametrize("delay", [0.066, 0.100])
def test_first_read_ack_and_final_readback_keep_wider_closing_limits(regular, delay):
    action = BdeTransaction("boost", True, _time(0))
    # After an irregular close the next three ordinary gaps must be clean.
    exchanges = {
        4: (PRESET, reply(0x195, 30)),
        8: (READ, reply(0x19A, False)),
        9: (frame("314000", 0x19A, b"\x01"), ACK),
        13: (READ, reply(0x19A, True)),
    }
    after = cycle(BOOST)
    for i in range(13 * 98 + 2):
        turn, pos = divmod(i, 98)
        at = _time(i)
        if turn in (4, 9, 13):
            if pos == 1:
                at = _time(i - 1) + delay
            elif pos == 2:
                at += 0.001  # Never coincide with a 100 ms close.
        request = action.feed((regular if turn < 9 else after)[pos], at)
        if pos == 0 and turn in exchanges:
            expected, response = exchanges[turn]
            assert request == expected
            assert action.feed(response, at + 0.021) is None
        else:
            assert request is None
    assert action.confirmed and action.write_attempted
