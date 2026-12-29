"""Compare observed run length with a preset, never infer what caused a stop."""

from math import nextafter

import pytest

from custom_components.proxon_hesp.boost_timing import BoostTiming
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.decoder import BDE_BOOST_KEY, BDE_DURATION_KEY
from tests.test_audit_bde_boost import _export
from tests.test_bde_boost_timing import observe
from tests.test_bde_boost_transitions import check, flag
from tests.test_bde_damaged_feedback import damaged
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, FILLER, reply
from tools.audit_bde_boost import audit


@pytest.mark.parametrize("leading", [False, True])
@pytest.mark.parametrize(
    ("phase", "basis", "during"),
    [
        ("before", "unknown", "none"),
        ("later_single", "observed_preset", "none"),
        ("during", "observed_preset", "uncertain"),
    ],
)
async def test_shared_preset_delivery_matches_archive_comparison(
    hass, monkeypatch, tmp_path, leading, phase, basis, during
):
    preset = reply(0x195, 30)
    shared = FILLER + preset if leading else preset + FILLER
    rows = [(0, flag(False)), (1000, preset)]
    if phase != "during":
        rows.append((2000, shared))
    if phase == "later_single":
        rows.append((3000, preset))
    rows.append((5000, flag(True)))
    if phase == "during":
        rows.extend([(6000, shared), (7000, preset)])
    rows.append((10000, flag(False)))
    report = audit([_export(tmp_path / "passive", rows)])
    (archived,) = report["preset_observations"]["duration_comparisons"]
    assert archived["basis"] == basis
    assert archived["during"] == during
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        for ms, raw in rows:
            await receive(101 + ms / 1000, raw)
        export = session.runtime.diagnostics()
        # A value was observed, even if it cannot date the comparison.
        assert export["bde_boost_last_run"]["preset_before_start_minutes"] == 30
        assert export["bde_boost_preset_comparison"]["before"] == "observed_30"
        assert export["bde_boost_duration_comparison"] == {
            key: archived[key] for key in ("basis", "minutes", "result", "during")
        }
        writer.write.assert_not_called()


async def test_shared_preset_does_not_cancel_confirmed_countdown(hass, monkeypatch):
    shared = FILLER + reply(0x195, 30)
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        await receive(101, shared)
        await receive(105, flag(True))
        session.runtime.confirm_boost_start(104, 105, 30)
        await receive(106, shared)
        assert session.runtime.boost_status()["remaining_minutes"] == 30
        await receive(110, flag(False))
        assert session.runtime.diagnostics()["bde_boost_duration_comparison"] == {
            "basis": "confirmed_start",
            "minutes": 30,
            "result": "shorter",
            "during": "uncertain",
        }
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("end", "result"),
    [
        (nextafter(1800, 0), "shorter"),
        (1800, "compatible"),
        (1805.970, "compatible"),
        (1810, "compatible"),
        (nextafter(1810, 2000), "longer"),
    ],
)
def test_observed_edges_use_unrounded_bounds(end, result):
    timer = BoostTiming()
    observe(timer, 0, False)
    observe(timer, 2, 30, BDE_DURATION_KEY)
    observe(timer, 5)
    # Keep both bounding intervals exactly five seconds except for the
    # small displacement under test. Rounded diagnostics lose these bits.
    for at in range(10, int(end - 5), 5):
        observe(timer, at)
    observe(timer, end - 5)
    assert timer.duration_comparison(end - 5) is None
    assert timer.remaining(end - 5) is None
    observe(timer, end, False)
    assert timer.duration_comparison(end) == {
        "basis": "observed_preset",
        "minutes": 30,
        "result": result,
        "during": "none",
    }
    assert timer.duration_comparison(end + 6.501) is None


@pytest.mark.parametrize(
    ("before", "confirmed", "basis", "result"),
    [
        (None, None, "unknown", "unknown"),
        (None, 30, "confirmed_start", "shorter"),
        (30, 30, "confirmed_start", "shorter"),
        (30, 120, "conflict", "unknown"),
    ],
)
def test_late_journal_confirmation_is_bound_to_the_completed_run(
    before, confirmed, basis, result
):
    timer = BoostTiming()
    observe(timer, 0, False)
    if before:
        observe(timer, 1, before, BDE_DURATION_KEY)
    observe(timer, 5)
    observe(timer, 10, False)
    if confirmed:
        timer.confirm(3, 6, confirmed, 11)
    assert timer.duration_comparison(11) == {
        "basis": basis,
        "minutes": None if result == "unknown" else 30,
        "result": result,
        "during": "none",
    }
    observe(timer, 12, True, BDE_BOOST_KEY)
    assert timer.duration_comparison(12) is None


def test_change_during_run_does_not_replace_start_even_after_matching_reread():
    # Arithmetic only, no additional 0195 code is enabled by this test.
    timer = BoostTiming()
    observe(timer, 0, False)
    observe(timer, 1, 120, BDE_DURATION_KEY)
    observe(timer, 5)
    timer.confirm(3, 6, 120, 6)
    observe(timer, 7, 30, BDE_DURATION_KEY)
    observe(timer, 8, 120, BDE_DURATION_KEY)
    assert timer.remaining(8) == 120
    observe(timer, 10, False)
    assert timer.duration_comparison(10) == {
        "basis": "confirmed_start",
        "minutes": 120,
        "result": "shorter",
        "during": "different",
    }


@pytest.mark.parametrize(
    ("case", "during"),
    [
        ("same", "matching"),
        ("split", "uncertain"),
        ("damaged", "uncertain"),
        ("unknown", "uncertain"),
        ("at_stop", "uncertain"),
        ("after_direct_off", "none"),
    ],
)
async def test_preset_during_run_cannot_rewrite_reference_or_restart_timer(
    hass, monkeypatch, case, during
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):

        async def comparison():
            export = await async_get_config_entry_diagnostics(hass, session.entry)
            return export["bde_boost_duration_comparison"]

        preset = reply(0x195, 30)
        await receive(101, preset)
        await receive(105, flag(True))
        assert await comparison() is None
        if case == "split":
            await receive(106, preset[:7])
            await receive(107, preset[7:])
        if case == "damaged":
            await receive(106, damaged(preset))
        if case == "unknown":
            await receive(106, reply(0x195, 120))
        if case == "after_direct_off":
            await receive(106, reply(0x19A, False))
        await receive(108, preset)
        check(hass, "on", "active_unknown", "unknown")
        await receive(110, (preset if case == "at_stop" else b"") + flag(False))
        assert await comparison() == {
            "basis": "observed_preset",
            "minutes": 30,
            "result": "shorter",
            "during": during,
        }
        check(hass, "off", "off", "0")
        await receive(115, flag(True))
        assert await comparison() is None
        writer.write.assert_not_called()
