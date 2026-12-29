"""Duration provenance while HA finishes a confirmed boost transaction."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.boost_timing import BoostTiming
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp.decoder import BDE_DURATION_KEY
from tests.test_bde_boost_timing import observe
from tests.test_bde_boost_transitions import check, demand, flag
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_transaction import BOOST, COMFORT, reply


async def pause_journal_write(change, monkeypatch, *, fail):
    """Wait for confirmation and pause storage until the test releases it."""
    saving = asyncio.Event()
    release = asyncio.Event()
    journal = change.session.journal
    finish = journal.finish

    async def hold(*args, **kwargs):
        saving.set()
        await release.wait()
        if fail:
            raise ValueError("simulated journal failure")
        await finish(*args, **kwargs)

    await change.early_readback()
    monkeypatch.setattr(journal, "finish", hold)
    await change.rotation(change.after, converging=True)
    async with asyncio.timeout(3):
        await saving.wait()
    return release


@pytest.mark.parametrize("timing", ["after-save", "during-save", "failed-save"])
async def test_unknown_next_preset_does_not_erase_the_start(
    change, hass, monkeypatch, timing
):
    """The same received sequence should give the same result at either disk speed."""
    release = await pause_journal_write(
        change, monkeypatch, fail=timing == "failed-save"
    )
    rt = change.session.runtime
    timer = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "panel_bde_boost_timer"
    )
    at = 100 + change.turn * 4.9
    async with asyncio.timeout(3):
        if timing != "after-save":
            await change.receive(at, reply(0x195, 60))
            assert "duration_at_start_minutes" not in rt.boost_status()
        release.set()
        if timing == "failed-save":
            with pytest.raises(HomeAssistantError) as error:
                await change.task
            assert error.value.translation_key == "bde_control_storage"
            assert "duration_at_start_minutes" not in hass.states.get(timer).attributes
            assert change.session.blocked
            return
        await change.task
    if timing == "after-save":
        await change.receive(at, reply(0x195, 60))
    assert change.session.journal.record.status == "confirmed"
    if not change.after.boost:
        check(hass, "off", "off", "0")
        assert "duration_at_start_minutes" not in rt.boost_status()
        return

    # 60 is unmapped on this P2. It cannot say anything about the next run
    # or change the 30-minute preset independently established for this start.
    check(hass, "on", "active_unknown", "unknown")
    assert hass.states.get(timer).attributes["duration_at_start_minutes"] == 30
    await change.receive(at + 0.1, reply(0x195, 30))
    await change.receive(at + 3, flag(True))
    check(hass, "on", "active_unknown", "unknown")
    await change.receive(at + 8, flag(False))
    check(hass, "off", "off", "0")
    last = rt.boost_timing.last_run(at + 8)
    assert last["confirmed_start_minutes"] == 30
    assert last["unmapped_presets_during_run"] == 1


@pytest.mark.parametrize("loss", ["conflict", "expired", "restart", "restarted-run"])
def test_unknown_preset_cannot_restore_revoked_start_evidence(loss):
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    observe(timer, 101, None, BDE_DURATION_KEY)
    if loss == "conflict":
        observe(timer, 102, 3, "fan_level")
    elif loss == "expired":
        timer.expire(106.6)
    elif loss == "restart":
        timer.reset()
    else:
        observe(timer, 102, False)
    # A queued flag can still be counted, but cannot undo the loss of evidence.
    observe(timer, 105)
    observe(timer, 106.7, None, BDE_DURATION_KEY)
    timer.confirm(98, 101, 30, 107)
    assert timer.snapshot(True, 107) == {
        "status": "active_unknown",
        "remaining_minutes": None,
    }
    assert timer.expires_at is None


def test_stop_during_save_keeps_confirmed_duration_only_in_the_finished_run():
    """A later OFF can arrive while HA persists an already confirmed start."""
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    observe(timer, 105)
    observe(timer, 110, False)
    before_save = timer.last_run(110)
    assert before_save["confirmed_start_minutes"] is None
    timer.confirm(98, 106, 30, 111)
    assert timer.last_run(111) == {**before_save, "confirmed_start_minutes": 30}
    assert timer.snapshot(False, 111) == {"status": "off", "remaining_minutes": 0}
    assert timer.expires_at is None
    observe(timer, 115)
    assert timer.remaining(115) is None
    observe(timer, 120, False)
    timer.confirm(98, 106, 30, 121)
    assert timer.last_run(121)["confirmed_start_minutes"] is None


@pytest.mark.parametrize("confirmed", [110, 110.001])
def test_confirmation_must_predate_first_off_even_with_more_off_reports(confirmed):
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    observe(timer, 105)
    observe(timer, 110, False)
    observe(timer, 115, False)
    timer.confirm(98, confirmed, 30, 116)
    assert timer.last_run(116)["confirmed_start_minutes"] is None
    assert timer.expires_at is None


@pytest.mark.parametrize("first", [None, 105.999, 106])
def test_undated_or_early_stop_prevents_binding_even_with_a_later_stop(first):
    timer = BoostTiming()
    observe(timer, 95, False)
    observe(timer, 100)
    observe(timer, 105)
    observe(timer, first, 3, "fan_level")
    observe(timer, 108, 3, "fan_level")
    observe(timer, 110, False)
    timer.confirm(98, 106, 30, 111)
    assert timer.last_run(111)["confirmed_start_minutes"] is None
    assert timer.expires_at is None


@pytest.mark.parametrize("change", [(COMFORT, BOOST)], indirect=True, ids=["on"])
@pytest.mark.parametrize("outcome", ["saved", "failed", "disconnect"])
async def test_off_during_journal_write_never_rearms_timer(
    change, hass, monkeypatch, outcome
):
    release = await pause_journal_write(change, monkeypatch, fail=outcome == "failed")
    rt = change.session.runtime
    at = 100 + change.turn * 4.9
    async with asyncio.timeout(3):
        await change.receive(at + 3, flag(False))
        check(hass, "off", "off", "0")
        assert rt.boost_timing.last_run(at + 3)["confirmed_start_minutes"] is None
        if outcome == "disconnect":
            await change.receive(at + 3.1, None)
        release.set()
        if outcome == "failed":
            with pytest.raises(HomeAssistantError) as error:
                await change.task
            assert error.value.translation_key == "bde_control_storage"
        else:
            await change.task
    assert rt.boost_timing.expires_at is None
    if outcome == "disconnect":
        assert rt.boost_timing.last_run(at + 3.1) is None
        return
    check(hass, "off", "off", "0")
    expected = 30 if outcome == "saved" else None
    assert rt.diagnostics()["bde_boost_last_run"]["confirmed_start_minutes"] == expected
    await change.receive(at + 8, flag(True))
    check(hass, "on", "active_unknown", "unknown")


@pytest.mark.parametrize("change", [(COMFORT, BOOST)], indirect=True, ids=["on"])
@pytest.mark.parametrize("saved", ["before-demand", "before-off", "after-off"])
@pytest.mark.parametrize("lead_ms", [896, 1317])
async def test_manual_stop_during_save_preserves_only_the_completed_run_duration(
    change, hass, monkeypatch, saved, lead_ms
):
    """Replay the two recorded manual stop orders after a simulated HA start."""
    release = await pause_journal_write(change, monkeypatch, fail=False)
    rt = change.session.runtime
    off = 100 + change.turn * 4.9 + 3

    async def finish():
        release.set()
        async with asyncio.timeout(3):
            await change.task
        assert change.session.journal.record.status == "confirmed"

    if saved == "before-demand":
        await finish()
        check(hass, "on", "active_estimated", "30")
    await change.receive(off - lead_ms / 1000, demand(3))
    if saved == "before-off":
        await finish()
    check(hass, "on", "active_unknown", "unknown")
    assert "duration_at_start_minutes" not in rt.boost_status()
    await change.receive(off, flag(False))
    if saved == "after-off":
        await finish()
    check(hass, "off", "off", "0")
    assert rt.boost_timing.expires_at is None
    report = rt.diagnostics()["bde_boost_last_run"]
    assert report["confirmed_start_minutes"] == 30
    await change.receive(off + 5, flag(True))
    check(hass, "on", "active_unknown", "unknown")
