"""A pause before the first eligible trigger is not a request or a retry."""

import asyncio

import pytest

from tests.test_bde_ha_boost_transitions import BoostChange
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import BOOST, COMFORT, TRIGGER, reply


@pytest.mark.parametrize(("before", "after"), [(COMFORT, BOOST), (BOOST, COMFORT)])
@pytest.mark.parametrize("unsolicited", [False, True])
async def test_early_batch_requires_new_gaps_and_no_unrequested_reply(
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
                # A fixed recording might contain this direct response
                # even though we skipped the corresponding pre-read.
                await action.receive(base + 4.9, TRIGGER)
                await action.receive(base + 4.921, reply(0x195, 30))
                await action.rejected()
                assert action.session.diagnostics()["handoff_rejections"] == {}
            else:
                # A responsive peer only replies after an actual request.
                for _ in range(3):
                    await action.rotation(before)
                action.writer.write.assert_not_called()
                await action.early_readback()
                await action.rotation(after, converging=True)
                await action.confirmed()
            assert action.writer.write.call_args_list == action.expected
            action.writer.writelines.assert_not_called()
        finally:
            action.task.cancel()
            await asyncio.gather(action.task, return_exceptions=True)
