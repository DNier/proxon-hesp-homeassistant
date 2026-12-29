"""A broken preset invalidates a countdown without becoming a duration reply."""

import pytest

from tests.test_bde_boost_transitions import check, flag
from tests.test_bde_damaged_feedback import damaged
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, frame, reply


@pytest.mark.parametrize("kind", ["checksum", "length"])
async def test_bad_preset_never_counts_as_an_unmapped_reply(hass, monkeypatch, kind):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        preset = reply(0x195, 30)
        await receive(101, preset)
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        rt._notify()
        check(hass, "on", "active_estimated", "30")
        await receive(106, damaged(preset, kind))
        check(hass, "on", "active_unknown", "unknown")
        assert "preset_readback_minutes" not in rt.boost_status()
        assert rt.boost_status()["duration_at_start_minutes"] == 30
        await receive(107, preset)
        check(hass, "on", "active_unknown", "unknown")
        await receive(110, flag(False))
        report = rt.diagnostics()["bde_boost_last_run"]
        assert report["confirmed_start_minutes"] == 30
        assert report["preset_before_start_minutes"] == 30
        assert report["preset_replies_during_run"] == 1
        assert report["unmapped_presets_during_run"] == 0
        writer.write.assert_not_called()


@pytest.mark.parametrize("value", [30, 60])
async def test_split_valid_preset_still_counts_once(hass, monkeypatch, value):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, reply(0x195, 30))
        await receive(102, damaged(reply(0x195, 30)))
        await receive(105, flag(True))
        raw = reply(0x195, value)
        await receive(106, raw[:-1])
        await receive(107, raw[-1:])
        await receive(110, flag(False))
        report = rt.diagnostics()["bde_boost_last_run"]
        assert report["preset_before_start_minutes"] is None
        assert report["confirmed_start_minutes"] is None
        assert report["preset_replies_during_run"] == 1
        assert report["unmapped_presets_during_run"] == int(value != 30)
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("raw", "expected", "report_available"),
    [
        (reply(0x19A, True), "unknown", False),
        (flag(True), "unknown", False),
        (reply(0x191, 3), "unknown", True),
        (frame("124000", 0x19D, b"\x04\0"), "unknown", True),
        (reply(0x196, 3), "30", True),
    ],
    ids=("direct", "flag", "mode", "demand", "eco"),
)
async def test_other_bad_frames_keep_their_own_veto(
    hass, monkeypatch, raw, expected, report_available
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(105, flag(True))
        rt.confirm_boost_start(104, 105, 30)
        rt._notify()
        check(hass, "on", "active_estimated", "30")
        await receive(106, damaged(raw))
        status = "active_estimated" if expected == "30" else "active_unknown"
        check(hass, "on", status, expected)
        await receive(110, flag(False))
        report = rt.diagnostics()["bde_boost_last_run"]
        assert (report is not None) == report_available
        writer.write.assert_not_called()
