"""A fresh panel reply can veto a repair without being a display value."""

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import bde_session, coordinator
from custom_components.proxon_hesp.fan_observation import FanObservation
from custom_components.proxon_hesp.hesp.decoder import (
    BDE_FAN_POINTS,
    BDE_MODE_KEY,
    Reading,
)
from tests.test_bde_ha_replay import cycle
from tests.test_bde_recovery import restart
from tests.test_bde_recovery import synthetic_cycle as synthetic_cycle
from tests.test_bde_transaction import ECO2, ECO3, TRIGGER, frame, reply

ECO = BDE_FAN_POINTS[0x0196]


@pytest.mark.parametrize("stored", (3, 5), ids=("different", "rejected"))
@pytest.mark.parametrize("context", ("no-mode", "first-demand", "changed", "gap"))
async def test_fresh_panel_reply_blocks_eco_repair_after_restart(
    hass, monkeypatch, tmp_path, stored, context
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        rt = session.runtime
        previous = session.journal.record
        operation = previous.operation_id

        def receive(raw):
            # Mirror the real receiver's ordering for both independent parsers.
            feed(raw)
            rt.decoder.feed(raw)

        regular = cycle(ECO2)
        if context == "no-mode":
            receive(frame("118000", 0x20A, b"\xff\0"))
        else:
            receive(regular[59])  # 020A Eco winter
        if context == "changed":
            receive(cycle(ECO3)[69])  # 00E1 demand 3
        receive(reply(0x196, stored))
        if context == "gap":
            clock.now += 6.1  # mode expired, direct answer still fresh
        for raw in regular * 3 + [TRIGGER]:
            receive(raw)

        assert session._recovery.stable(clock.now).level == 2
        assert rt.eco_selection() is None
        if stored == 3:
            sample = rt.bde_display.fan_readback(ECO, clock.now)
            assert sample["level"] == 3 and sample["age_seconds"] < 30
        with pytest.raises(HomeAssistantError) as error:
            await session.reconcile_eco(operation, 2)
        assert error.value.translation_key == "bde_control_mismatch"
        assert session.blocked and session.journal.record == previous
        assert issue() is not None

        # A matching reply is not itself a repair or a substitute for fresh
        # matching cycles and the operator's explicit comparison.
        receive(reply(0x196, 2))
        with pytest.raises(HomeAssistantError):
            await session.reconcile_eco(operation, 2)
        for raw in regular * 3 + [TRIGGER]:
            receive(raw)
        assert session.blocked and session.journal.record == previous
        await session.reconcile_eco(operation, 2)
        assert not session.blocked and issue() is None
        assert session.journal.record.resolution == "manual"
        assert session.journal.record.status == "unconfirmed"
        assert session.attempted == session.confirmed == 0


@pytest.mark.parametrize("end", ("expiry", "mode", "mode-reply", "reset", "reply"))
def test_hidden_eco_veto_has_its_own_lifetime(end):
    fan = FanObservation()

    def observe(source, value, now):
        fan.observe(source, [Reading(source, value)], now)

    observe("operating_mode", "eco_winter", 100)
    observe(ECO, 3, 101)
    observe("fan_level", 2, 102)
    assert fan.selection(102) is None
    assert fan.conflicts(2, 102)
    if end == "expiry":
        for at in range(105, 131, 5):
            observe("operating_mode", "eco_winter", at)
            observe("fan_level", 2, at)
        assert fan.conflicts(2, 130.999)
        assert not fan.conflicts(2, 131)
        return
    if end == "reset":
        fan.reset()
    elif end == "reply":
        observe(ECO, 2, 103)
        assert fan.selection(103) == 2
    else:
        key = BDE_MODE_KEY if end == "mode-reply" else "operating_mode"
        observe(key, "comfort", 103)
        observe("operating_mode", "eco_winter", 104)
        assert fan.selection(104) is None
    assert not fan.conflicts(2, 104)
