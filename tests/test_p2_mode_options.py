"""Reference BDE menu choices are independent of stored values and HA grants."""

from dataclasses import replace
from itertools import product

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import const
from custom_components.proxon_hesp.hesp.bde_mode import (
    ModeCase,
    ModeRejected,
    PanelSettings,
    plan_change,
)
from tests import test_bde_ha_replay as panel
from tests import test_bde_led_observed_gaps as frames
from tests.test_bde_control_entities import REF, create_entry
from tests.test_bde_ha_replay import replay
from tests.test_bde_mode_change import ALL, attempt, confirm
from tests.test_bde_transaction import COMFORT, frame, reply

OPTIONS = {
    "off": (),
    "eco_summer": ("cooling",),
    "eco_winter": ("ptc",),
    "comfort": ("ptc", "cooling"),
    "stove": ("ptc",),
}


@pytest.mark.parametrize("target", OPTIONS)
@pytest.mark.parametrize("field", ["ptc", "cooling"])
@pytest.mark.parametrize("value", [False, True])
def test_unavailable_fields_rejected_even_with_proof_and_unchanged_value(
    target, field, value
):
    for source, previous in product(OPTIONS, (value, not value)):
        start = replace(PanelSettings(source, True, True), **{field: previous})
        data = {"mode": target, field: value}
        if source == target:
            del data["mode"]
        end = replace(start, **data)
        order = tuple(k for k in data if getattr(start, k) != getattr(end, k))
        proof = {ModeCase(start, end, frozenset(data)): order}
        if field not in OPTIONS[target]:
            with pytest.raises(ModeRejected) as err:
                plan_change(start, data, ALL, verified=proof)
            assert err.value.reason == "not_applicable"
            assert err.value.fields == (field,)
            continue
        change = plan_change(start, data, ALL, verified=proof)
        state = start
        for key in order:
            step = attempt(change, state, ALL)
            assert step.field == key
            state = replace(state, **{key: data[key]})
            confirm(change, step, state)
        assert change.complete and change.observed == end


@pytest.mark.parametrize("source", ["off", "stove", "eco_winter", "eco_summer"])
def test_permission_cannot_be_sent_before_reaching_an_applicable_mode(source):
    start = PanelSettings(source, False, False)
    for field in {"ptc", "cooling"} - set(OPTIONS[source]):
        data = {"mode": "comfort", field: True}
        end = replace(start, **data)
        proof = {ModeCase(start, end, frozenset(data)): (field, "mode")}
        with pytest.raises(ModeRejected, match="invalid_order"):
            plan_change(start, data, ALL, verified=proof)


@pytest.mark.parametrize("mode", OPTIONS)
def test_hidden_setting_preserved_but_never_presented_as_off(mode):
    for ptc, cooling in product((False, True, None), repeat=2):
        state = PanelSettings(mode, ptc, cooling)
        assert state.menu_choices() == {k: getattr(state, k) for k in OPTIONS[mode]}
        assert (state.ptc, state.cooling) == (ptc, cooling)


async def test_live_menu_needs_a_current_consistent_reference_mode(
    hass, tmp_path, monkeypatch
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        rt = session.runtime

        def menu():
            return rt.diagnostics()["bde_controls"]["panel_options"]

        def code(value):
            return frame("118000", 0x020A, bytes([value, 0]))

        for i, mode in enumerate(OPTIONS):
            await feed(101 + i, code(i))
            assert menu() == {
                "mode": mode,
                "choices": dict.fromkeys(OPTIONS[mode]),
            }
        await feed(106, code(17))
        assert menu() is None
        await feed(107, code(3))
        assert menu()["mode"] == "comfort"
        await feed(108, frame("124000", 0x0191, bytes([2, 0])))
        assert menu() is None
        await feed(109, code(2))
        assert menu() == {"mode": "eco_winter", "choices": {"ptc": None}}
        rt.configure_p2_reference_display(False)
        assert menu() is None
        rt.configure_p2_reference_display(True)
        assert menu() is None
        await feed(110, code(1))
        assert menu()["mode"] == "eco_summer"
        await feed(141, frame("118000", 0x00E1, bytes([3, 0])))
        assert menu() is None
        await feed(142, code(3))
        assert menu()["mode"] == "comfort"
        await feed(143, None)
        assert menu() is None
        assert rt.application_bytes_sent == 0
        writer.write.assert_not_called()


async def test_menu_does_not_follow_the_previous_device_during_reconfiguration(
    hass, tmp_path, monkeypatch
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        entry = session.entry
        data = entry.data
        async with session.runtime.config_update_lock:
            await feed(101, frame("118000", 0x020A, bytes([3, 0])))
            assert session.diagnostics()["panel_options"]["mode"] == "comfort"
            assert hass.config_entries.async_update_entry(
                entry, data={**data, "host": "another.test"}
            )
            assert session.diagnostics()["panel_options"] is None
            assert hass.config_entries.async_update_entry(entry, data=data)
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("address", "bit"),
    [(0x0258, 0), (0x025B, 0), (0x025B, 1), (0x0261, 0), (0x0262, 0)],
    ids=["0258-idle", "025B-idle", "025B-running", "0261-idle", "0262-idle"],
)
async def test_identical_replies_after_yes_and_no_do_not_supply_a_stored_ptc_choice(
    hass, tmp_path, monkeypatch, address, bit
):
    # Each pair occurred after both Yes and No. Only 025B was also
    # compared with the compressor running. These are isolated samples.
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, const.BDE_CONTROL_OPTIONS["mode"]: True})
    monkeypatch.setattr(panel, "create_entry", lambda *_: entry)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        rt = session.runtime
        await feed(
            101,
            frames.COMFORT
            + (frames.RPM if bit else frames.STOPPED)
            + frame("118000", 0x022C, b"\x01\0")
            + frame("118007", 0x0191, bit.to_bytes(2, "little"))
            + frame("118000", 0x03B6, bit.to_bytes(4, "little")),
        )
        previous = rt.last_valid_received
        await feed(102, frame("124000", address, bit.to_bytes(4, "little")))
        assert rt.last_valid_received == previous
        assert rt.diagnostics()["bde_mode_readback"] is None
        assert rt.diagnostics()["bde_cooling"]["report"]["value"] == 1
        assert session.diagnostics()["panel_options"] == {
            "mode": "comfort",
            "choices": {"ptc": None, "cooling": None},
        }
        assert session.heat_readback() is None
        # These operational signals prove no stored choice and cannot override
        # a direct panel intervention, even with the compressor running.
        await feed(102.5, reply(0x19A, 1))
        with pytest.raises(HomeAssistantError) as error:
            await rt.async_bde_control("mode", "eco_winter")
        assert error.value.translation_key == "bde_control_panel_conflict"
        assert session.diagnostics()["panel_conflict"] == "intensive_ventilation"
        assert session.journal.record is None and not rt.application_bytes_sent
        writer.write.assert_not_called()


async def test_changing_operating_signals_cannot_change_a_panel_choice(
    hass, tmp_path, monkeypatch
):
    """Synthetic status changes under one unchanged Comfort selection.

    The separate 025B patterns are real, their sequence here is simulated.
    No heating sample is assumed for the other three addresses.
    """
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        rt = session.runtime
        await feed(101, frames.COMFORT)
        for at, bit, rpm in (
            (102, 0, frames.STOPPED),
            (104, 1, frames.RPM),
            (106, 0, frames.STOPPED),
        ):
            module = bit.to_bytes(2, "little")
            status = bit.to_bytes(4, "little")
            await feed(
                at,
                rpm
                + frame("118000", 0x022C, b"\x01\0")
                + frame("118007", 0x0191, module)
                + frame("118000", 0x03B6, status),
            )
            await feed(at + 1, frame("124000", 0x025B, status))
            assert rt.get("raw_118007_0191").value == module.hex()
            assert rt.get("raw_118000_03b6").value == status.hex()
            assert rt.diagnostics()["bde_mode_readback"] is None
            assert session.diagnostics()["panel_options"] == {
                "mode": "comfort",
                "choices": {"ptc": None, "cooling": None},
            }
        assert session.journal.record is None and not rt.application_bytes_sent
        writer.write.assert_not_called()
