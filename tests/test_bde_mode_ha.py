"""Exercise mode feedback and preservation of both stored BDE choices in HA."""

import asyncio
from unittest.mock import call

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import DOMAIN, STALE_SECONDS
from custom_components.proxon_hesp.hesp.bde_settings import PanelChange
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import (
    GRANTS,
    REF,
    command_state,
    create_entry,
    ids,
)
from tests.test_bde_receiver_latency import queued
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import COMFORT, ECO3, frame, query, reply


@pytest.mark.parametrize("cut", [1, 7, 11])
@pytest.mark.parametrize("settled", [False, True], ids=["ambiguous", "settled"])
async def test_split_mode_reply_cannot_release_an_automation(hass, panel, cut, settled):
    """The same unresolved 0191 must veto both an old step and a new one."""
    ctx = Context()
    await _select_mode(hass, ctx)
    direct = reply(0x191, 2)
    regular = ECO3.telemetry()[2][1]
    runtime = panel.session.runtime
    await panel.receive(100.5, direct)
    assert runtime.diagnostics()["bde_mode_readback"]["mode"] == "eco_winter"
    await panel.receive(101, direct[:cut])
    await panel.receive(102, direct[cut:])
    # The checksum was accepted twice. Only the second delivery was split.
    assert runtime.decoder.stats.bde_mode_replies == 2
    assert runtime.diagnostics()["bde_mode_readback"] is None
    assert not runtime.decoder.incomplete_reading
    if settled:
        await panel.receive(103, regular)
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx)
    assert error.value.translation_key == "bde_result_missing"
    if not settled:
        with pytest.raises(HomeAssistantError) as error:
            await _select_mode(hass, Context())
        assert error.value.translation_key == "bde_control_panel_conflict"
        await panel.receive(103, regular)
    new = Context()
    await _select_mode(hass, new)
    assert (await _check(hass, new))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


async def test_matching_mode_and_node_30_reports_leave_result_usable(hass, panel):
    ctx = Context()
    await _select_mode(hass, ctx)
    await panel.receive(101, reply(0x191, 2) + frame("118007", 0x191, b"\x03\0"))
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("delay", "age"),
    [
        (STALE_SECONDS - 0.001, STALE_SECONDS - 0.001),
        (STALE_SECONDS, STALE_SECONDS),
        (10, STALE_SECONDS),
    ],
)
async def test_cached_mode_does_not_gain_lifetime_while_ha_waits(
    hass, panel, monkeypatch, delay, age
):
    direct = reply(0x191, 2)
    regular = ECO3.telemetry()[2][1]
    others = b"".join(raw for raw in replay.cycle(ECO3) if raw != regular)
    await panel.receive(100.5, direct)
    await queued(panel.receive, monkeypatch, 101, regular, delay)
    await panel.receive(101 + age, others)
    assert panel.session.runtime.diagnostics()["bde_mode_readback"] is None
    ctx = Context()
    if age == STALE_SECONDS:
        with pytest.raises(HomeAssistantError):
            await panel.session.runtime.async_bde_control(
                "mode", "eco_winter", context=ctx
            )
        with pytest.raises(HomeAssistantError):
            await _check(hass, ctx)
        # Another independently timed 020A restores only future requests.
        await panel.receive(102 + age, regular)
        ctx = Context()
    await _select_mode(hass, ctx)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("before", "after", "desired", "changed"),
    [
        (COMFORT, ECO3, "eco_winter", None),
        (ECO3, COMFORT, "comfort", None),
        (COMFORT, ECO3, "eco_winter", 0x022A),
        (ECO3, COMFORT, "comfort", 0x028F),
    ],
)
async def test_mode_change_checks_choices_only_for_combined_requests(
    hass, monkeypatch, tmp_path, before, after, desired, changed
):
    """Use just 0191 for mode alone. Stop combined changes on a flag conflict."""
    hass.config.config_dir = str(tmp_path)
    cycle = replay.cycle
    heat, cool = before == COMFORT, before != COMFORT
    combined = changed is not None
    if combined:
        entry = create_entry(
            hass, {REF: True, GRANTS["mode"]: True, GRANTS["ptc"]: True}
        )
        monkeypatch.setattr(replay, "create_entry", lambda *_: entry)

    def with_cooling_report(state):
        regular = cycle(state)
        # Short board read pairs within one real-length rotation.
        for index, point in zip(range(82, 94, 2), range(0x2D0, 0x2D6), strict=True):
            regular[index - 1] = frame("108000", point, b"\x01\0")
            regular[index] = frame("224000", point, bytes(4))
        regular[93] = frame("108000", 0x2D7, b"\x01\0")
        regular[94] = frame("224000", 0x2D7, bytes(4))
        if before == ECO3 and not combined:
            # Short board reads and acknowledgements have the same rhythm.
            for i, (dp, arg, size) in enumerate(
                (
                    (0x0519, 1, 2),
                    (0x0330, 0, 4),
                    (0x0123, 1, 2),
                    (0x020F, 1, 2),
                    (0x051D, 2, 4),
                    (0x051E, 2, 4),
                )
            ):
                regular[3 + i * 2] = frame("108000", dp, bytes((arg, 0)))
                regular[4 + i * 2] = frame("224000", dp, bytes(size))
            for i, dp in enumerate((0x0229, 0x022A, 0x03B6)):
                regular[15 + i * 2] = frame("118000", dp, bytes(4))
                regular[16 + i * 2] = frame("234000", dp)
            regular[21] = frame("108000", 0x00ED, b"\x01\0")
            regular[22] = frame("224000", 0x00ED, bytes(4))
            regular[23] = frame("108000", 0x00EE, b"\x01\0")
            regular[24] = frame("224000", 0x00EE, bytes(4))
            regular[25] = frame("108000", 0x0105, b"\x01\0")

        if state == after:
            # The valve word changed immediately after the mode SET on the P2.
            regular[31] = frame("224000", 0x6C, bytes.fromhex("67000000"))
        regular[57] = frame("118000", 0x022C, bytes((cool, 0)))
        return regular

    monkeypatch.setattr(replay, "cycle", with_cooling_report)
    if before == ECO3 and not combined:
        dispatch = PanelChange.dispatch_time
        readbacks = reservations = 0

        def late_slot(self, earliest, evaluated, clock, **kwargs):
            nonlocal readbacks, reservations
            if self.prepared_step == "set":
                reservations += 1
                if reservations == 1:
                    return None
            if self.prepared_step == "readback":
                readbacks += 1
                # Miss the first 0191 slot after the ACK.
                if readbacks == 1:
                    return None
            return dispatch(self, earliest, evaluated, clock, **kwargs)

        monkeypatch.setattr(PanelChange, "dispatch_time", late_slot)
    async with replay.replay(hass, monkeypatch, before, grant="mode") as (
        session,
        writer,
        receive,
    ):
        entity = ids(hass)["mode"]
        assert (
            er.async_get(hass).async_get(entity).unique_id == "panel_bde_control_mode"
        )
        assert session.runtime.bde_permissions == (
            {"mode", "ptc"} if combined else {"mode"}
        )
        ctx = Context()
        if before == COMFORT and not combined:
            request = hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": entity, "option": desired},
                blocking=True,
                context=ctx,
            )
        else:
            data = {"config_entry_id": session.entry.entry_id, "mode": desired}
            if combined:
                data["heat_elements"] = not heat
            request = hass.services.async_call(
                DOMAIN,
                "set_bde_mode",
                data,
                blocking=True,
                context=ctx,
                return_response=True,
            )

        def choices(*, readback=False):
            if not combined:
                return
            for point, value in ((0x022A, cool), (0x023F, heat), (0x028F, heat)):
                if readback and point == changed:
                    value = not value
                yield query(point), frame("124000", point, bytes((value, 0)))

        exchanges = [
            *choices(),
            (query(0x191), reply(0x191, before.mode)),
            (frame("314000", 0x191, bytes((after.mode, 0))), frame("13c000", 0x191)),
            (query(0x191), reply(0x191, after.mode)),
            *choices(readback=True),
        ]
        expected = []
        set_index = 4 if combined else 1
        batch_start = set_at = None
        # The idle connection sees a full rotation before the user taps.
        for index, raw in enumerate(replay.cycle(before)):
            await receive(101 + (index // 2 * 100 + index % 2 * 80) / 1000, raw)
        writer.write.assert_not_called()
        task = asyncio.create_task(request)
        receipt = None
        try:
            async with asyncio.timeout(6):
                while session._action is None:
                    if task.done():
                        await task
                        pytest.fail("No mode change")
                    await asyncio.sleep(0)
                for index in range(294):
                    pos = index % 98
                    turn = len(expected)
                    regular = replay.cycle(before if turn <= set_index else after)
                    raw = regular[pos]
                    if batch_start is not None and index < batch_start + 3:
                        # Field return: isolated ACK, then request + response
                        # + next request in one TCP callback, 183 ms after lead.
                        assert turn == 2
                        if index == batch_start + 2:
                            batch = b"".join(regular[pos - 2 : pos + 1])
                            assert set_at is not None
                            await receive(set_at + 0.183, batch)
                            assert writer.write.call_count == turn
                        continue
                    if before == COMFORT and not combined:
                        # The direct reply is isolated. Its following regular
                        # pair is received together, 145 ms after the lead.
                        if index == 83:
                            continue
                        if index == 84:
                            await receive(105.9 + 4.245, b"".join(regular[83:85]))
                            continue
                        # TCP delivery delay away from the actual send.
                        if 10 <= pos < 17:
                            continue
                        if pos == 17:
                            raw = b"".join(regular[10:18])
                    at = 105.9 + (index // 2 * 100 + index % 2 * 80) / 1000
                    await receive(at, raw)
                    if writer.write.call_count > turn:
                        packet, response = exchanges[turn]
                        expected.append(call(packet))
                        assert writer.write.call_args_list == expected
                        await receive(at + 0.021, response)
                        if before == COMFORT and not combined and turn == 2:
                            # No further telemetry before the selector returns.
                            await task
                            assert hass.states.is_state(entity, desired)
                            assert command_state(hass) == ("confirming", "mode")
                            receipt = asyncio.create_task(
                                _check(hass, ctx, "mode", desired)
                            )
                            await asyncio.sleep(0)
                            assert not receipt.done()
                        if before == ECO3 and not combined and turn in (1, 2):
                            state = hass.states.get(entity)
                            if turn == 1:
                                set_at = at
                                batch_start = index + 1
                                assert state.state == "eco_winter"  # ACK only
                            else:
                                assert state.state == "comfort"
                                assert state.attributes["source"] == "bde_readback"
                                assert state.attributes["write_blocked"]
                                assert not task.done()
                        if turn >= 6 and changed == int.from_bytes(
                            packet[3:7], "little"
                        ):
                            break
                    if session.pending is None or session.pending.done():
                        break
                assert at - 105.9 < (15 if changed is None else 10)
                if combined:
                    assert len(expected) >= 7
                    with pytest.raises(HomeAssistantError):
                        await task
                    assert session.blocked
                    assert session.journal.record.status == "unconfirmed"
                    with pytest.raises(HomeAssistantError):
                        await _check(hass, ctx, "mode", desired)
                else:
                    response = await task
                    assert len(expected) == len(exchanges) == 3
                    if before == ECO3:
                        assert reservations == 2 and readbacks == 2
                        assert response == {
                            "mode": desired,
                            "settings": {"mode": "confirmed"},
                        }
                    assert hass.states.is_state(entity, desired)
                    assert "source" not in hass.states.get(entity).attributes
                    result = await (receipt or _check(hass, ctx, "mode", desired))
                    assert result["status"] == "confirmed"
                    assert command_state(hass) == ("confirmed", "mode")
                    assert not session.blocked
                    assert session.permission_attributes() == {
                        "heat_elements": "unknown",
                        "active_cooling": "unknown" if cool else "not_applicable",
                    }
        finally:
            tasks = [task] if receipt is None else [task, receipt]
            for pending in tasks:
                pending.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert writer.write.call_args_list == expected
        writer.writelines.assert_not_called()
        assert session.attempted == 1
        assert session.confirmed == int(changed is None)
        persisted = BdeJournal()
        await persisted.open(hass, session.entry)
        assert not persisted.error and persisted.record == session.journal.record
