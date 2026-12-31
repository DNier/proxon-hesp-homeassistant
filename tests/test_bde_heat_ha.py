"""HA operations on the synthetic reference P2, without a gateway."""

import asyncio
from unittest.mock import AsyncMock, call

import pytest
import voluptuous as vol
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import DOMAIN
from tests import test_bde_ha_replay as panel
from tests.test_bde_control_entities import GRANTS, REF, create_entry, ids
from tests.test_bde_ptc import trial as trial
from tests.test_bde_result import _check
from tests.test_bde_transaction import COMFORT, TRIGGER, frame, query
from tests.test_ptc_panel_trace import _sequence


@pytest.fixture
async def heating(hass, monkeypatch, tmp_path, trial):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, GRANTS["ptc"]: True})
    monkeypatch.setattr(panel, "create_entry", lambda *_: entry)
    regular = [raw for i, (_, raw) in enumerate(trial[0].frames) if i != 1]
    monkeypatch.setattr(panel, "cycle", lambda _: regular)
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        yield session, writer, feed, trial


async def run(heating, command, target, *, read=False, fault=None, start=101):
    session, writer, feed, trial = heating
    rows = _sequence(trial, target)
    if read:
        rows = rows[:4]
    expected = []
    task = asyncio.create_task(command)
    try:
        async with asyncio.timeout(6):
            while session._action is None:
                if task.done():
                    await task
                    pytest.fail("No transaction")
                await asyncio.sleep(0)
            for turn in range(-4, len(rows)):
                item = rows[max(0, turn)]
                for i, (stamp, raw) in enumerate(item.frames):
                    if turn < 0 and i == 1:
                        continue
                    if i == 1:
                        packet = (
                            query(item.address)
                            if item.setting is None
                            else frame("314000", 0x023F, bytes((target, 0)))
                        )
                        expected.append(call(packet))
                        assert writer.write.call_args_list == expected
                    if fault is not None and (turn, i) == fault[:2]:
                        raw = fault[2]
                    await feed(start + stamp / 1e9 + (4 + min(0, turn)) * 4.9, raw)
                    if session.pending is None or session.pending.done():
                        return await task
            assert not task.done()
            await feed(start + (len(rows) + 4) * 4.9, TRIGGER)
            result = await task
            assert writer.write.call_args_list == expected
            return result
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def switch(hass, target, ctx):
    return hass.services.async_call(
        "switch",
        "turn_on" if target else "turn_off",
        {"entity_id": ids(hass)["ptc"]},
        blocking=True,
        context=ctx,
    )


def service(hass, heating, name, ctx, **data):
    return hass.services.async_call(
        DOMAIN,
        name,
        {"config_entry_id": heating[0].entry.entry_id, **data},
        blocking=True,
        context=ctx,
        return_response=name == "read_bde_permissions",
    )


@pytest.mark.parametrize("target", [False, True])
async def test_switch_reads_both_choices_and_writes_only_023f(hass, heating, target):
    session, writer, _, _ = heating
    entity = ids(hass)["ptc"]
    assert hass.states.is_state(entity, "unknown")
    ctx = Context()
    await run(heating, switch(hass, target, ctx), target)
    assert session.command_status() == ("confirmed", "ptc")
    assert session.attempted == 1
    assert session.journal.record.previous is (not target)
    assert len(writer.write.call_args_list) == 11
    expected = "on" if target else "off"
    assert hass.states.is_state(entity, expected)
    assert (await _check(hass, ctx, "ptc", expected))["status"] == "confirmed"
    with pytest.raises(HomeAssistantError):
        await _check(hass, ctx, "ptc", expected)
    await switch(hass, target, Context())
    assert session.command_status() == ("unchanged", "ptc")
    assert writer.write.call_count == 11


@pytest.mark.parametrize("check", ["read", "unchanged"])
async def test_unknown_needs_four_reads_and_no_write(hass, heating, check):
    session, writer, _, _ = heating
    ctx = Context()
    if check == "read":
        cmd = service(hass, heating, "read_bde_permissions", ctx)
    else:
        cmd = switch(hass, True, ctx)
    result = await run(heating, cmd, False, read=True)
    assert writer.write.call_count == 4
    assert not session.attempted
    if check == "read":
        assert result == {
            "mode": "comfort",
            "heat_elements": True,
            "active_cooling": True,
        }
        assert session.journal.record is None
    else:
        assert (await _check(hass, ctx, "ptc", "on"))["status"] == "unchanged"
    assert not session.blocked


@pytest.mark.parametrize(
    "fault",
    [
        (1, 1, frame("124000", 0x022A, bytes(2))),
        (3, 1, frame("124000", 0x028F, bytes(2))),
        (3, 62, frame("118000", 0x022C, bytes(2))),
        (3, 60, frame("118000", 0x020A, b"\x02\0")),
        (4, 1, frame("13c000", 0x028F)),
        (5, 1, frame("124000", 0x023F, b"\x01\0")),
        (6, 1, frame("124000", 0x028F, b"\x01\0")),
        (8, 1, frame("124000", 0x022A, bytes(2))),
        (10, 62, frame("118000", 0x022C, bytes(2))),
    ],
)
async def test_intervention_or_incomplete_echo_never_retries(hass, heating, fault):
    session, writer, _, _ = heating
    with pytest.raises(HomeAssistantError):
        await run(heating, switch(hass, False, Context()), False, fault=fault)
    sent = fault[0] >= 4
    assert session.blocked is sent
    assert session.journal.record.status == ("unconfirmed" if sent else "aborted")
    assert sum(c.args[0][0] == 0x31 for c in writer.write.call_args_list) == int(sent)
    if fault[0] == 6:
        persisted = BdeJournal()
        await persisted.open(hass, session.entry)
        assert persisted.blocked
        writer.write.reset_mock()
        result = await run(
            heating,
            service(hass, heating, "read_bde_permissions", Context()),
            True,
            read=True,
            start=171,
        )
        assert result["heat_elements"] is False
        assert session.command_status() == ("reconciled", "ptc")
        assert session.journal.record.status == "unconfirmed"
        assert not session.blocked
        assert writer.write.call_count == 4


@pytest.mark.parametrize(
    ("code", "mode", "heat", "cooling"),
    [
        (0, "off", False, False),
        (1, "eco_summer", False, True),
        (2, "eco_winter", True, False),
        (3, "comfort", True, True),
        (4, "stove", True, False),
    ],
)
async def test_target_menu_never_resets_hidden_choices(
    hass, heating, code, mode, heat, cooling
):
    session, writer, feed, _ = heating
    sensor = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "panel_operating_mode"
    )
    for field, applies in (("heat_elements", heat), ("active_cooling", cooling)):
        if applies:
            continue
        with pytest.raises(HomeAssistantError) as err:
            await service(
                hass,
                heating,
                "set_bde_mode",
                Context(),
                mode=mode,
                **{field: False},
            )
        assert err.value.translation_key == "bde_mode_field"
    await feed(102, frame("118000", 0x020A, bytes((code, 0))))
    state = hass.states.get(sensor)
    assert state.state == mode
    assert state.attributes["heat_elements"] == (
        "unknown" if heat else "not_applicable"
    )
    assert state.attributes["active_cooling"] == (
        "unknown" if cooling else "not_applicable"
    )
    writer.write.assert_not_called()
    assert session.journal.record is None


@pytest.mark.parametrize(
    ("fields", "changes"),
    [
        ({"mode": "off"}, {"mode": "off"}),
        ({"mode": "comfort"}, {"mode": "comfort"}),
        (
            {"mode": "eco_winter", "heat_elements": False},
            {"mode": "eco_winter", "ptc": False},
        ),
        (
            {"mode": "eco_summer", "active_cooling": "no"},
            {"mode": "eco_summer", "cooling": False},
        ),
        ({"mode": "stove", "heat_elements": "yes"}, {"mode": "stove", "ptc": True}),
        ({"active_cooling": False}, {"cooling": False}),
        (
            {"mode": "comfort", "heat_elements": "no", "active_cooling": "yes"},
            {"mode": "comfort", "ptc": False, "cooling": True},
        ),
    ],
)
async def test_set_bde_mode_forwards_only_explicit_choices(
    hass, heating, monkeypatch, fields, changes
):
    session, writer, _, _ = heating
    dispatch = AsyncMock(return_value={"status": "confirmed"})
    monkeypatch.setattr(session, "set_panel", dispatch, raising=False)
    ctx = Context()
    result = await hass.services.async_call(
        DOMAIN,
        "set_bde_mode",
        {"config_entry_id": session.entry.entry_id, **fields},
        blocking=True,
        context=ctx,
        return_response=True,
    )
    dispatch.assert_awaited_once_with(changes, ctx)
    assert result == dispatch.return_value
    writer.write.assert_not_called()


async def test_empty_or_invalid_panel_changes_cannot_dispatch(
    hass, heating, monkeypatch
):
    session, _, _, _ = heating
    dispatch = AsyncMock()
    monkeypatch.setattr(session, "set_panel", dispatch, raising=False)
    with pytest.raises(HomeAssistantError) as err:
        await service(hass, heating, "set_bde_mode", Context())
    assert err.value.translation_key == "bde_control_invalid"
    for field, value in (
        ("heat_elements", None),
        ("active_cooling", 0),
        ("mode", "auto"),
    ):
        with pytest.raises(vol.Invalid):
            await service(hass, heating, "set_bde_mode", Context(), **{field: value})
    dispatch.assert_not_awaited()


@pytest.mark.parametrize("choices", [{"heat_elements": False}, {"heat_elements": "no"}])
async def test_combined_action_changes_only_heat(hass, heating, choices):
    ctx = Context()
    await run(heating, service(hass, heating, "set_bde_mode", ctx, **choices), False)
    assert (await _check(hass, ctx, "ptc", "off"))["status"] == "confirmed"
    sensor = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "panel_operating_mode"
    )
    state = hass.states.get(sensor)
    assert state.attributes["heat_elements"] == "no"
    assert state.attributes["active_cooling"] == "yes"


async def test_explicit_cooling_requires_its_own_grant_even_on_repeat(hass, heating):
    session, writer, feed, trial = heating
    for exchange in trial[:2]:
        for stamp, raw in exchange.frames:
            await feed(101 + stamp / 1e9, raw)
    assert session.heat_readback() is True
    assert session.permission_attributes()["active_cooling"] == "unknown"
    with pytest.raises(HomeAssistantError):
        await service(
            hass,
            heating,
            "set_bde_mode",
            Context(),
            heat_elements=True,
            active_cooling=True,
        )
    assert session.journal.record is None
    writer.write.assert_not_called()


@pytest.mark.parametrize(
    "packet",
    [
        frame("13c000", 0x023F),
        frame("124000", 0x028F, bytes(2)),
        TRIGGER + frame("13c000", 0x023F),
        frame("13c000", 0x023F)[:8],
    ],
)
async def test_bde_priority_during_reservation(hass, heating, monkeypatch, packet):
    session, writer, feed, _ = heating
    reserve = session.journal.reserve

    async def intervening(*args):
        await reserve(*args)
        await feed(101, packet)

    monkeypatch.setattr(session.journal, "reserve", intervening)
    with pytest.raises(HomeAssistantError):
        async with asyncio.timeout(3):
            await switch(hass, False, Context())
    assert session.journal.record.status == "aborted"
    writer.write.assert_not_called()


async def test_late_read_does_not_reconcile(hass, heating, monkeypatch):
    from custom_components.proxon_hesp.hesp.bde_heat import HeatPermission

    session, writer, _, _ = heating
    await session.journal.reserve(session.entry, "ptc", True, None)
    old = session.journal.record
    original = HeatPermission.feed

    def late(self, data, now, **kwargs):
        result = original(self, data, now, **kwargs)
        if self.confirmed:
            self.deadline = now
        return result

    monkeypatch.setattr(HeatPermission, "feed", late)
    with pytest.raises(HomeAssistantError):
        await run(
            heating,
            service(hass, heating, "read_bde_permissions", Context()),
            False,
            read=True,
        )
    assert writer.write.call_count == 4
    assert session.blocked and session.journal.record == old


async def test_heat_needs_a_new_comfort_target_after_eco(hass, heating):
    session, writer, feed, _ = heating
    entity = ids(hass)["ptc"]
    await feed(101, frame("118000", 0x020A, bytes((2, 0))))
    await feed(102, frame("118000", 0x020A, bytes((3, 0))))
    assert hass.states.is_state(entity, "unavailable")
    with pytest.raises(HomeAssistantError):
        await service(hass, heating, "set_bde_mode", Context(), heat_elements=False)
    await feed(103, COMFORT.telemetry()[1][1])
    assert hass.states.is_state(entity, "unknown")
    assert session.journal.record is None
    writer.write.assert_not_called()


async def test_no_toggle_or_write_without_grant(hass, heating):
    session, writer, _, _ = heating
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "toggle", {"entity_id": ids(hass)["ptc"]}, blocking=True
        )
    session.configure(frozenset())
    for name, fields in (
        ("read_bde_permissions", {}),
        ("set_bde_mode", {"heat_elements": True}),
    ):
        with pytest.raises(HomeAssistantError):
            await service(hass, heating, name, Context(), **fields)
    assert session.journal.record is None
    writer.write.assert_not_called()


async def test_auto_read_idle_comfort(hass, monkeypatch, tmp_path):
    """Both stored values arrive with boost off, without a SET or journal entry."""
    from custom_components.proxon_hesp.const import CONF_BDE_AUTO_READ
    from tests.test_bde_transaction import reply

    hass.config.config_dir = str(tmp_path)
    entry = create_entry(
        hass,
        {
            REF: True,
            GRANTS["boost"]: True,
            GRANTS["ptc"]: True,
            CONF_BDE_AUTO_READ: True,
        },
    )
    monkeypatch.setattr(panel, "create_entry", lambda *_: entry)
    regular = panel.cycle(COMFORT)
    for i, point in enumerate(range(0x2D0, 0x2D6)):
        regular[81 + 2 * i] = frame("108000", point, b"\x01\0")
        regular[82 + 2 * i] = frame("224000", point, bytes(4))
    regular[57] = frame("118000", 0x022C, bytes((1, 0)))
    monkeypatch.setattr(panel, "cycle", lambda _: regular)
    expected = [
        (query(0x195), reply(0x195, 30)),
        (query(0x191), reply(0x191, COMFORT.mode)),
        *(
            (query(dp), frame("124000", dp, bytes((dp == 0x22A, 0))))
            for dp in (0x22A, 0x23F, 0x28F)
        ),
    ]
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        for turn in range(4):
            for i, raw in enumerate(regular):
                at = 101 + turn * 4.9 + (i // 2 * 100 + i % 2 * 80) / 1000
                n = writer.write.call_count
                await feed(at, raw)
                if writer.write.call_count > n:
                    packet, response = expected[n]
                    assert writer.write.call_args == call(packet)
                    await feed(at + 0.021, response)
                if session.pending is not None and session.pending.done():
                    await session._refresh_task
            if turn in (0, 1):
                session.refresh_settings(at)
                await asyncio.sleep(0)
        assert writer.write.call_count == len(expected)
        assert session.attempted == 0 and session.journal.record is None
        assert session.command_status() == ("idle", None)
        assert hass.states.is_state(ids(hass)["ptc"], "off")
        duration = er.async_get(hass).async_get_entity_id(
            "number", DOMAIN, "panel_bde_control_duration"
        )
        assert float(hass.states.get(duration).state) == 30
        assert session.display_setting("ptc", "comfort") is False
        assert session.display_setting("duration", "comfort") == 30
        assert session.display_setting("ptc", "eco_winter") is None
        with monkeypatch.context() as tick:
            tick.setattr(panel.bde_session.time, "monotonic", lambda: at + 40)
            assert session.heat_readback() is None
            assert session.display_setting("ptc", "comfort") is False
            assert session.display_setting("duration", "comfort") == 30
            tick.setattr(panel.bde_session.time, "monotonic", lambda: at + 301)
            assert session.display_setting("duration", "comfort") is None
        await feed(at + 1, None)
        assert session.display_setting("ptc", "comfort") is None
        assert session.display_setting("duration", "comfort") is None
