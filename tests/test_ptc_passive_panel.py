"""Reproduce the difference between two matching values and one panel trace."""

import asyncio

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_ptc import PtcObservation
from tests.test_bde_ha_replay import replay
from tests.test_bde_ptc import trial as trial
from tests.test_bde_transaction import COMFORT, TRIGGER, frame
from tests.test_ptc_panel_trace import PERIOD, _change_frame, _sequence, _shift


def _feed(rx, exchanges):
    for item in exchanges:
        for at, raw in item.frames:
            rx.receive(raw, at / 1e9)


@pytest.mark.parametrize("ptc", [True, False])
def test_comparison_expires_from_first_mode_answer_not_last_word(trial, ptc):
    rows = _sequence(trial, not ptc)
    sample = PtcObservation()
    _feed(sample, rows[:4])
    assert sample.snapshot(19.6, 30)["value_at_readback"] is ptc
    assert sample.permission_comparison(19.6, 30) is None
    sample.receive(TRIGGER, 19.6)
    assert sample.permission_comparison(19.6, 30)["ptc"] is ptc
    assert sample.permission_comparison(19.6, 15) is None
    # Keep observing the ordinary rotations, without another direct reply.
    for row in rows[4:7]:
        for i, (stamp, raw) in enumerate(row.frames):
            if i == 1 or stamp <= 4 * PERIOD or stamp > 30_000_000_000:
                continue
            sample.receive(raw, stamp / 1e9)
    assert sample.permission_comparison(30.021999999, 30)["0191_age_seconds"] == 29
    assert sample.permission_comparison(30.022, 30) is None
    assert sample.snapshot(30.022, 30)["value_at_readback"] is ptc


@pytest.mark.parametrize("index", range(4))
@pytest.mark.parametrize(
    "fault", ["wrong_value", "split", "bundle", "late", "corrupt", "missing_cycle"]
)
def test_any_unreliable_rotation_prevents_a_joint_reading(trial, index, fault):
    items = list(_sequence(trial, False)[:4])
    rx = PtcObservation()
    for pos, entry in enumerate(items):
        delay = PERIOD if fault == "missing_cycle" and pos > index else 0
        for i, (stamp, raw) in enumerate(entry.frames):
            if pos == index:
                if fault == "bundle" and i == 2:
                    continue
                if i == 1:
                    if fault == "wrong_value":
                        raw = frame("124000", entry.address, bytes(2))
                    elif fault == "split":
                        rx.receive(raw[:7], stamp / 1e9)
                        raw = raw[7:]
                    elif fault == "bundle":
                        raw += entry.frames[2][1]
                    elif fault == "late":
                        stamp = entry.frames[0][0] + 60_000_000
                    elif fault == "corrupt":
                        raw = raw[:-1] + bytes([raw[-1] ^ 1])
            rx.receive(raw, (stamp + delay) / 1e9)
    close = 24.5 if fault == "missing_cycle" else 19.6
    rx.receive(TRIGGER, close)
    assert rx.permission_comparison(close, 30) is None
    if index < 2:
        assert rx.snapshot(close, 30)["value_at_readback"] is True
    # A new complete sequence may qualify on its own.
    rx.receive(frame("13c000", 0x023F), close + 0.022)
    _feed(rx, [_shift(row, 30_000_000_000) for row in _sequence(trial, True)[:4]])
    rx.receive(TRIGGER, 49.6)
    assert rx.permission_comparison(49.6, 30)["ptc"] is False


@pytest.mark.parametrize("position", [0, 1, 2, 3])
@pytest.mark.parametrize("index", [60, 62])
def test_cyclic_eco_or_cooling_disagreement_breaks_joint_trace(trial, position, index):
    items = list(_sequence(trial, False)[:4])
    word = frame("118000", 0x020A if index == 60 else 0x022C, bytes(2))
    items[position] = _change_frame(items[position], index, word)
    rx = PtcObservation()
    _feed(rx, items)
    rx.receive(TRIGGER, 19.6)
    assert rx.permission_comparison(19.6, 30) is None


def test_cooling_must_be_bracketed_even_with_an_intact_pair(trial):
    items = list(_sequence(trial, False)[:4])
    row = items[1]
    frames = list(row.frames)
    mode_at = frames[60][0]
    for i in range(61, 72):
        delta = 250_000_000 if i == 61 else 500_000_001 + (i - 62) * 10_000_000
        frames[i] = mode_at + delta, frames[i][1]
    items[1] = row._replace(frames=tuple(frames))
    rx = PtcObservation()
    _feed(rx, items)
    rx.receive(TRIGGER, 19.6)
    assert rx.snapshot(19.6, 30)["value_at_readback"] is True
    assert rx.permission_comparison(19.6, 30) is None


@pytest.mark.parametrize(
    "event", ["normal", "missing_mode", "lost_cycle", "eof", "binding", "ack"]
)
async def test_joint_diagnostic_needs_a_single_continuous_trace(
    hass, monkeypatch, trial, event
):
    fingerprint = bde_window._SIGNATURE
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        monkeypatch.setattr(bde_window, "_SIGNATURE", fingerprint)
        runtime = session.runtime
        rows = _sequence(trial, False)
        delay = PERIOD if event == "lost_cycle" else 0
        for index, item in enumerate(rows[:4]):
            for position, (at, raw) in enumerate(item.frames):
                if event == "missing_mode" and index == 0 and position == 1:
                    continue
                await receive(101 + (at + (delay if index >= 2 else 0)) / 1e9, raw)
        assert runtime.diagnostics()["bde_permission_comparison"] is None
        now = 101 + (4 * PERIOD + delay) / 1e9
        await receive(now, TRIGGER)
        report = runtime.diagnostics()
        assert report["bde_cooling"]["comfort_selection_at_readback"] is True
        assert report["bde_ptc_pair"]["value_at_readback"] is True
        sample = report["bde_permission_comparison"]
        if event in ("missing_mode", "lost_cycle"):
            assert sample is None
        else:
            assert sample == {
                "mode": "comfort",
                "cooling": True,
                "ptc": True,
                "0191_age_seconds": 19,
                "022a_age_seconds": 14,
                "023f_age_seconds": 9,
                "028f_age_seconds": 4,
            }
        if event == "binding":
            runtime.configure_p2_reference_display(False)
            runtime.configure_p2_reference_display(True)
            assert runtime.diagnostics()["bde_permission_comparison"] is None
        if event in ("normal", "ack", "eof"):
            queued = []
            asyncio.get_running_loop().call_soon(
                lambda: queued.append(
                    runtime.diagnostics()["bde_permission_comparison"]
                )
            )
            following = {
                "normal": rows[4].frames[2][1],
                "ack": rows[4].frames[1][1],
                "eof": None,
            }
            await receive(
                now + (0.08 if event == "normal" else 0.022), following[event]
            )
            assert queued == [None]
            assert runtime.diagnostics()["bde_permission_comparison"] == (
                sample if event == "normal" else None
            )
        assert session.attempted == 0 and session.journal.record is None
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
