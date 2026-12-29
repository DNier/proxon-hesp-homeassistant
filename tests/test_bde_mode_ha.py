"""Exercise mode feedback and preservation of both stored BDE choices in HA."""

import asyncio
from unittest.mock import call

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import DOMAIN, STALE_SECONDS
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import command_state, ids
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
async def test_mode_change_checks_both_stored_choices(
    hass, monkeypatch, tmp_path, before, after, desired, changed
):
    """Only 0191 may be written, even when a hidden choice differs afterward."""
    hass.config.config_dir = str(tmp_path)
    cycle = replay.cycle
    heat, cool = before == COMFORT, before != COMFORT

    def with_cooling_report(state):
        regular = cycle(state)
        regular[57] = frame("118000", 0x022C, bytes((cool, 0)))
        return regular

    monkeypatch.setattr(replay, "cycle", with_cooling_report)
    async with replay.replay(hass, monkeypatch, before, grant="mode") as (
        session,
        writer,
        receive,
    ):
        entity = ids(hass)["mode"]
        assert (
            er.async_get(hass).async_get(entity).unique_id == "panel_bde_control_mode"
        )
        assert session.runtime.bde_permissions == {"mode"}
        ctx = Context()
        if before == COMFORT:
            request = hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": entity, "option": desired},
                blocking=True,
                context=ctx,
            )
        else:
            request = hass.services.async_call(
                DOMAIN,
                "set_bde_mode",
                {"config_entry_id": session.entry.entry_id, "mode": desired},
                blocking=True,
                context=ctx,
                return_response=True,
            )

        def choices(*, readback=False):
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
        task = asyncio.create_task(request)
        try:
            async with asyncio.timeout(6):
                first = await replay.await_query(
                    session, writer, receive, task, before, 0x022A
                )
                for turn, (packet, response) in enumerate(exchanges):
                    regular = replay.cycle(before if turn < 4 else after)
                    at = first + turn * 4.9
                    if turn:
                        await receive(at, regular[0])
                    expected.append(call(packet))
                    assert writer.write.call_args_list == expected
                    await receive(at + 0.021, response)
                    if turn >= 6 and changed == int.from_bytes(packet[3:7], "little"):
                        break
                    for index, raw in enumerate(regular[1:], 1):
                        offset = (index // 2 * 100 + index % 2 * 80) / 1000
                        await receive(at + offset, raw)
                if changed is not None:
                    with pytest.raises(HomeAssistantError):
                        await task
                    assert session.blocked
                    assert session.journal.record.status == "unconfirmed"
                    with pytest.raises(HomeAssistantError):
                        await _check(hass, ctx, "mode", desired)
                else:
                    response = await task
                    if before == ECO3:
                        assert response == {
                            "mode": desired,
                            "settings": {"mode": "confirmed"},
                        }
                    assert hass.states.is_state(entity, desired)
                    assert command_state(hass) == ("confirmed", "mode")
                    assert not session.blocked
                    assert (await _check(hass, ctx, "mode", desired))[
                        "status"
                    ] == "confirmed"
                    assert session.permission_attributes() == {
                        "heat_elements": "yes" if heat else "no",
                        "active_cooling": "yes" if cool else "not_applicable",
                    }
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert writer.write.call_args_list == expected
        writer.writelines.assert_not_called()
        assert session.attempted == 1
        assert session.confirmed == int(changed is None)
        persisted = BdeJournal()
        await persisted.open(hass, session.entry)
        assert not persisted.error and persisted.record == session.journal.record
