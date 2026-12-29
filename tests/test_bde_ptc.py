"""Synthetic P2 rotations for the external Comfort permission experiment."""

import hashlib

import pytest

from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeRejected,
    PanelSettings,
    plan_change,
)
from custom_components.proxon_hesp.hesp.bde_ptc import (
    PtcExchange,
    PtcObservation,
    review_ptc_baseline,
    review_ptc_change,
)
from custom_components.proxon_hesp.hesp.bde_transaction import BdeTransaction
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import COMFORT, frame


@pytest.fixture
def trial(monkeypatch):
    regular = cycle(COMFORT)
    regular[61] = frame("118000", 0x022C, b"\x01\0")
    regular[45] = frame("118007", 0x0191, bytes(2))
    regular[47] = frame("118000", 0x03B6, bytes(4))
    identities = b"".join(f[:-2] if f[0] == 0x10 else f[:8] for f in regular)
    monkeypatch.setattr(
        bde_window, "_SIGNATURE", hashlib.sha256(identities).hexdigest()
    )
    exchanges = []
    for i, (address, value, answer) in enumerate(
        (
            (0x023F, None, 1),
            (0x028F, None, 1),
            (0x023F, False, None),
            (0x023F, None, 0),
            (0x028F, None, 0),
            (0x023F, True, None),
            (0x023F, None, 1),
            (0x028F, None, 1),
        )
    ):
        start = i * 4_900_000_000
        reply = (
            frame("13c000", address)
            if answer is None
            else frame("124000", address, answer.to_bytes(2, "little"))
        )
        frames = [
            (start + (j // 2 * 100 + j % 2 * 80) * 1_000_000, data)
            for j, data in enumerate(regular)
        ]
        frames.insert(1, (start + 22_000_000, reply))
        exchanges.append(
            PtcExchange("one", address, value, start + 500_000, tuple(frames), 700_000)
        )
    return tuple(exchanges)


def test_off_and_restoration_share_two_reads_without_authorizing_ha(trial):
    assert review_ptc_change(trial[:5], requested=False) == PanelSettings(
        "comfort", ptc=False
    )
    assert review_ptc_change(trial[3:], requested=True) == PanelSettings(
        "comfort", ptc=True
    )
    with pytest.raises(ModeRejected, match="unverified"):
        plan_change(
            PanelSettings("comfort", True, True), {"ptc": False}, {"ptc"}, verified={}
        )
    with pytest.raises(ValueError, match="Invalid BDE request"):
        BdeTransaction("ptc", False, 0.0)


@pytest.mark.parametrize("cut", range(5))
def test_incomplete_including_ack_only_stays_unknown(trial, cut):
    assert review_ptc_change(trial[:cut], requested=False) is None


@pytest.mark.parametrize("index", range(5))
@pytest.mark.parametrize("fault", ["connection", "late", "early", "checksum", "gap"])
def test_require_fresh_individually_correlated_answers(trial, index, fault):
    original = trial[index]
    frames = list(original.frames)
    when, reply = frames[1]
    if fault == "connection":
        replacement = original._replace(connection="other")
    elif fault == "late":
        replacement = original._replace(attempted_ns=when)
    elif fault == "early":
        replacement = original._replace(attempted_ns=frames[0][0] - 1)
    else:
        if fault == "checksum":
            frames[1] = (when, reply[:-1] + bytes([reply[-1] ^ 1]))
        else:
            del frames[2]
        replacement = original._replace(frames=tuple(frames))
    changed = trial[:index] + (replacement,) + trial[index + 1 : 5]
    assert review_ptc_change(changed, requested=False) is None


@pytest.mark.parametrize(
    ("index", "position", "data"),
    [
        (0, 1, frame("124000", 0x023F, b"\0\0")),
        (1, 1, frame("124000", 0x028F, b"\0\0")),
        (2, 1, frame("13c000", 0x028F)),
        (2, 1, frame("13c000", 0x023F, b"\0\0")),
        (3, 1, frame("124000", 0x023F, b"\x01\0")),
        (4, 1, frame("124000", 0x028F, b"\x01\0")),
        (4, 1, frame("124000", 0x023F, b"\0\0")),
        (4, 1, frame("118000", 0x028F, b"\0\0")),
        (4, 1, frame("124000", 0x028F, b"\0\x01")),
        (3, 62, frame("118000", 0x022C, b"\0\0")),
        (2, 35, frame("224000", 0x051C, b"\0\0\x80\x3f")),
        (1, 60, frame("118000", 0x020A, b"\x02\0")),
        (0, 54, frame("118000", 0x0227, b"\0\0\xa4\x41")),
        (4, 70, frame("118000", 0x00E1, b"\x04\0")),
        (4, 68, frame("118000", 0x01F8, b"\x40\0\0\0")),
        (0, 32, frame("224000", 0x006C, bytes(4))),
        (1, 67, frame("224000", 0x0208, bytes(4))),
        (2, 77, frame("224000", 0x00D7, bytes(8))),
        (3, 46, frame("118007", 0x0191, b"\x01\0")),
        (4, 48, frame("118000", 0x03B6, b"\x01\0\0\0")),
    ],
)
def test_invalid_or_contradictory_evidence(trial, index, position, data):
    parts = list(trial[:5])
    frames = list(parts[index].frames)
    frames[position] = (frames[position][0], data)
    parts[index] = parts[index]._replace(frames=tuple(frames))
    assert review_ptc_change(tuple(parts), requested=False) is None


def test_preflight_requires_next_isolated_trigger_on_same_connection(trial):
    pair = trial[:2]
    at, data = trial[2].frames[0]
    for connection, trigger in (
        ("other", (at, data)),
        ("one", None),
        ("one", trial[1].frames[0]),
        ("one", trial[3].frames[0]),
        ("one", (at, trial[2].frames[1][1])),
        ("one", (at, data + data)),
        ("one", (at, data[:-1])),
        ("one", (at, data[:-1] + bytes([data[-1] ^ 1]))),
        ("one", (at + 150_000_001, data)),
        ("one", (pair[1].frames[-1][0], data)),
    ):
        assert review_ptc_baseline(pair, connection=connection, trigger=trigger) is None
    for items in ((), pair[::-1], trial[:3], trial[1:3]):
        assert review_ptc_baseline(items, connection="one", trigger=(at, data)) is None


@pytest.mark.parametrize("index", range(5))
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_reply_must_follow_completed_handoff(trial, index, offset):
    part = trial[index]
    frames = list(part.frames)
    frames[1] = (frames[0][0] + part.total_ns + offset, frames[1][1])
    changed = part._replace(frames=tuple(frames))
    trace = (*trial[:index], changed, *trial[index + 1 : 5])
    assert (review_ptc_change(trace, requested=False) is not None) == (offset > 0)


def test_wrong_target_setting_or_reused_exchange(trial):
    before, control, attempt, first, second = trial[:5]
    for invalid in (
        attempt._replace(address=0x028F),
        attempt._replace(setting=True),
        attempt._replace(setting=0),
        trial[5],
    ):
        parts = (before, control, invalid, first, second)
        assert review_ptc_change(parts, requested=False) is None
    assert review_ptc_change(trial[:5], requested=True) is None
    assert review_ptc_change(trial[:5], requested=0) is None
    assert review_ptc_change(trial[:5] + (second,), requested=False) is None


@pytest.mark.parametrize(
    ("position", "offset_ms"),
    [(1, 60), (2, 65), (2, 70), (2, 96), (2, 101), (3, 80)],
)
def test_stale_reply_or_invalid_window_cannot_confirm(trial, position, offset_ms):
    last = trial[4]
    frames = list(last.frames)
    frames[position] = (
        frames[0][0] + offset_ms * 1_000_000,
        frames[position][1],
    )
    trace = (*trial[:4], last._replace(frames=tuple(frames)))
    assert review_ptc_change(trace, requested=False) is None


@pytest.mark.parametrize(
    "duration_ns,possible",
    [
        (2_500_000_000, False),
        (4_399_999_999, False),
        (4_400_000_000, True),
        (5_049_999_999, True),
        (5_050_000_000, False),
        (5_130_000_000, False),
    ],
)
def test_last_rotation_must_still_allow_a_valid_next_trigger(
    trial, duration_ns, possible
):
    last = trial[4]
    head = last.frames[:3]
    end = head[0][0] + duration_ns
    # Keep every gap valid. Only the duration of this final cycle changes.
    frames = head + tuple(
        (head[2][0] + (end - head[2][0]) * i // 96, packet)
        for i, (_, packet) in enumerate(last.frames[3:], 1)
    )
    trace = (*trial[:4], last._replace(frames=frames))
    assert (review_ptc_change(trace, requested=False) is not None) is possible
    observer = PtcObservation()
    for rotation in trace[-2:]:
        for t, packet in rotation.frames:
            observer.receive(packet, t / 1e9)
    assert (observer.snapshot(end / 1e9, 30) is not None) is possible


@pytest.mark.parametrize("index", range(5))
@pytest.mark.parametrize(
    ("delay", "total", "ok"),
    [
        (1_499_999, 1_499_999, True),
        (1_500_000, 1_500_000, False),
        (21_000_000, 21_000_000, False),
        (100, 1_500_000, False),
        (100, 99, False),
        (100, True, False),
    ],
)
def test_recorded_handoff_budget(trial, index, delay, total, ok):
    part = trial[index]
    changed = part._replace(attempted_ns=part.frames[0][0] + delay, total_ns=total)
    trace = (*trial[:index], changed, *trial[index + 1 : 5])
    assert (review_ptc_change(trace, requested=False) is not None) == ok


@pytest.mark.parametrize("phase", [0, 1])
@pytest.mark.parametrize(
    "fault",
    [
        "wrong",
        "damaged",
        "split",
        "merged",
        "duplicate",
        "untimed",
        "missing",
        "context",
    ],
)
def test_incomplete_pair_has_no_permission(trial, phase, fault):
    rx = PtcObservation()
    for i, exchange in enumerate(trial[:2]):
        data = [(t / 1e9, raw) for t, raw in exchange.frames]
        if i == phase:
            at, raw = data[1]
            if fault == "wrong":
                data[1] = at, frame("124000", exchange.address, bytes(2))
            elif fault == "damaged":
                data[1] = at, raw[:-1] + bytes([raw[-1] ^ 1])
            elif fault == "split":
                data[1:2] = [(at, raw[:6]), (at + 0.001, raw[6:])]
            elif fault == "merged":
                data[1:3] = [(at, raw + data[2][1])]
            elif fault == "duplicate":
                data.insert(2, (at + 0.001, raw))
            elif fault == "untimed":
                data[1] = None, raw
            elif fault == "missing":
                data.pop(1)
            elif fault == "context":
                data[62] = data[62][0], frame("118000", 0x022C, bytes(2))
        for at, raw in data:
            rx.receive(raw, at)
    assert rx.snapshot(10, 30) is None


@pytest.mark.parametrize("value", [b"\x02\0", b"\xff\xff", b"\x01", b"\x01\0\0\0"])
def test_equal_non_boolean_words_cannot_restore_previous_yes(trial, value):
    rx = PtcObservation()
    for malformed, pair in ((False, trial[:2]), (True, trial[3:5])):
        for exchange in pair:
            for position, (at, raw) in enumerate(exchange.frames):
                if malformed and position == 1:
                    raw = frame("124000", exchange.address, value)
                rx.receive(raw, at / 1e9)
        sample = rx.snapshot(pair[-1].frames[-1][0] / 1e9, 30)
        if malformed:
            assert sample is None
        else:
            assert sample["value_at_readback"] is True


@pytest.mark.parametrize("reset", ["age", "reselect", "disconnect"])
async def test_passive_panel_words_are_diagnostics_only(
    hass, monkeypatch, trial, reset
):
    fingerprint = bde_window._SIGNATURE
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        monkeypatch.setattr(bde_window, "_SIGNATURE", fingerprint)
        runtime = session.runtime
        samples = []
        for exchange in trial:
            for t, raw in exchange.frames:
                await receive(101 + t / 1e9, raw)
            d = runtime.diagnostics()
            sample = d["bde_ptc_pair"]
            samples.append(sample and sample["value_at_readback"])
            assert d["bde_controls"]["panel_options"]["choices"]["ptc"] is None
            assert runtime.application_bytes_sent == 0
        assert samples == [None, True, None, None, False, None, None, True]
        assert sample["023f_age_seconds"] == 9
        assert sample["028f_age_seconds"] == 4
        if reset == "age":
            await receive(101 + trial[6].frames[1][0] / 1e9 + 30, trial[0].frames[0][1])
        elif reset == "reselect":
            runtime.configure_p2_reference_display(False)
            runtime.configure_p2_reference_display(True)
        else:
            await receive(141, None)
        assert runtime.diagnostics()["bde_ptc_pair"] is None
        writer.write.assert_not_called()


def test_disjoint_or_reordered_capture_cannot_confirm(trial):
    last = trial[4]
    for delta in (-180_000_000, 180_000_000, 4_900_000_000):
        shifted = last._replace(
            attempted_ns=last.attempted_ns + delta,
            frames=tuple((t + delta, f) for t, f in last.frames),
        )
        assert review_ptc_change((*trial[:4], shifted), requested=False) is None
    frames = list(last.frames)
    (t, a), (u, b) = frames[4:6]
    frames[4:6] = [(t, b), (u, a)]
    trace = (*trial[:4], last._replace(frames=tuple(frames)))
    assert review_ptc_change(trace, requested=False) is None
