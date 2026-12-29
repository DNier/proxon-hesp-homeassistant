"""Each HA request must own its outcome, including refusals before reservation."""

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from tests import test_bde_ha_replay as replay
from tests.test_bde_automation import status_id
from tests.test_bde_control_entities import ALL, REF, command_state, create_entry, ids
from tests.test_bde_eco_action_ha import EcoPanel
from tests.test_bde_transaction import ECO2, ECO3, reply


@pytest.fixture
async def panel(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    monkeypatch.setattr(replay, "create_entry", lambda *_: entry)
    async with replay.replay(hass, monkeypatch, ECO3, timers=True) as peers:
        yield EcoPanel(hass, *peers)


async def select(hass, key, option, context):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": ids(hass)[key], "option": option},
        context=context,
        blocking=True,
    )


@pytest.mark.parametrize(
    "key, option, error",
    [
        ("mode", "eco_winter", None),
        ("mode", "comfort", "bde_control_panel_conflict"),
        ("eco_level", "3", "bde_control_eco_unknown"),
    ],
)
async def test_identical_commands_keep_their_own_context_only_at_dispatch(
    panel, hass, key, option, error
):
    sensor = status_id(hass)
    if error == "bde_control_panel_conflict":
        # The panel reports boost on while cyclic 01F8 still says off.
        await panel.receive(101, reply(0x19A, 1))
    for _ in range(2):
        context = Context()
        if error:
            with pytest.raises(HomeAssistantError) as exc:
                await select(hass, key, option, context)
            assert exc.value.translation_key == error
        else:
            await select(hass, key, option, context)
        assert command_state(hass) == ("refused" if error else "unchanged", key)
        state = hass.states.get(sensor)
        assert state.context.id == context.id
        assert panel.session.command_context is None
        # A diagnostic refresh must not cause another state change.
        for _ in range(3):
            panel.session.runtime._notify_diagnostics()
            assert hass.states.get(sensor).last_changed == state.last_changed
            assert hass.states.get(sensor).context.id == context.id
    panel.writer.write.assert_not_called()
    assert panel.session.journal.record is None


async def test_eco_refusal_cannot_republish_an_earlier_confirmation(panel, hass):
    await panel.transition(ECO3, ECO2)
    session = panel.session
    record = session.journal.record
    assert record.status == "confirmed"
    await panel.select(2)
    assert command_state(hass) == ("unchanged", "eco_level")
    await panel.receive(135, reply(0x196, 3))
    assert panel.state == "2" and panel.stored == 3
    context = Context()
    with pytest.raises(HomeAssistantError) as exc:
        await select(hass, "eco_level", "2", context)
    assert exc.value.translation_key == "bde_control_eco_unknown"
    assert command_state(hass) == ("refused", "eco_level")
    assert hass.states.get(status_id(hass)).context.id == context.id
    assert session.already_current is None
    assert session.journal.record == record
    assert session.confirmed == session.attempted == 1
    assert panel.writer.write.call_args_list == panel.expected


async def test_eco_refusal_supersedes_mode_error_and_clears_on_fresh_request(
    panel, hass
):
    session = panel.session
    await panel.receive(100.5, reply(0x19A, 1))
    with pytest.raises(HomeAssistantError) as exc:
        await select(hass, "mode", "comfort", Context())
    assert exc.value.translation_key == "bde_control_panel_conflict"
    assert session.diagnostics()["panel_conflict"] == "intensive_ventilation"
    await panel.receive(100.8, b"".join(replay.cycle(ECO3)))
    with pytest.raises(HomeAssistantError) as exc:
        await panel.select(3)
    assert exc.value.translation_key == "bde_control_eco_unknown"
    assert command_state(hass) == ("refused", "eco_level")
    assert session.diagnostics()["panel_conflict"] is None
    await panel.receive(101, reply(0x196, 3))
    assert command_state(hass) == ("refused", "eco_level")
    await panel.select(3)
    assert command_state(hass) == ("unchanged", "eco_level")
    panel.writer.write.assert_not_called()
    assert session.journal.record is None
