"""HA admin timing snapshots use receiver counters only, even during capture."""

import asyncio
import json
from pathlib import Path

import pytest
import voluptuous as vol
import yaml
from homeassistant.core import Context, SupportsResponse
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import bde_session
from custom_components.proxon_hesp.const import DOMAIN, PROFILE_T300
from custom_components.proxon_hesp.services import async_register_services
from tests import test_bde_ha_replay
from tests.test_bde_control_entities import GRANTS, REF, edit
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_temperature_ha import _cycle as temperature_cycle
from tests.test_bde_transaction import BOOST, COMFORT, COOLER, ECO2, ECO3
from tests.test_bde_window import _time

SERVICE = "get_p2_receive_timing"


@pytest.fixture
def timing(hass, hass_admin_user):
    async def read(entry, *, user=hass_admin_user, response=True):
        return await hass.services.async_call(
            DOMAIN,
            SERVICE,
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=response,
            context=Context(user_id=user.id if user else None),
        )

    return read


@pytest.mark.parametrize(
    ("comparison", "state", "direction"),
    [
        ("boost", COMFORT, "turn_on"),
        ("boost", BOOST, "turn_off"),
        ("target", COMFORT, "decrease"),
        ("target", COOLER, "increase"),
        ("eco_level", ECO2, "from_request_2"),
        ("eco_level", ECO3, "from_request_3"),
    ],
)
async def test_comparison_is_passive_and_never_uses_a_later_connection(
    hass, timing, tmp_path, monkeypatch, comparison, state, direction
):
    hass.config.config_dir = str(tmp_path)
    if comparison == "target":
        monkeypatch.setattr(test_bde_ha_replay, "cycle", temperature_cycle)
    async with replay(hass, monkeypatch, state) as (session, writer, feed):
        entry = session.entry
        runtime = session.runtime
        await edit(hass, entry, {GRANTS["boost"]: False})
        assert not runtime.bde_permissions
        runtime.capture.start()
        frames = test_bde_ha_replay.cycle(state)
        # The receiver has already seen a bundled rotation at 100 s.
        for i in range(7 * 98 + 2):
            await feed(_time(i) + 0.1, frames[i % 98])
        before = runtime.capture.size
        report = await timing(entry)
        assert report["recent"][comparison] == {
            "status": "matched",
            "action": direction,
            "mismatch_field": None,
            "consecutive_closed_slots": 4,
        }
        assert report["recent"]["peak_closed_slots"][comparison][direction] == 4
        if comparison == "eco_level":
            # No direct BDE reply was recorded in this stream.
            assert runtime.fan_observation.selection(_time(7 * 98 + 1) + 0.1) is None
            for other in ("boost", "target"):
                assert report["recent"][other]["action"] is None
        if comparison == "boost" and state == COMFORT:
            # A complete boost rotation without 0226 cannot establish a target.
            target = report["recent"]["target"]
            assert target["status"] == "incomplete"
            assert target["action"] is None and not target["consecutive_closed_slots"]
        assert runtime.capture.size == before > 0
        assert runtime.capture.reason == "recording"
        assert not runtime.bde_permissions and session.journal.record is None
        assert session.pending is None and session.attempted == 0
        assert runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        session.interrupt_timing()
        assert (await timing(entry))["recent"] is None
        await feed(_time(7 * 98 + 2) + 0.1, frames[2])
        assert (await timing(entry))["recent"][comparison]["action"] is None
        assert runtime.capture.size > before and runtime.capture.reason == "recording"
        await feed(140, None)
        assert (await timing(entry))["recent"] is None
        writer.write.assert_not_called()


async def test_peak_is_passive_and_belongs_to_the_current_series(
    hass, timing, tmp_path, monkeypatch
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        entry = session.entry
        await edit(hass, entry, {GRANTS["boost"]: False})
        monkeypatch.setattr(bde_session, "wall_time", bde_session.time.monotonic)
        frames = cycle(COMFORT)
        stop = 7 * 98 + 2
        for i in range(stop):
            await feed(_time(i) + 0.1, frames[i % 98])
        # Bundling breaks the current observation, preserving the earlier peak.
        await feed(_time(stop) + 0.1, frames[2] + frames[3])
        recent = (await timing(entry))["recent"]
        assert recent["boost"]["consecutive_closed_slots"] == 0
        assert recent["peak_closed_slots"]["boost"] == {"turn_on": 4, "turn_off": 0}
        session.interrupt_timing()
        await feed(_time(stop + 2) + 0.1, frames[4])
        new = (await timing(entry))["recent"]
        assert new["series"] != recent["series"]
        assert new["peak_closed_slots"]["boost"] == {"turn_on": 0, "turn_off": 0}
        writer.write.assert_not_called()


async def test_timing_only_reports_aggregates_without_commands_or_exports(
    hass, timing, tmp_path, monkeypatch
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        rt = session.runtime
        entry = session.entry
        await edit(hass, entry, {GRANTS["boost"]: False})
        assert not rt.bde_permissions
        rt.capture.start()
        await feed(104.9, b"".join(cycle(COMFORT)))
        size = rt.capture.size
        expected = session.receive_timing()
        assert size > 0 and expected["receives"] == 2

        def forbid_export():
            pytest.fail("The timing action must not build a diagnostic export")

        with monkeypatch.context() as guard:
            guard.setattr(rt, "diagnostics", forbid_export)
            guard.setattr(session, "diagnostics", forbid_export)
            guard.setattr(rt.capture, "export", forbid_export)
            guard.setattr(rt.event_capture, "export", forbid_export)
            for reason in ("idle", "clock", "control"):
                with monkeypatch.context() as busy:
                    if reason == "control":
                        busy.setattr(session, "pending", asyncio.Future())
                    if reason == "clock":
                        busy.setattr(rt, "_clock_pending", asyncio.Future())
                    report = await timing(entry)
                    recent = report.pop("recent")
                    if reason == "idle":
                        assert recent["complete_minutes"] == 0
                        assert len(recent["series"]) == 32
                        assert (
                            recent["series"]
                            == (await timing(entry))["recent"]["series"]
                        )
                        assert entry.entry_id not in json.dumps(recent)
                    else:
                        assert recent is None
                    assert report == {
                        "connected": True,
                        "interrupted_by_control": reason == "control",
                        "interrupted_by_clock": reason == "clock",
                        "timing": expected,
                    }
                    assert all(
                        type(value) in (int, float, type(None))
                        for value in report["timing"].values()
                    )
        assert rt.capture.size == size and rt.capture.reason == "recording"
        assert not rt.bde_permissions and session.journal.record is None
        await feed(105, None)
        disconnected = await timing(entry)
        assert not disconnected["connected"]
        assert disconnected["recent"] is None
        assert disconnected["timing"]["receives"] == 0
        assert rt.application_bytes_sent == 0
        writer.write.assert_not_called()


async def test_report_is_replaced_after_an_interruption_without_resetting_counters(
    hass, timing, tmp_path, monkeypatch
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        entry = session.entry
        original = await timing(entry)
        assert original["recent"] is not None
        session.interrupt_timing()
        assert (await timing(entry))["recent"] is None
        await feed(105, b"".join(cycle(COMFORT)))
        second = await timing(entry)
        assert second["recent"]["series"] != original["recent"]["series"]
        assert second["timing"]["receives"] == original["timing"]["receives"] + 1
        writer.write.assert_not_called()


async def test_only_admin_with_response_and_selected_reference(
    hass, timing, hass_read_only_user, tmp_path, monkeypatch
):
    hass.config.config_dir = str(tmp_path)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, _):
        entry = session.entry
        assert hass.services.supports_response(DOMAIN, SERVICE) is SupportsResponse.ONLY
        for user in (None, hass_read_only_user):
            with pytest.raises(Unauthorized):
                await timing(entry, user=user)
        with pytest.raises(ServiceValidationError) as err:
            await timing(entry, response=False)
        assert err.value.translation_key == "service_lacks_response_request"
        for data in ({}, {"config_entry_id": entry.entry_id, "capture": True}):
            with pytest.raises(vol.Invalid):
                await hass.services.async_call(
                    DOMAIN, SERVICE, data, blocking=True, return_response=True
                )
        with monkeypatch.context() as stale:
            stale.setattr(session, "reference", False)
            with pytest.raises(ServiceValidationError) as err:
                await timing(entry)
            assert err.value.translation_key == "p2_timing_unavailable"
        hass.config_entries.async_update_entry(entry, options={REF: False})
        await hass.async_block_till_done()
        with pytest.raises(ServiceValidationError) as err:
            await timing(entry)
        assert err.value.translation_key == "p2_timing_unavailable"
        writer.write.assert_not_called()
    with pytest.raises(ServiceValidationError) as err:
        await timing(entry)
    assert err.value.translation_key == "entry_not_loaded"


async def test_timing_rejects_missing_foreign_or_t300_entries(hass, timing):
    async_register_services(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={"profile": PROFILE_T300})
    with pytest.raises(ServiceValidationError) as err:
        await timing(entry)
    assert err.value.translation_key == "entry_not_found"
    entry.add_to_hass(hass)
    with pytest.raises(ServiceValidationError) as err:
        await timing(entry)
    assert err.value.translation_key == "hesp_entry_required"
    foreign = MockConfigEntry(domain="other")
    foreign.add_to_hass(hass)
    with pytest.raises(ServiceValidationError) as err:
        await timing(foreign)
    assert err.value.translation_key == "entry_not_found"


def test_action_has_one_entry_selector_and_opt_in_local_observation():
    base = Path("custom_components/proxon_hesp")
    description = yaml.safe_load((base / "services.yaml").read_text())
    assert description[SERVICE]["fields"] == {
        "config_entry_id": {
            "required": True,
            "selector": {"config_entry": {"integration": DOMAIN}},
        },
        "observe_readiness": {"default": False, "selector": {"boolean": None}},
        "observe_boost_sequence": {"default": False, "selector": {"boolean": None}},
    }
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        language = json.loads((base / name).read_text())
        assert set(language["services"][SERVICE]["fields"]) == set(
            description[SERVICE]["fields"]
        )
        assert language["exceptions"]["p2_observation_failed"]["message"]
        assert language["exceptions"]["p2_timing_unavailable"]["message"]
