"""Use the real timing gate with synthetic, deliberately coalesced receives."""

import hashlib
from dataclasses import replace

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_transaction import BdeTransaction
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import BOOST, COMFORT, ECO3, frame, query, reply
from tests.test_bde_window import _time

CHANGED = frame("224000", 0x006C, bytes.fromhex("a7000000"))


@pytest.fixture
def regular(monkeypatch):
    frames = cycle(COMFORT)
    identities = b"".join(f[:-2] if f[0] == 0x10 else f[:8] for f in frames)
    monkeypatch.setattr(
        bde_window, "_SIGNATURE", hashlib.sha256(identities).hexdigest()
    )
    return frames


@pytest.mark.parametrize(
    ("key", "value", "state"),
    [
        ("mode", "eco_winter", COMFORT),
        ("eco_level", 2, ECO3),
        ("target", 20.5, COMFORT),
        ("boost", True, COMFORT),
    ],
)
def test_restored_valves_in_one_receive_cannot_hide_a_change(
    regular, key, value, state
):
    action = BdeTransaction(key, value, _time(0))
    frames = cycle(state)
    # This entire receive fits in one 4096-byte read. A last-value cache
    # sees only the regular 006C at the end of the next rotation.
    block = CHANGED + b"".join(frames[32:] + frames[:32])
    assert len(block) <= 4096 and block.endswith(regular[31])
    with pytest.raises(ValueError, match="valve"):
        action.feed(block, _time(0))
    with pytest.raises(ValueError, match="closed"):
        action.feed(frames[32], _time(1))
    assert not action.write_attempted


@pytest.mark.parametrize(
    "conflict", ["valve", "late_valve", "unknown_bits", "mode", "rpm", "none"]
)
def test_whole_block_checked_before_accepting_late_boost_echo(regular, conflict):
    action = BdeTransaction("boost", True, _time(0))
    exchanges = {
        4: (query(0x195), reply(0x195, 30)),
        5: (query(0x19A), reply(0x19A, False)),
        6: (frame("314000", 0x19A, b"\x01"), frame("13c000", 0x19A)),
        7: (query(0x19A), reply(0x19A, True)),
    }
    lagging = cycle(replace(BOOST, controller=3))
    final = cycle(BOOST)
    # 019A is already confirmed directly but the cyclic stage is still missing.
    stop = 7 * 98 + 31
    for i in range(stop):
        turn, pos = divmod(i, 98)
        frames = regular if turn < 6 else lagging if turn == 6 else final
        outgoing = action.feed(frames[pos], _time(i))
        if pos == 0 and turn in exchanges:
            expected, answer = exchanges[turn]
            assert outgoing == expected
            assert action.feed(answer, _time(i) + 0.021) is None
        else:
            assert outgoing is None
    assert action.write_attempted and action.missing_confirmation == "cyclic_values"
    if conflict == "valve":
        final[31] = CHANGED
    elif conflict == "unknown_bits":
        final[31] = frame("224000", 0x006C, bytes.fromhex("25000100"))
    elif conflict == "mode":
        final[59] = cycle(ECO3)[59]
    elif conflict == "rpm":
        final[34] = cycle(replace(BOOST, rpm=2200.0))[34]
    block = b"".join(final[31:77])
    if conflict == "late_valve":
        # A contradiction may also follow every otherwise confirming frame.
        block = b"".join(final[31:] + final[:31]) + CHANGED
    if conflict == "none":
        assert action.feed(block, _time(stop)) is None
        assert action.confirmed
        return
    with pytest.raises(ValueError):
        action.feed(block, _time(stop))
    assert not action.confirmed and action.confirmed_boost is None
    with pytest.raises(ValueError, match="closed"):
        action.feed(final[77], _time(stop + 1))
