"""A pause before the first eligible trigger is not a request or a retry."""

import asyncio

import pytest

from tests.test_bde_ha_boost_transitions import BoostChange
from tests.test_bde_ha_replay import cycle, read_selection, replay
from tests.test_bde_transaction import BOOST, COMFORT, NEXT, TRIGGER, query, reply


async def test_rebuild_qualification_after_ha_pause(hass, monkeypatch, hass_admin_user):
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        task = asyncio.create_task(read_selection(hass, session, hass_admin_user))
        async with asyncio.timeout(4):
            while session._action is None:
                if task.done():
                    await task
                    pytest.fail("No preset read started")
                await asyncio.sleep(0)
            deadline = session._action.deadline
            for turn in range(7):
                start = 100 + turn * 4.9 + (0.6 if turn >= 3 else 0)
                for i, frame in enumerate(cycle(COMFORT)):
                    await receive(start + i // 2 * 0.1 + (i % 2) * 0.08, frame)
            writer.write.assert_not_called()
            assert session._action.deadline == deadline
            at = start + 4.9
            await receive(at, TRIGGER)
            writer.write.assert_called_once_with(query(0x195))
            await receive(at + 0.024, reply(0x195, 30))
            await receive(at + 0.081, NEXT)
            assert (await task)["preset_readback_minutes"] == 30


@pytest.mark.parametrize(("before", "after"), [(COMFORT, BOOST), (BOOST, COMFORT)])
@pytest.mark.parametrize("unsolicited", [False, True])
async def test_interior_batch_preserves_gaps_but_never_authorizes_a_reply(
    hass, monkeypatch, tmp_path, before, after, unsolicited
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, before, timers=True) as peer:
        action = BoostChange(hass, *peer, before, after)
        try:
            async with asyncio.timeout(5):
                while action.session._action is None:
                    if action.task.done():
                        await action.task
                        pytest.fail("No switch action started")
                    await asyncio.sleep(0)
            for _ in range(3):
                await action.rotation(before)

            # Six frames arrive together after a 226 ms pause, ending
            # about 0.9 s before the normally eligible fourth gap.
            base = 100 + action.turn * 4.9
            frames = cycle(before)
            for i, raw in enumerate(frames):
                if 75 <= i < 81:
                    if i == 80:
                        await action.receive(base + 4.006, b"".join(frames[75:81]))
                    continue
                await action.receive(base + i // 2 * 0.1 + (i % 2) * 0.08, raw)
            action.turn += 1
            action.writer.write.assert_not_called()
            if unsolicited:
                # A direct reply before the next trigger is still unsolicited.
                await action.receive(base + 4.89, reply(0x195, 30))
                await action.rejected()
                assert action.session.diagnostics()["handoff_rejections"] == {}
            else:
                # Complete interior telemetry leaves the isolated lead-in
                # intact. The next trigger can now carry the first query.
                await action.early_readback()
                await action.rotation(after, converging=True)
                await action.confirmed()
            assert action.writer.write.call_args_list == action.expected
            action.writer.writelines.assert_not_called()
        finally:
            action.task.cancel()
            await asyncio.gather(action.task, return_exceptions=True)
