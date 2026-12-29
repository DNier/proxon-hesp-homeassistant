"""Passive 0195 evidence across a complete run and the next observed start."""

import asyncio

import pytest

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.boost_timing import BoostTiming
from custom_components.proxon_hesp.hesp.decoder import BDE_DURATION_KEY, Decoder
from tests.test_bde_boost_timing import observe
from tests.test_bde_boost_transitions import check, flag
from tests.test_bde_damaged_feedback import damaged
from tests.test_bde_ha_replay import replay
from tests.test_bde_receiver_latency import queued
from tests.test_bde_transaction import COMFORT, frame, reply

FIELD = "bde_boost_preset_comparison"
KNOWN = reply(0x195, 30)
OTHER = reply(0x195, 120)


def test_duration_code_is_scoped_to_its_validated_callback():
    seen = []

    def observe_frame(key, readings):
        seen.append((key, decoder.duration_code, [r.value for r in readings]))

    decoder = Decoder(observe_frame)
    assert decoder.duration_code is None
    assert decoder.feed(KNOWN + OTHER + reply(0x19A, False)) == []
    assert seen[:2] == [(BDE_DURATION_KEY, 30, [30]), (BDE_DURATION_KEY, 120, [])]
    assert len(seen) == 3 and seen[2][1] is None
    assert decoder.duration_code is None
    assert decoder.stats.bde_duration_replies == decoder.stats.value_rejected == 1
    assert decoder.stats.accepted == 0

    def fail(key, readings):
        assert decoder.duration_code == 120
        raise RuntimeError("interrupted")

    decoder = Decoder(fail)
    with pytest.raises(RuntimeError, match="interrupted"):
        decoder.feed(OTHER)
    assert decoder.duration_code is None


async def test_two_runs_separate_unmapped_observations_and_countdown(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, KNOWN)
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        await receive(106, KNOWN)
        check(hass, "on", "active_estimated", "30")
        await receive(107, OTHER)
        check(hass, "on", "active_unknown", "unknown")
        assert rt.boost_status()["duration_at_start_minutes"] == 30
        assert "preset_readback_minutes" not in rt.boost_status()
        assert rt.diagnostics()[FIELD] is None
        await receive(110, flag(False))
        first = {"before": "observed_30", "last_during": "unconfirmed_120"}
        assert rt.diagnostics()[FIELD] == first
        assert rt.diagnostics()["bde_boost_last_run"]["confirmed_start_minutes"] == 30
        await receive(111, OTHER)
        await receive(112, reply(0x19A, True))
        await receive(113, KNOWN)
        assert rt.diagnostics()[FIELD] == first
        await receive(115, flag(True))
        check(hass, "on", "active_unknown", "unknown")
        assert rt.diagnostics()[FIELD] == {**first, "next_before": "unconfirmed_120"}
        await receive(116, reply(0x19A, False))
        await receive(117, KNOWN)
        await receive(120, flag(False))
        assert rt.diagnostics()[FIELD] == {
            "before": "unconfirmed_120",
            "last_during": "missing",
        }
        await receive(125, flag(True))
        assert rt.diagnostics()[FIELD]["next_before"] == "missing"
        rt.configure_p2_reference_display(False)
        assert rt.diagnostics()[FIELD] is None
        rt.configure_p2_reference_display(True)
        assert rt.diagnostics()[FIELD] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    "chunks",
    [
        [damaged(OTHER)],
        [damaged(OTHER, "length")],
        [OTHER[:-1], OTHER[-1:]],
        [OTHER + KNOWN],
        [damaged(OTHER) + KNOWN],
    ],
    ids=["checksum", "length", "split", "conflict", "same-receipt"],
)
async def test_uncertain_reply_replaces_prior_sample(hass, monkeypatch, chunks):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        rt = session.runtime
        for at, active in ((100, True), (105, False), (110, True)):
            await receive(at + 1, KNOWN)
            for index, chunk in enumerate(chunks):
                await receive(at + 2 + index, chunk)
            await receive(at + 5, flag(active))
            if not active:
                run = rt.diagnostics()["bde_boost_last_run"]
                assert run["preset_before_start_minutes"] is None
        assert rt.diagnostics()[FIELD] == dict.fromkeys(
            ("before", "last_during", "next_before"), "ambiguous"
        )
        await receive(116, None)
        assert rt.diagnostics()[FIELD] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("kind", ["damaged", "split", "merged"])
async def test_backdated_preset_cannot_replace_uncertain_delivery(
    hass, monkeypatch, kind
):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        rt = session.runtime
        for at, active in ((100, True), (105, False), (110, True)):
            await receive(at + 1, KNOWN)
            if kind == "damaged":
                await receive(at + 3.1, damaged(OTHER))
            elif kind == "split":
                await receive(at + 2, OTHER[:-1])
                await receive(at + 3.1, OTHER[-1:])
            else:
                # The last callback bounds this read but cannot date its preset.
                rt._reader.feed_data(OTHER)
                with monkeypatch.context() as patch:
                    patch.setattr(coordinator.time, "monotonic", lambda t=at: t + 3.1)
                    rt._reader.feed_data(frame("224000", 0x195, bytes(4)))
                    await asyncio.sleep(0)
            await queued(receive, monkeypatch, at + 3, KNOWN, 0.2)
            assert rt.diagnostics()[BDE_DURATION_KEY] is None
            assert "preset_readback_minutes" not in rt.boost_status()
            if at == 110:
                # Only a genuinely new reply can qualify the second start.
                await receive(at + 4, KNOWN)
                assert rt.boost_status()["preset_readback_minutes"] == 30
            await receive(at + 5, flag(active))
            if not active:
                run = rt.diagnostics()["bde_boost_last_run"]
                assert run["preset_before_start_minutes"] is None
                assert run["preset_replies_during_run"] == (
                    2 if kind == "damaged" else 3
                )
                assert run["unmapped_presets_during_run"] == (
                    0 if kind == "damaged" else 1
                )
        assert rt.diagnostics()[FIELD] == {
            "before": "ambiguous",
            "last_during": "ambiguous",
            "next_before": "observed_30",
        }
        await receive(120, flag(False))
        assert (
            rt.diagnostics()["bde_boost_last_run"]["preset_before_start_minutes"] == 30
        )
        writer.write.assert_not_called()


def test_damaged_preset_blocks_older_codes_without_a_transport_clock():
    timer = BoostTiming()
    observe(timer, 0, False)
    timer.reject(BDE_DURATION_KEY, received_at=3.1)
    for at in (3, 3.05, 3.1):
        observe(timer, at, 30, BDE_DURATION_KEY)
    observe(timer, 5)
    observe(timer, 10, False)
    assert timer.last_run(10)["preset_before_start_minutes"] is None
    assert timer.preset_comparison(10)["before"] == "ambiguous"
    observe(timer, 11, 30, BDE_DURATION_KEY)
    observe(timer, 15)
    assert timer.preset_comparison(15)["next_before"] == "observed_30"


async def test_shared_edge_times_and_other_routes(hass, monkeypatch):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        rt = session.runtime
        await receive(101, OTHER)
        await receive(104, KNOWN + reply(0x19A, True))
        await receive(105, flag(True))
        await receive(106, OTHER)
        await receive(110, KNOWN + flag(False))
        assert (
            rt.diagnostics()["bde_boost_last_run"]["preset_before_start_minutes"]
            is None
        )
        await receive(111, frame("224000", 0x195, bytes(4)))
        await receive(115, flag(True) + KNOWN)
        assert rt.diagnostics()[FIELD] == {
            "before": "ambiguous",
            "last_during": "ambiguous",
            "next_before": "missing",
        }
        await receive(120, flag(False))
        assert rt.diagnostics()[FIELD] == {
            "before": "missing",
            "last_during": "ambiguous",
        }
        writer.write.assert_not_called()


def test_off_and_preset_in_one_delivery_cannot_qualify_the_following_start():
    timer = BoostTiming()
    for at in (0, 10):
        observe(timer, at, False)
        observe(timer, at, 30, BDE_DURATION_KEY)
        observe(timer, at + 5)
    assert timer.preset_comparison(15) == {
        "before": "ambiguous",
        "last_during": "missing",
        "next_before": "ambiguous",
    }
    observe(timer, 20, False)
    assert timer.last_run(20)["preset_before_start_minutes"] is None


@pytest.mark.parametrize("age, label", [(29.999, "observed_30"), (30, "missing")])
def test_long_run_and_expiry(age, label):
    timer = BoostTiming()
    observe(timer, 0, False)
    for at in range(5, 36, 5):
        if at - 5 < 35 - age <= at:
            timer.observe(BDE_DURATION_KEY, [], 35 - age, preset_code=30)
        observe(timer, at, at == 35)
    timer.observe(BDE_DURATION_KEY, [], 36, preset_code=120)
    for at in range(40, 1835, 5):
        observe(timer, at)
    observe(timer, 1835, False)
    expected = {"before": label, "last_during": "unconfirmed_120"}
    assert timer.preset_comparison(1841.5) == expected
    assert timer.preset_comparison(1841.501) is None
    observe(timer, 1841.501, True)
    assert timer.preset_comparison(1841.501) is None


@pytest.mark.parametrize("at", [10, 9.99, float("nan")])
def test_bad_flag_sequence_never_revives_a_comparison(at):
    timer = BoostTiming()
    observe(timer, 0, False)
    observe(timer, 5)
    observe(timer, 10, False)
    assert timer.preset_comparison(10) == {
        "before": "missing",
        "last_during": "missing",
    }
    observe(timer, at, False)
    observe(timer, 15)
    assert timer.preset_comparison(15) is None
