"""A later disturbance must invalidate an already completed PTC comparison."""

import asyncio

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_ptc import PtcObservation
from tests.test_bde_ha_replay import replay
from tests.test_bde_ptc import trial as trial
from tests.test_bde_transaction import COMFORT, frame


def _feed(rx, exchanges):
    for exchange in exchanges:
        for at, raw in exchange.frames:
            rx.receive(raw, at / 1e9)


@pytest.fixture
def observed(trial):
    rx = PtcObservation()
    _feed(rx, trial[:2])
    assert rx.snapshot(9.8, 30)["value_at_readback"] is True
    return rx


def _regular(exchange):
    """Regular stream without the external client's inserted reply."""
    return (exchange.frames[0], *exchange.frames[2:])


@pytest.mark.parametrize(
    "word",
    [
        frame("13c000", 0x023F),
        frame("124000", 0x023F, bytes(2)),
        frame("124000", 0x028F, bytes(2)),
    ],
)
@pytest.mark.parametrize("fault", ["split", "bundle", "corrupt", "missing"])
def test_hidden_intervention_discards_completed_pair(observed, trial, word, fault):
    (_, trigger), (_, close) = _regular(trial[2])[:2]
    if fault == "bundle":
        observed.receive(trigger + word, 9.822)
    else:
        observed.receive(trigger, 9.8)
        if fault == "split":
            observed.receive(word[:1], 9.822)
            assert observed.snapshot(9.822, 30) is None
            observed.receive(word[1:], 9.823)
        elif fault == "corrupt":
            observed.receive(bytes([word[0] ^ 1]) + word[1:], 9.822)
        else:
            observed.receive(word, None)
    observed.receive(close, 9.88)
    assert observed.snapshot(9.88, 30) is None


@pytest.mark.parametrize("position", [31, 34, 45, 47, 53, 59, 61, 66, 67, 69, 76])
def test_changed_context_and_return_do_not_restore_old_value(observed, trial, position):
    data = _regular(trial[2])
    for at, raw in data[:position]:
        observed.receive(raw, at / 1e9)
    at, raw = data[position]
    assert observed.snapshot(at / 1e9, 30) is not None
    bit = 0x40 if position == 67 else 1  # 01F8 intensive ventilation
    payload = bytes([raw[8] ^ bit]) + raw[9:-2]
    changed = frame(raw[:3].hex(), int.from_bytes(raw[3:7], "little"), payload)
    observed.receive(changed, at / 1e9)
    assert observed.snapshot(at / 1e9, 30) is None
    for stamp, raw in (*data[position + 1 :], *_regular(trial[3])):
        observed.receive(raw, stamp / 1e9)
    assert observed.snapshot(19.6, 30) is None


@pytest.mark.parametrize(
    ("ms", "valid"), [(4740, False), (4750, True), (5050, True), (5060, False)]
)
def test_held_pair_requires_regular_start_intervals(observed, trial, ms, valid):
    # Rescale an ordinary cycle *after* the comparison. Regular 02DF is
    # still on time and no single gap is anywhere near the 350 ms limit.
    frames = _regular(trial[2])
    start, trigger = frames[0]
    for at, raw in frames:
        observed.receive(raw, (start + (at - start) * ms // 4900) / 1e9)
    end = start / 1e9 + ms / 1000
    assert observed.snapshot(end, 30) is not None
    observed.receive(trigger, end)
    assert (observed.snapshot(end, 30) is not None) is valid


@pytest.mark.parametrize(
    ("ms", "valid"), [(71, False), (72, True), (95, True), (96, False)]
)
def test_no_ordinary_close_outside_receive_window(observed, trial, ms, valid):
    (_, trigger), (_, close) = _regular(trial[2])[:2]
    observed.receive(trigger, 9.8)
    observed.receive(close, 9.8 + ms / 1000)
    assert (observed.snapshot(10, 30) is not None) is valid


@pytest.mark.parametrize(
    ("ms", "valid"), [(-1, False), (0, False), (350, True), (351, False)]
)
def test_time_discontinuity_after_pair(observed, trial, ms, valid):
    (_, trigger), (_, close), (_, third) = _regular(trial[2])[:3]
    observed.receive(trigger, 9.8)
    observed.receive(close, 9.88)
    observed.receive(third, 9.88 + ms / 1000)
    assert (observed.snapshot(10.3, 30) is not None) is valid


def test_ordinary_cycles_keep_original_age_then_fresh_pair_replaces_it(observed, trial):
    for position, (at, raw) in enumerate(_regular(trial[2])):
        if position == 2:  # unrelated synthetic reading
            raw = frame("224000", 0x3002, b"\x07")
        observed.receive(raw, at / 1e9)
    assert observed.snapshot(14.7, 30) == {
        "value_at_readback": True,
        "023f_age_seconds": 14,
        "028f_age_seconds": 9,
    }
    _feed(observed, trial[3:4])
    assert observed.snapshot(19.6, 30) is None
    _feed(observed, trial[4:5])
    assert observed.snapshot(24.5, 30)["value_at_readback"] is False


def test_held_pair_never_extends_its_original_deadline(observed, trial):
    for exchange in trial[2:]:
        for at, raw in _regular(exchange):
            now = at / 1e9
            observed.receive(raw, now)
            assert (observed.snapshot(now, 60) is not None) is (now < 30.022)


@pytest.mark.parametrize("continued", [False, True])
def test_snapshot_cannot_predate_its_last_supporting_frame(observed, trial, continued):
    end = trial[1].frames[-1][0]
    if continued:
        for end, raw in _regular(trial[2]):
            observed.receive(raw, end / 1e9)
    assert observed.snapshot(end / 1e9, 30) is not None
    assert observed.snapshot((end - 1) / 1e9, 30) is None


def test_snapshot_exact_age_boundary_uses_monotonic_ns(trial):
    observed = PtcObservation()
    # In binary floating point 130.003 - 100.003 is slightly below 30.
    for rotation in trial[:2]:
        for at, raw in rotation.frames:
            observed.receive(raw, (at + 99_981_000_000) / 1e9)
    assert observed.snapshot(130.002999999, 30)["023f_age_seconds"] == 29
    assert observed.snapshot(130.003, 30) is None


@pytest.mark.parametrize("event", ["regular", "ack", "eof"])
async def test_ptc_diagnostic_waits_for_receiver(hass, monkeypatch, trial, event):
    fingerprint = bde_window._SIGNATURE
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        monkeypatch.setattr(bde_window, "_SIGNATURE", fingerprint)
        for exchange in trial[:2]:
            for at, raw in exchange.frames:
                await receive(101 + at / 1e9, raw)
        diagnostic = session.runtime.diagnostics
        assert diagnostic()["bde_ptc_pair"]["value_at_readback"] is True
        (start, trigger), (at, ack) = trial[2].frames[:2]
        if event == "ack":
            await receive(101 + start / 1e9, trigger)

        # Bytes or EOF delivered, but the receiver coroutine has not run yet.
        queued = []
        asyncio.get_running_loop().call_soon(
            lambda: queued.append(diagnostic()["bde_ptc_pair"])
        )
        incoming = {"regular": trigger, "ack": ack, "eof": None}[event]
        await receive(101 + (at if event == "ack" else start) / 1e9, incoming)
        assert queued == [None]
        pair = diagnostic()["bde_ptc_pair"]
        if event == "regular":
            assert pair["value_at_readback"] is True
        else:
            assert pair is None
        writer.write.assert_not_called()


async def test_bundled_ack_clears_ha_diagnostic_until_next_pair(
    hass, monkeypatch, trial
):
    fingerprint = bde_window._SIGNATURE
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        monkeypatch.setattr(bde_window, "_SIGNATURE", fingerprint)
        for exchange in trial[:2]:
            for at, raw in exchange.frames:
                await receive(101 + at / 1e9, raw)
        diagnostic = session.runtime.diagnostics
        assert diagnostic()["bde_ptc_pair"]["value_at_readback"] is True
        (_, trigger), (at, ack) = trial[2].frames[:2]
        await receive(101 + at / 1e9, trigger + ack)
        assert diagnostic()["bde_ptc_pair"] is None
        for at, raw in trial[2].frames[2:]:
            await receive(101 + at / 1e9, raw)
        for exchange in trial[3:5]:
            for at, raw in exchange.frames:
                await receive(101 + at / 1e9, raw)
        assert diagnostic()["bde_ptc_pair"]["value_at_readback"] is False
        writer.write.assert_not_called()
