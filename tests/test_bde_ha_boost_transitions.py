"""Verify staggered 019A, 01F8, 00E1 and 0208 feedback at HA's boost switch."""

import asyncio
from dataclasses import replace
from threading import Event
from unittest.mock import call

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp import bde_journal
from custom_components.proxon_hesp.const import DOMAIN
from tests.test_bde_control_entities import command_state, ids
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import BOOST, COMFORT, ECO2, frame, query, reply

PRESET = query(0x195)
READ = query(0x19A)
ACK = frame("13c000", 0x19A)


class BoostChange:
    """One HA service call with real framing and an in-memory receiver."""

    def __init__(
        self,
        hass,
        session,
        writer,
        receive,
        before,
        after,
        *,
        prior=None,
        initial_status=("idle", None),
        context=None,
    ):
        self.hass = hass
        if prior is None:
            assert command_state(hass) == initial_status
        else:
            assert prior.session is session and prior.after == before
            assert command_state(hass) == ("unchanged", "boost")
        self.session = session
        self.writer = writer
        self.receive = receive
        self.before = before
        self.after = after
        self.lagging = replace(after, controller=before.level)
        self.command = frame("314000", 0x19A, bytes([after.boost]))
        self.entity = ids(hass)["boost"]
        self.expected = [] if prior is None else prior.expected.copy()
        self.turn = 0 if prior is None else prior.turn
        self.task = asyncio.create_task(
            hass.services.async_call(
                "switch",
                "turn_on" if after.boost else "turn_off",
                {"entity_id": self.entity},
                blocking=True,
                context=context,
            )
        )

    async def rotation(self, state, request=None, response=None, *, converging=False):
        for index, raw in enumerate(cycle(state)):
            at = 100 + self.turn * 4.9 + (index // 2 * 100 + index % 2 * 80) / 1000
            await self.receive(at, raw)
            if index == 0 and request is not None:
                self.expected.append(call(request))
                assert self.writer.write.call_args_list == self.expected
                await self.receive(at + 0.021, response)
            if converging and index == 75:
                # The flag and demand after 0208 arrived, but not both fan commands.
                self.assert_waiting()
        self.turn += 1
        assert self.writer.write.call_args_list == self.expected

    async def set_once(self):
        await self.rotation(self.before, PRESET, reply(0x195, 30))
        await self.rotation(self.before, READ, reply(0x19A, self.before.boost))
        await self.rotation(self.lagging, self.command, ACK)
        assert self.session.attempted == 1

    async def early_readback(self):
        await self.set_once()
        await self.rotation(self.lagging, READ, reply(0x19A, self.after.boost))
        self.assert_waiting()
        return 100 + self.turn * 4.9

    def assert_waiting(self):
        assert command_state(self.hass) == ("confirming", "boost")
        assert self.session.pending is not None and not self.session.pending.done()
        assert self.session.status == "pending" and self.session.confirmed == 0
        assert self.session.runtime.boost_timing.expires_at is None

    async def confirmed(self):
        async with asyncio.timeout(3):
            await self.task
        assert self.session.attempted == self.session.confirmed == 1
        assert self.session.journal.record.status == "confirmed"
        assert command_state(self.hass) == ("confirmed", "boost")
        assert self.session.runtime.boost_status()["remaining_minutes"] == (
            30 if self.after.boost else 0
        )

    async def rejected(self, missing=None):
        async with asyncio.timeout(3):
            with pytest.raises(HomeAssistantError) as error:
                await self.task
        status = "unconfirmed" if missing else "aborted"
        reason = status
        if missing and self.before.boost:
            reason = "boost_stop_unconfirmed"
        if (
            not missing
            and self.before.boost
            and not self.session.journal.record.conflict
        ):
            reason = "boost_stop_aborted"
        assert error.value.translation_key == "bde_control_" + reason
        assert self.session.status == self.session.journal.record.status == status
        assert command_state(self.hass) == (status, "boost")
        assert self.session.diagnostics()["missing_confirmation"] == missing
        assert self.session.blocked is (missing is not None)
        assert self.session.attempted == (1 if missing else 0)
        assert self.session.confirmed == 0
        assert self.session.runtime.boost_timing.expires_at is None


@pytest.fixture(params=[(COMFORT, BOOST), (BOOST, COMFORT)], ids=["on", "off"])
async def change(request, hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    before, after = request.param
    async with replay(hass, monkeypatch, before, timers=True) as peer:
        action = BoostChange(hass, *peer, before, after)
        try:
            async with asyncio.timeout(5):
                while action.session._action is None:
                    if action.task.done():
                        await action.task
                        pytest.fail("No switch action started")
                    await asyncio.sleep(0)
                for _ in range(4):
                    await action.rotation(before)
                assert command_state(hass) == ("preparing", "boost")
                assert action.session._timer is None
            yield action
            assert action.writer.write.call_args_list == action.expected
            action.writer.writelines.assert_not_called()
        finally:
            action.task.cancel()
            await asyncio.gather(action.task, return_exceptions=True)


@pytest.mark.parametrize("conflict", ["preset", "direct", "panel"])
async def test_conflict_before_set_never_corrects_the_panel(change, conflict):
    duration = 61 if conflict == "preset" else 30
    await change.rotation(change.before, PRESET, reply(0x195, duration))
    if conflict != "preset":
        direct = change.after if conflict == "direct" else change.before
        state = change.lagging if conflict == "panel" else change.before
        await change.rotation(state, READ, reply(0x19A, direct.boost))
    await change.rejected()


async def test_direct_019a_and_demand_wait_for_late_controller_and_drive(change, hass):
    await change.early_readback()
    assert change.session.runtime.diagnostics()["bde_boost_operations"] is None
    assert hass.states.is_state(change.entity, "on" if change.after.boost else "off")
    attrs = hass.states.get(change.entity).attributes
    assert attrs["requested_level"] == change.after.level
    assert attrs["controller_level"] == change.before.level
    # Another otherwise usable slot must not repeat the read or the SET.
    await change.rotation(change.lagging)
    change.assert_waiting()
    assert change.session.runtime.diagnostics()["bde_boost_operations"] is None
    await change.rotation(change.after, converging=True)
    await change.confirmed()
    attrs = hass.states.get(change.entity).attributes
    assert attrs["requested_level"] == attrs["controller_level"] == change.after.level
    direction = "on" if change.after.boost else "off"
    operations = change.session.runtime.diagnostics()["bde_boost_operations"]
    assert operations[direction]["ms_from_set"]["confirmed"] == 18495


async def test_local_eco_takeover_after_restart_never_replays_a_boost(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, BOOST, prior_boost=False) as peer:
        session, writer, receive = peer
        switch = ids(hass)["boost"]
        active = er.async_get(hass).async_get_entity_id(
            "binary_sensor", DOMAIN, "panel_intensive_ventilation"
        )
        assert session.blocked and hass.states.is_state(active, "on")
        for i, raw in enumerate(cycle(ECO2) * 3):
            await receive(100.05 + i * 0.05, raw)
        assert session.blocked and hass.states.is_state(active, "off")
        await receive(114.75, cycle(ECO2)[0])
        await hass.async_block_till_done()
        assert not session.blocked and session.journal.record.status == "unconfirmed"
        assert command_state(hass) == ("reconciled", "boost")
        assert hass.states.is_state(switch, "unavailable")
        attrs = hass.states.get(active).attributes
        assert attrs["operating_limit"] == "mode"
        assert attrs["requested_level"] == attrs["controller_level"] == 2
        # A local return to Comfort needs its own fresh Comfort target.
        await receive(115, b"".join(cycle(COMFORT)))
        assert hass.states.is_state(switch, "off")
        assert hass.states.get(switch).attributes["write_blocked"]
        await receive(120, b"".join(cycle(COMFORT)))
        assert hass.states.is_state(switch, "off")
        assert "write_blocked" not in hass.states.get(switch).attributes
        assert hass.states.get(active).attributes["remaining_minutes"] == 0
        assert "operating_limit" not in hass.states.get(active).attributes
        assert (
            session.confirmed == session.attempted == session.reservations_started == 0
        )
        writer.write.assert_not_called()


async def test_cancelled_service_keeps_confirmation_but_cannot_continue(
    change, hass, monkeypatch
):
    await change.early_readback()
    session = change.session
    context = session.command_context
    assert context is not None
    started = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    save = bde_journal._save

    def hold(*args):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        save(*args)

    monkeypatch.setattr(bde_journal, "_save", hold)
    async with asyncio.timeout(5):
        try:
            await change.rotation(change.after, converging=True)
            await started.wait()
            assert change.task.cancel()
            await asyncio.sleep(0)
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await change.task
        await session._idle.wait()
    reopened = bde_journal.BdeJournal()
    await reopened.open(hass, session.entry)
    assert not reopened.blocked
    assert reopened.record == session.journal.record
    assert reopened.record.status == "confirmed"
    assert session.attempted == session.confirmed == 1
    target = "on" if change.after.boost else "off"
    assert session.consume_result(context, "boost", target) is None


async def test_failed_journal_completion_never_exports_a_receipt(change, monkeypatch):
    async def fail(*args, **kwargs):
        raise ValueError("simulated journal failure")

    await change.early_readback()
    monkeypatch.setattr(change.session.journal, "finish", fail)
    await change.rotation(change.after, converging=True)
    with pytest.raises(HomeAssistantError) as error:
        await change.task
    assert error.value.translation_key == "bde_control_storage"
    report = change.session.runtime.diagnostics()
    assert report["bde_boost_fan_response"] is not None
    assert report["bde_boost_operations"] is None
    assert change.session.blocked


@pytest.mark.parametrize("conflict", ["readback", "panel", "controller", "disconnect"])
async def test_incomplete_confirmation_keeps_the_interlock(change, hass, conflict):
    await change.set_once()
    direct = change.before if conflict == "readback" else change.after
    await change.rotation(change.lagging, READ, reply(0x19A, direct.boost))
    if conflict == "panel":
        # The panel reverses its request before the controller catches up.
        await change.rotation(change.before)
    elif conflict == "disconnect":
        change.assert_waiting()
        await change.receive(100 + change.turn * 4.9, None)
    elif conflict == "controller":
        # Stay on the original 0208 for more than 22 s from SET.
        for _ in range(3):
            await change.rotation(change.lagging)
    await change.rejected("readback" if conflict == "readback" else "cyclic_values")
    if conflict == "disconnect":
        assert hass.states.is_state(change.entity, "unavailable")
    else:
        observed = change.before if conflict == "panel" else change.after
        assert hass.states.is_state(change.entity, "on" if observed.boost else "off")
        assert hass.states.get(change.entity).attributes["write_blocked"]


@pytest.mark.parametrize("outcome", ["reversed", "delayed", "missing_drive"])
async def test_bundled_previous_demand_cannot_confirm_late_0208(change, outcome):
    at = await change.early_readback()
    lagging = cycle(change.lagging)
    final = cycle(change.after)
    # One timestamp covers the old demand and drive and the NEXT 0208.
    # Only the frames following that 0208 can complete its confirmation.
    await change.receive(at, b"".join(lagging + final[:67]))
    change.assert_waiting()
    if outcome == "reversed":
        await change.receive(at + 0.010, cycle(change.before)[67])
    else:
        await change.receive(at + 0.010, b"".join(final[67:76]))
        change.assert_waiting()
        if outcome == "delayed":
            await change.receive(at + 0.020, final[76])
            await change.confirmed()
            return
        await change.receive(at + 0.020, None)
    await change.rejected("cyclic_values")


async def test_bundled_demand_without_matching_stage_stays_unconfirmed(change):
    at = await change.early_readback()
    await change.receive(at, b"".join(cycle(change.lagging)))
    change.assert_waiting()
    await change.receive(at + 0.010, None)
    await change.rejected("cyclic_values")


@pytest.mark.parametrize("after_echo", [False, True], ids=["before-echo", "after-echo"])
@pytest.mark.parametrize("conflict", ["flag", "request", "direct"])
async def test_same_block_return_to_target_cannot_hide_panel_change(
    change, hass, after_echo, conflict
):
    at = await change.early_readback()
    final = cycle(change.after)
    old = cycle(change.before)
    if conflict == "direct":
        # 00D7 at index 76 would complete the echo. A contrary 019A can
        # arrive on either side of it, followed by apparently matching data.
        frames = final[: 77 if after_echo else 76]
        frames += [reply(0x19A, change.before.boost), old[67], old[69]]
        frames += [reply(0x19A, change.after.boost)]
    else:
        # Retain exact regular framing. Only one 01F8 or 00E1 reverses,
        # either while 0208 lags or after all confirming values are present.
        opposite = cycle(change.after if after_echo else change.lagging)
        index = 67 if conflict == "flag" else 69
        opposite[index] = old[index]
        frames = (final if after_echo else []) + opposite
    block = b"".join(frames + final[:77])
    assert len(block) <= 4096
    await change.receive(at, block)
    await change.rejected("cyclic_values")
    # The passive entities see the final state. The original action may
    # neither claim it nor attach the earlier 30-minute preset to a new run.
    rt = change.session.runtime
    assert rt.get("intensive_ventilation").value is change.after.boost
    assert rt.get("fan_level").value == change.after.level
    assert rt.boost_status()["remaining_minutes"] == (None if change.after.boost else 0)
    assert hass.states.is_state(change.entity, "on" if change.after.boost else "off")
    assert hass.states.get(change.entity).attributes["write_blocked"]


async def test_return_to_target_inside_direct_readback_is_ambiguous(change):
    await change.set_once()
    at = 100 + change.turn * 4.9
    await change.receive(at, cycle(change.lagging)[0])
    change.expected.append(call(READ))
    assert change.writer.write.call_args_list == change.expected
    await change.receive(
        at + 0.021,
        reply(0x19A, change.before.boost) + reply(0x19A, change.after.boost),
    )
    await change.rejected("readback")


@pytest.mark.parametrize("tail", ["opposite", "neutral", "disconnect"])
async def test_late_echo_waits_for_the_entire_trailing_frame(change, tail):
    at = await change.early_readback()
    final = cycle(change.after)
    following = reply(0x19A, change.before.boost) if tail == "opposite" else final[77]
    # Every cyclic value is correct, but the next frame is already in flight.
    await change.receive(at, b"".join(final[:77]) + following[:-1])
    change.assert_waiting()
    await change.receive(at + 0.010, None if tail == "disconnect" else following[-1:])
    if tail == "neutral":
        await change.confirmed()
    else:
        await change.rejected("cyclic_values")
