"""Audit both quiet periods around a supervised HA boost trial."""

import struct
from dataclasses import replace

import pytest

from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests.test_bde_boost_response import receiver, rotation
from tests.test_bde_operation_captures import capture_trial
from tests.test_bde_transaction import BOOST, COMFORT, frame
from tools import verify_bde_boost as audit

FIELD = "bde_boost_trial_context"
OFF = rotation(COMFORT, 1710, 1740)
ON = rotation(BOOST, 2450, 2460)


@pytest.mark.parametrize(
    "stage", [replace(COMFORT, level=2), replace(COMFORT, controller=2)]
)
async def test_off_dip_before_ha_start_is_not_erased_by_later_matching_cycles(
    hass, monkeypatch, tmp_path, stage
):
    trial = await capture_trial(
        hass,
        monkeypatch,
        tmp_path,
        interrupted=False,
        before_request=(stage, COMFORT, COMFORT),
    )
    assert [data["bde_controls"]["settings_confirmed"] for data in trial] == [0, 1, 2]
    with pytest.raises(audit.Incomplete, match="^steady_off$"):
        audit._trial(*trial)
    assert [data[FIELD]["steady_off"]["unverified"] for data in trial] == [0, 1, 1]


async def test_first_export_is_the_baseline_and_later_return_to_three_is_not_a_repair(
    hass, monkeypatch, tmp_path
):
    async def later(change):
        nonlocal recovered
        await change.rotation(replace(COMFORT, controller=2))
        await change.rotation(COMFORT)
        recovered = await async_get_config_entry_diagnostics(hass, change.session.entry)

    recovered = None
    before, on, off = await capture_trial(
        hass,
        monkeypatch,
        tmp_path,
        interrupted=False,
        after_off=later,
        before_export=(replace(COMFORT, level=2), COMFORT, COMFORT),
    )
    audit._trial(before, on, off)
    assert recovered["bde_boost_fan_response"] == off["bde_boost_fan_response"]
    with pytest.raises(audit.Incomplete, match="^steady_off$"):
        audit._trial(before, on, recovered)
    assert [
        data[FIELD]["steady_off"]["unverified"] for data in (before, on, off, recovered)
    ] == [1, 1, 1, 2]


@pytest.mark.parametrize(
    "extra",
    [
        frame("118000", 0x00E1, b"\x02\x00"),
        frame("224000", 0x00D7, struct.pack("<ff", 5200, 10000)),
        frame("224000", 0x00D7, struct.pack("<ff", 10000, 5200)),
        frame("124000", 0x0192, b"\x02\x00") + frame("124000", 0x0192, b"\x03\x00"),
        frame("124000", 0x019D, b"\x04\x00"),
    ],
)
def test_additional_reports_cannot_be_hidden_by_the_next_off_flag(extra):
    response, send = receiver()
    send(0, OFF)
    send(2.5, extra)
    assert response.trial_context(2.5)["steady_off"]["open_conflict"] is True
    send(5, OFF)
    assert response.trial_context(5)["steady_off"] == {
        "rounds": 1,
        "unverified": 1,
        "open_conflict": False,
    }
    send(12, OFF)
    assert response.trial_context(12)["steady_off"]["unverified"] == 0


@pytest.mark.parametrize("next_level, errors", [(4, 0), (2, 1)])
def test_only_the_new_demand_may_precede_an_on_flag(next_level, errors):
    response, send = receiver()
    send(0, OFF)
    send(2.5, frame("124000", 0x019D, bytes([next_level, 0])))
    send(5, ON)
    assert response.trial_context(5)["steady_off"]["unverified"] == errors


def test_controller_may_lag_until_the_second_follow_up_but_must_stay_at_three():
    response, send = receiver()
    send(0, ON)
    for t in (5, 10):
        send(t, rotation(replace(COMFORT, controller=4), 1940, 1980))
        send(t + 1, frame("124000", 0x0192, b"\x04\x00"))
    send(15, OFF)
    send(20, rotation(replace(COMFORT, controller=4), 1940, 1980))
    assert response.trial_context(20)["steady_off"]["unverified"] == 0
    send(25, OFF)
    assert response.trial_context(25)["steady_off"]["unverified"] == 1


async def test_each_export_needs_consistent_off_counts(
    hass, monkeypatch, tmp_path, subtests
):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    audit._trial(*trial)
    for index, data in enumerate(trial):
        counts = data[FIELD]["steady_off"]
        for field, value in (
            ("rounds", False),
            ("rounds", counts["rounds"] + 1),
            ("unverified", 1),
            ("open_conflict", True),
            ("open_conflict", 0),
        ):
            with (
                subtests.test(index=index, field=field, value=value),
                monkeypatch.context() as patch,
            ):
                patch.setitem(counts, field, value)
                with pytest.raises(audit.Incomplete, match="^steady_off$"):
                    audit._trial(*trial)
        with monkeypatch.context() as patch:
            patch.delitem(data[FIELD], "steady_off")
            with pytest.raises(audit.Incomplete, match="^steady_off$"):
                audit._trial(*trial)
    for data in trial:
        del data[FIELD]["steady_off"]
    with pytest.raises(audit.Incomplete, match="^historical_evidence$"):
        audit._trial(*trial)


async def test_baseline_command_catches_missing_evidence_before_a_trial(
    hass, monkeypatch, tmp_path, capsys, subtests
):
    import json

    before, on, _ = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    path = tmp_path / "before.json"

    def run(data):
        content = json.dumps({"data": data}, default=str)
        path.write_text(content)
        result = audit.main(["--baseline", str(path)])
        assert path.read_text() == content
        return result

    assert await hass.async_add_executor_job(run, before) == 0
    assert (
        capsys.readouterr().out.strip()
        == "consistent_baseline reception_and_panel_separate"
    )
    assert await hass.async_add_executor_job(run, on) == 1
    capsys.readouterr()
    for part, key, value, reason in [
        (before, "connected", False, "receiver"),
        (before["bde_boost_compressor"], "latest_stopped", False, "compressor"),
        (before[FIELD], "unconfirmed", ["target_temperature"], "trial_context"),
        (before[FIELD]["steady_off"], "open_conflict", True, "steady_off"),
        (before["bde_boost_fan_state"], "controller", 2, "fresh_feedback"),
        (before, FIELD, None, "historical_evidence"),
        (before[FIELD], "steady_off", None, "historical_evidence"),
    ]:
        with subtests.test(key=key), monkeypatch.context() as patch:
            if value is None:
                patch.delitem(part, key)
            else:
                patch.setitem(part, key, value)
            assert await hass.async_add_executor_job(run, before) == 1
            assert capsys.readouterr().out.strip() == f"incomplete {reason}"
    with pytest.raises(SystemExit) as missing:
        audit.main([str(path)])
    assert missing.value.code == 2
