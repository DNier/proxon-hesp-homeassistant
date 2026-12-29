"""A delayed HA confirmation still needs the same uninterrupted run."""

import asyncio
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.hesp.decoder import BDE_BOOST_KEY
from tests.test_bde_boost_timing import observe, started
from tests.test_bde_boost_transitions import check, flag
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_transaction import BOOST, COMFORT, reply
from tests.test_boost_timing_journal import pause_journal_write


@pytest.mark.parametrize("change", [(COMFORT, BOOST)], indirect=True, ids=["on"])
@pytest.mark.parametrize("case", ["same-time", "rollback", "panel-restart"])
async def test_journal_completion_after_repeated_direct_replies(
    change, hass, monkeypatch, case
):
    release = await pause_journal_write(change, monkeypatch, fail=False)
    rt = change.session.runtime
    at = 100 + change.turn * 4.9
    await change.receive(at, reply(0x19A, True))
    if case == "panel-restart":
        await change.receive(at + 0.1, reply(0x19A, False) + reply(0x19A, True))
    await change.receive(at + 0.2, reply(0x19A, True))
    # Even on rollback, the last cyclic flag alone would look current.
    saved = at + (0.1 if case == "rollback" else 0.2)
    with monkeypatch.context() as patch:
        patch.setattr(coordinator, "time", SimpleNamespace(monotonic=lambda: saved))
        release.set()
        async with asyncio.timeout(3):
            await change.task
    assert change.session.journal.record.status == "confirmed"
    await change.receive(at + 3, flag(True))
    if case == "same-time":
        check(hass, "on", "active_estimated", "30")
    else:
        check(hass, "on", "active_unknown", "unknown")
        assert rt.boost_timing.expires_at is None
    await change.receive(at + 8, flag(False))
    report = rt.diagnostics()["bde_boost_last_run"]
    if case == "same-time":
        assert report["confirmed_start_minutes"] == 30
    else:
        assert report is None


def test_expiry_checks_the_newest_direct_reply_without_extending_flag_age():
    timer = started()
    observe(timer, 106, True, BDE_BOOST_KEY)
    observe(timer, 107, True, BDE_BOOST_KEY)
    assert timer.remaining(107) == 30
    assert timer.remaining(111.501) is None
    assert timer.remaining(106.5) is None
    assert timer.expire(106.5)
    observe(timer, 110)
    assert timer.remaining(110) is None
    observe(timer, 115, False)
    assert timer.last_run(115) is None
