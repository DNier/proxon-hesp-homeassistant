"""HA must preserve unknown stored PTC and cooling permissions before any I/O."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import CONF_P2_BINDING, STALE_SECONDS
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.p2_binding import binding_for
from tests import test_bde_ha_replay as replay
from tests.test_bde_control_entities import ALL, REF, command_state, create_entry, ids
from tests.test_bde_receiver_latency import queued
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import COMFORT, ECO3, frame, reply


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
    ("before", "current", "desired", "code"),
    [(COMFORT, "comfort", "eco_winter", 2), (ECO3, "eco_winter", "comfort", 3)],
)
@pytest.mark.parametrize("via_select", [True, False], ids=["ha-select", "runtime"])
async def test_mode_change_stops_before_reservation_and_first_read(
    hass, monkeypatch, tmp_path, before, current, desired, code, via_select
):
    hass.config.config_dir = str(tmp_path)
    options = {REF: True, **ALL}
    options.pop("bde_control_ptc")  # Existing grants never opt into 023F.
    entry = create_entry(hass, options)
    # Simulate loading an existing entry with all legacy grants. Cover both
    # an empty journal and a previous operation whose evidence must survive.
    if via_select:
        old = BdeJournal()
        await old.open(hass, entry)
        await old.reserve(entry, "boost", False, True)
        await old.finish("confirmed", None)
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, before, timers=True) as (
        session,
        writer,
        receive,
    ):
        runtime = session.runtime
        entities = ids(hass)
        entity = entities["mode"]
        assert (
            er.async_get(hass).async_get(entity).unique_id == "panel_bde_control_mode"
        )
        assert hass.states.is_state(entity, current)
        assert runtime.bde_permissions == {"mode", "target", "boost", "eco_level"}
        previous = session.journal.record
        assert previous == (old.record if via_select else None)
        reserve = AsyncMock(side_effect=AssertionError("Unexpected reservation"))
        monkeypatch.setattr(session.journal, "reserve", reserve)

        async def change(option):
            if via_select:
                await hass.services.async_call(
                    "select",
                    "select_option",
                    {"entity_id": entity, "option": option},
                    blocking=True,
                )
            else:
                await runtime.async_bde_control("mode", option)

        runtime.capture.start()
        # Node 30, the 022C candidate and live flags cannot establish stored
        # permissions. Even a direct 0191 matching the request is no substitute.
        candidates = (
            frame("118007", 0x191, b"\x01\0")
            + frame("118000", 0x22C, b"\x01\0")
            + frame("118000", 0x3B6, b"\x03\0\0\0")
            + frame("118000", 0x1F8, b"\0\x08\0\0")
            + reply(0x191, code)
        )
        for at, raw in ((101, reply(0x195, 30)), (102, candidates)):
            await receive(at, raw)
            if raw == candidates:
                assert runtime.diagnostics()["bde_mode_readback"]["mode"] == desired
                assert runtime.get("raw_118007_0191").value == "0100"
            with pytest.raises(HomeAssistantError) as error:
                await change(desired)
            assert error.value.translation_key == "bde_control_mode_preservation"
            info = await async_get_config_entry_diagnostics(hass, entry)
            controls = info["bde_controls"]
            assert controls["mode_refusal"] == {
                "from": current,
                "to": desired,
                "reason": "unknown_permissions",
                "permissions": ["ptc", "cooling"],
                "status": "not_sent",
            }
            assert controls["already_current"] is None
            assert command_state(hass) == ("refused", "mode")
            assert hass.states.is_state(entity, current)
            if raw == candidates:
                # The newer 0191 contradicts the old 020A. The latter is
                # still displayed, but must no longer authorize a follow-up.
                with pytest.raises(HomeAssistantError) as error:
                    await change(current)
                assert error.value.translation_key == "bde_control_panel_conflict"
                assert command_state(hass) == ("refused", "mode")
                assert session.diagnostics()["already_current"] is None
            else:
                await change(current)
                assert command_state(hass) == ("unchanged", "mode")
                assert session.diagnostics()["already_current"] == "mode"
            assert session.diagnostics()["mode_refusal"] is None
            assert session.journal.record == previous
            assert session.pending is None
            assert not session.blocked

        # Once the regular 020A is stale, a direct mode reply alone cannot
        # establish a no-op, much less authorize the requested transition.
        without_mode = (
            b"".join(
                raw
                for raw in replay.cycle(before)
                if not raw.startswith(bytes.fromhex("1180000a02000004"))
            )
            + candidates
        )
        await receive(101 + STALE_SECONDS, without_mode)
        assert runtime.get("operating_mode") is None
        assert runtime.diagnostics()["bde_mode_readback"]["mode"] == desired
        assert hass.states.is_state(entity, "unavailable")
        if via_select:
            # HA skips service targets already reported as unavailable.
            await change(desired)
        else:
            with pytest.raises(HomeAssistantError) as error:
                await change(desired)
            assert error.value.translation_key == "bde_control_unavailable"
        assert runtime.capture.reason == "recording"
        assert [c["hex"] for c in runtime.capture.chunks] == [
            reply(0x195, 30).hex(),
            candidates.hex(),
            without_mode.hex(),
        ]
        assert entry.options == {**options, CONF_P2_BINDING: binding_for(entry)}
        assert ids(hass) == entities
        assert runtime.bde_permissions == {"mode", "target", "boost", "eco_level"}
        reserve.assert_not_called()
        assert session.attempted == session.confirmed == 0
        assert session.sent_bytes == runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
        persisted = BdeJournal()
        await persisted.open(hass, entry)
        assert not persisted.error
        assert persisted.record == previous
