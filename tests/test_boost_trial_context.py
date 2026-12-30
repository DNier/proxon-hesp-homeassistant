"""Verify the cyclic P2 context beyond the two short fan traces."""

import struct
from copy import deepcopy
from dataclasses import replace

import pytest

from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests import test_bde_ha_boost_transitions as transitions
from tests.test_bde_boost_response import receiver, rotation
from tests.test_bde_damaged_feedback import damaged
from tests.test_bde_operation_captures import capture_trial
from tests.test_bde_transaction import BOOST, COMFORT, frame
from tools import verify_bde_boost as audit

CONTEXT_CHANGES = [
    ("target_temperature", frame("118000", 0x0227, struct.pack("<f", 20.5)), 20.5),
    ("raw_006c", frame("224000", 0x006C, bytes.fromhex("a7000000")), "a7000000"),
    ("operating_mode", frame("118000", 0x020A, struct.pack("<H", 2)), "eco_winter"),
]
FAN_STOPS = [
    ("fan_supply_rpm", frame("224000", 0x00C9, struct.pack("<ff", 0, 1760)), 0),
    ("fan_extract_rpm", frame("224000", 0x00C9, struct.pack("<ff", 1740, 0)), 0),
]


@pytest.mark.parametrize(
    ("field", "report", "value"),
    CONTEXT_CHANGES + FAN_STOPS,
    ids=["target", "valves", "mode", "supply", "extract"],
)
async def test_later_cyclic_conflict_after_completed_boost_edges(
    hass, monkeypatch, tmp_path, field, report, value
):
    async def after_off(change):
        nonlocal changed
        # An extra complete round keeps this report outside both stored traces.
        await change.rotation(COMFORT)
        await change.receive(100 + change.turn * 4.9 - 0.01, report)
        assert change.session.runtime.control_input(field).value == value
        changed = await async_get_config_entry_diagnostics(hass, change.session.entry)
        await change.rotation(COMFORT)
        if field == "operating_mode":
            # Wait for a Comfort target before the trial's no-op service call.
            switch = hass.states.get(change.entity)
            assert switch.state == "off" and switch.attributes["write_blocked"]
            await change.rotation(COMFORT)

    changed = None
    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, after_off=after_off
    )
    audit._trial(before, on, off)
    assert changed["bde_boost_fan_response"] == off["bde_boost_fan_response"]
    assert changed["bde_boost_operations"] == off["bde_boost_operations"]
    assert field in changed["fresh_keys"]
    reason = (
        "^(trial_context|fresh_feedback)$"
        if field == "operating_mode"
        else "^trial_context$"
    )
    with pytest.raises(audit.Incomplete, match=reason):
        audit._trial(before, on, changed)


@pytest.mark.parametrize(
    ("field", "report", "value"),
    CONTEXT_CHANGES + FAN_STOPS,
    ids=["target", "valves", "mode", "supply", "extract"],
)
async def test_reverted_context_change_between_confirmed_boost_operations(
    hass, monkeypatch, tmp_path, field, report, value
):
    async def between(change):
        # Leave both four-row edge traces untouched, even for an extra 00C9.
        await change.rotation(BOOST)
        runtime = change.session.runtime
        previous = runtime.control_input(field).value
        await change.receive(100 + change.turn * 4.9 - 0.01, report)
        assert runtime.control_input(field).value == value != previous
        await change.rotation(BOOST)
        assert runtime.control_input(field).value == previous
        if field == "operating_mode":
            # This rotation's 0227 still preceded the return to Comfort.
            switch = hass.states.get(change.entity)
            assert switch.state == "on" and switch.attributes["write_blocked"]
            await change.rotation(BOOST)
            assert hass.states.is_state(change.entity, "on")
            assert "write_blocked" not in hass.states.get(change.entity).attributes

    trial = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, between=between
    )
    assert trial[-1]["bde_controls"]["panel_options"]["mode"] == "comfort"
    assert set(trial[-1]["bde_boost_operations"]) == {"on", "off"}
    with pytest.raises(audit.Incomplete, match="^trial_context$"):
        audit._trial(*trial)


FIELD = "bde_boost_trial_context"
PRESET = "bde_boost_preset_comparison"
VALVES = frame("224000", 0x006C, bytes.fromhex("25000000"))
ROUND = VALVES + rotation(COMFORT, 1740, 1760)


async def test_manual_boost_after_export_cannot_be_hidden_by_later_ha_edges(
    hass, monkeypatch, tmp_path
):
    trial = await capture_trial(
        hass,
        monkeypatch,
        tmp_path,
        interrupted=False,
        before_request=(BOOST,) * 3 + (COMFORT,) * 3,
    )
    # The extra ON and OFF left the same transport series, no extra HA
    # requests and no trace in the last pair of fan responses.
    assert len({data["bde_boost_series"] for data in trial}) == 1
    assert [data["bde_controls"]["bytes_sent"] for data in trial] == [0, 47, 94]
    with pytest.raises(audit.Incomplete, match="^flag_changes$"):
        audit._trial(*trial)
    assert [data[FIELD]["flag_changes"] for data in trial] == [0, 3, 4]


async def test_only_flag_changes_since_baseline_count_for_the_trial(
    hass, monkeypatch, tmp_path, subtests
):
    trial = await capture_trial(
        hass,
        monkeypatch,
        tmp_path,
        interrupted=False,
        before_export=(BOOST,) * 3 + (COMFORT,) * 3,
        before_request=(COMFORT,) * 6,
    )
    audit._trial(*trial)
    assert [data[FIELD]["flag_changes"] for data in trial] == [2, 3, 4]
    for i, data in enumerate(trial):
        state = data[FIELD]
        for value in (None, False, -1, 2.0 + i, 1 + i, 4 + i):
            with subtests.test(export=i, value=value), monkeypatch.context() as patch:
                patch.setitem(state, "flag_changes", value)
                with pytest.raises(audit.Incomplete, match="^flag_changes$"):
                    audit._trial(*trial)
        with monkeypatch.context() as patch:
            patch.delitem(state, "flag_changes")
            with pytest.raises(audit.Incomplete, match="^flag_changes$"):
                audit._trial(*trial)
    for data in trial:
        del data[FIELD]["flag_changes"]
    with pytest.raises(audit.Incomplete, match="^historical_evidence$"):
        audit._trial(*trial)


def test_flag_changes_restart_with_the_series_and_ignore_direct_replies():
    response, send = receiver()
    send(0, ROUND)
    first = response.series(0)
    send(5, rotation(BOOST, 2450, 2470))
    send(5.5, frame("124000", 0x019A, bytes([1])))
    assert response.trial_context(5.5)["flag_changes"] == 1
    send(12, ROUND)
    assert response.series(12) != first
    assert response.trial_context(12)["flag_changes"] == 0
    send(17, rotation(BOOST, 2450, 2470))
    assert response.trial_context(17)["flag_changes"] == 1
    response.reset()
    send(22, ROUND)
    assert response.trial_context(22)["flag_changes"] == 0


@pytest.mark.parametrize(
    ("index", "different"),
    [
        (66, frame("224000", 0x0208, bytes.fromhex("1a100080"))),
        (69, frame("118000", 0x00E1, struct.pack("<H", 3))),
        (76, frame("224000", 0x00D7, struct.pack("<ff", 5200, 10000))),
        (76, frame("224000", 0x00D7, struct.pack("<ff", 10000, 5200))),
    ],
    ids=["controller", "demand", "supply", "extract"],
)
async def test_single_dip_during_steady_boost_between_two_good_edges(
    hass, monkeypatch, tmp_path, index, different
):
    async def between(change):
        # A complete 98-frame rotation outside both four-sample edge traces.
        frames = transitions.cycle(BOOST)
        assert frames[index][:8] == different[:8] and frames[index] != different
        frames[index] = different
        with monkeypatch.context() as patch:
            patch.setattr(transitions, "cycle", lambda _: frames)
            await change.rotation(BOOST)
        await change.rotation(BOOST)

    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, between=between
    )
    assert off["bde_boost_fan_response"]["on"] == on["bde_boost_fan_response"]["on"]
    assert off["bde_boost_fan_response"]["off"][0]["controller"] == 4
    with pytest.raises(audit.Incomplete, match="^steady_boost$"):
        audit._trial(before, on, off)
    assert off[FIELD]["steady_boost"]["unverified"] == 1


def _level(point, level):
    return frame("124000", point, struct.pack("<H", level))


def test_controller_can_lag_only_while_cyclic_feedback_still_reports_three():
    response, send = receiver()
    send(0, ROUND)
    send(5, rotation(replace(BOOST, controller=3), 2450, 2470))
    send(7.5, _level(0x0192, 3))
    send(10, rotation(BOOST, 2450, 2470))
    send(12.5, _level(0x0192, 3))
    send(15, rotation(BOOST, 2450, 2470))
    trace = response.snapshot(15)["on"]
    assert trace[1]["conflicting_inputs"] == []
    assert trace[2]["conflicting_inputs"] == ["bde_controller_fan_level_readback"]


@pytest.mark.parametrize("at", [5, 10, 15])
def test_additional_reports_after_the_start_samples_stay_in_the_trace(at):
    response, send = receiver()
    send(0, ROUND)
    for when in (5, 10, 15, 20):
        send(when, rotation(BOOST, 2450, 2470))
        if when == at:
            send(when + 2.5, _level(0x019D, 2) + _level(0x019D, 4))
    sample = response.snapshot(20)["on"][at // 5]
    assert sample["requested"] == 4
    assert sample["conflicting_inputs"] == ["bde_requested_fan_level_readback"]
    assert response.trial_context(20)["steady_boost"] == {"rounds": 0, "unverified": 0}


@pytest.mark.parametrize("last_on", [15, 20])
def test_new_demand_just_before_off_is_not_a_dip_between_on_reports(last_on):
    response, send = receiver()
    send(0, ROUND)
    for when in range(5, last_on + 1, 5):
        send(when, rotation(BOOST, 2450, 2470))
    send(last_on + 2.5, _level(0x019D, 3) + transitions.cycle(COMFORT)[69])
    send(last_on + 5, ROUND)
    assert response.snapshot(last_on + 5)["off"][0]["conflicting_inputs"] == []
    assert response.trial_context(last_on + 5)["steady_boost"]["unverified"] == 0


@pytest.mark.parametrize(
    "extra",
    [
        frame("118000", 0x00E1, struct.pack("<H", 2)),
        frame("224000", 0x00D7, struct.pack("<ff", 5200, 10000)),
        frame("224000", 0x00D7, struct.pack("<ff", 10000, 5200)),
        frame("224000", 0x00D7, struct.pack("<ff", 10000, float("nan"))),
        _level(0x0192, 2) + _level(0x0192, 4),
        _level(0x019D, 3),
        _level(0x019D, 0xFFFF),
    ],
    ids=["demand", "supply", "extract", "invalid", "corrected", "direct", "unmapped"],
)
async def test_intermediate_dip_is_not_hidden_by_later_matching_reports(
    hass, monkeypatch, tmp_path, extra
):
    async def between(change):
        await change.rotation(BOOST)
        # Extra input 2.52 s after 01F8, outside both association windows.
        frames = transitions.cycle(BOOST)
        frames[20] += extra
        with monkeypatch.context() as patch:
            patch.setattr(transitions, "cycle", lambda _: frames)
            await change.rotation(BOOST)
        # Let even a direct response expire, with no change to the fan traces.
        for _ in range(7):
            await change.rotation(BOOST)

    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, between=between
    )
    assert off["bde_boost_fan_response"]["on"] == on["bde_boost_fan_response"]["on"]
    assert off["bde_controller_fan_level_readback"] is None
    assert off["bde_requested_fan_level_readback"] is None
    with pytest.raises(audit.Incomplete, match="^steady_boost$"):
        audit._trial(before, on, off)
    assert off[FIELD]["steady_boost"]["unverified"] == 1


@pytest.mark.parametrize("index", [66, 69, 76])
def test_extra_matching_reports_cannot_fill_missing_cyclic_feedback(index):
    response, send = receiver()
    send(0, ROUND)
    frames = transitions.cycle(BOOST)
    regular = b"".join(frames)
    for at in (5, 10, 15, 20):
        send(at, regular)
    extra = _level(0x0192, 4) + _level(0x019D, 4) + _level(0x0196, 2)
    send(22.5, extra + frames[69] + frames[76])
    send(25, b"".join(frames[:index] + frames[index + 1 :]))
    send(27.5, extra + frames[69] + frames[76])
    send(30, regular)
    assert response.trial_context(30)["steady_boost"] == {"rounds": 2, "unverified": 1}


@pytest.mark.parametrize("index", [66, 69, 76])
def test_missing_or_conflicting_feedback_counts_once_per_completed_round(index):
    response, send = receiver()
    send(0, ROUND)
    frames = transitions.cycle(BOOST)
    for when in (5, 10, 15):
        send(when, b"".join(frames))
    missing = frames.copy()
    missing.pop(index)
    send(20, b"".join(missing))
    assert response.trial_context(20)["steady_boost"] == {"rounds": 0, "unverified": 0}
    conflict = frames.copy()
    conflict[index] = transitions.cycle(COMFORT)[index] + frames[index]
    send(25, b"".join(conflict))
    send(30, b"".join(frames))
    send(35, ROUND)
    previous = response.trial_context(35)
    assert previous["steady_boost"] == {"rounds": 3, "unverified": 2}
    send(40, b"".join(frames))
    assert response.trial_context(40)["steady_boost"] == {"rounds": 0, "unverified": 0}
    assert previous["steady_boost"]["unverified"] == 2


async def test_steady_rounds_must_cover_the_active_run(
    hass, monkeypatch, tmp_path, subtests
):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    before, on, off = (data[FIELD]["steady_boost"] for data in trial)
    count = trial[-1]["bde_boost_last_run"]["on_reports"] - 3
    assert off == {"rounds": count, "unverified": 0}
    before.update(rounds=10, unverified=2)  # Previous run.
    audit._trial(*trial)
    for target, key, value in (
        (before, "unverified", -1),
        (on, "unverified", False),
        (on, "rounds", count),
        (off, "rounds", count - 1),
        (off, "rounds", count + 1),
        (off, "unverified", 1),
    ):
        with subtests.test(key=key, value=value), monkeypatch.context() as patch:
            patch.setitem(target, key, value)
            with pytest.raises(audit.Incomplete, match="^steady_boost$"):
                audit._trial(*trial)
    del trial[0][FIELD]["steady_boost"]
    with pytest.raises(audit.Incomplete, match="^steady_boost$"):
        audit._trial(*trial)
    for data in trial[1:]:
        del data[FIELD]["steady_boost"]
    with pytest.raises(audit.Incomplete, match="^historical_evidence$"):
        audit._trial(*trial)


async def test_context_must_be_present_and_unbroken_in_all_three_exports(
    hass, monkeypatch, tmp_path, subtests
):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    for data in trial:
        state = data[FIELD]
        assert state["unconfirmed"] == []
        assert state["interruptions"] == dict.fromkeys(
            (row[0] for row in CONTEXT_CHANGES + FAN_STOPS), 0
        )
        # An interruption before the start is not part of this test.
        state["interruptions"]["operating_mode"] = 2
    audit._trial(*trial)
    for i, data in enumerate(trial):
        state = data[FIELD]
        for value in (None, {}, {"unconfirmed": []}, {**state, "unconfirmed": ["x"]}):
            with subtests.test(export=i, value=value), monkeypatch.context() as patch:
                patch.setitem(data, FIELD, value)
                with pytest.raises(audit.Incomplete, match="^trial_context$"):
                    audit._trial(*trial)
        for bad in (None, 1, -1, 2.0, True):
            with subtests.test(export=i, count=bad), monkeypatch.context() as patch:
                patch.setitem(state["interruptions"], "operating_mode", bad)
                with pytest.raises(audit.Incomplete, match="^trial_context$"):
                    audit._trial(*trial)
    older = deepcopy(trial)
    for data in older:
        del data[FIELD]
    with pytest.raises(audit.Incomplete, match="^historical_evidence$"):
        audit._trial(*older)

    last = trial[-1]
    assert last[PRESET] == dict.fromkeys(("before", "last_during"), "observed_30")
    for field in ("before", "last_during"):
        for code in ("unconfirmed_120", "missing", "ambiguous", 30):
            with subtests.test(field=field, code=code), monkeypatch.context() as patch:
                patch.setitem(last[PRESET], field, code)
                with pytest.raises(audit.Incomplete, match="^preset_comparison$"):
                    audit._trial(*trial)
    del last[PRESET]
    with pytest.raises(audit.Incomplete, match="^preset_comparison$"):
        audit._trial(*trial)


def test_missing_rotation_cannot_be_filled_from_a_direct_reply():
    response, send = receiver()
    send(0, ROUND)
    initial = response.trial_context(0)
    send(5, rotation(COMFORT, 1740, 1760))
    assert initial["steady_off"]["rounds"] == 0
    assert response.trial_context(6.5) == {
        **initial,
        "steady_off": {**initial["steady_off"], "rounds": 1},
    }
    assert response.trial_context(6.501)["unconfirmed"] == ["raw_006c"]
    send(10, ROUND)
    restored = response.trial_context(10)
    assert restored["unconfirmed"] == []
    assert restored["interruptions"]["raw_006c"] == 1
    assert initial["interruptions"]["raw_006c"] == 0
    send(
        15,
        frame("124000", 0x0194, struct.pack("<f", 21))
        + ROUND.replace(frame("118000", 0x0227, struct.pack("<f", 21)), b""),
    )
    assert response.trial_context(17)["unconfirmed"] == ["target_temperature"]
    send(20, ROUND)
    assert response.trial_context(20)["interruptions"]["target_temperature"] == 1
    assert response.trial_context(27) is None


@pytest.mark.parametrize(
    ("field", "report"),
    [
        ("target_temperature", frame("124000", 0x0194, struct.pack("<f", 20.5))),
        ("operating_mode", frame("124000", 0x0191, struct.pack("<H", 2))),
        *((key, raw) for key, raw, _ in CONTEXT_CHANGES + FAN_STOPS),
    ],
)
def test_a_matching_value_in_the_same_delivery_does_not_hide_a_change(field, report):
    response, send = receiver()
    send(0, ROUND)
    send(5, report + ROUND)
    state = response.trial_context(5)
    assert state["unconfirmed"] == []
    assert state["interruptions"][field] == 1


async def test_bad_valve_checksum_followed_by_recovery_does_not_clear_the_break(
    hass, monkeypatch, tmp_path
):
    async def between(change):
        await change.receive(100 + change.turn * 4.9 - 0.01, damaged(VALVES) + VALVES)
        await change.rotation(BOOST)

    trial = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, between=between
    )
    assert trial[-1][FIELD]["interruptions"]["raw_006c"] == 1
    with pytest.raises(audit.Incomplete, match="^trial_context$"):
        audit._trial(*trial)


@pytest.mark.parametrize(
    ("supply", "extract", "invalid"),
    [
        (float("nan"), 2460, {"fan_supply_rpm"}),
        (2440, 10001, {"fan_extract_rpm"}),
        (-1, float("inf"), {"fan_supply_rpm", "fan_extract_rpm"}),
    ],
)
async def test_invalid_fan_channel_between_exports_cannot_be_erased(
    hass, monkeypatch, tmp_path, supply, extract, invalid
):
    async def between(change):
        await change.rotation(BOOST)
        # A later valid speed in the same receive repairs current telemetry,
        # but cannot vouch for the intervening measurement.
        bad = frame("224000", 0xC9, struct.pack("<ff", supply, extract))
        good = frame("224000", 0xC9, struct.pack("<ff", 2450, 2470))
        await change.receive(100 + change.turn * 4.9 - 0.01, bad + good)
        await change.rotation(BOOST)

    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, between=between
    )
    assert off[FIELD]["unconfirmed"] == []
    with pytest.raises(audit.Incomplete, match="^trial_context$"):
        audit._trial(before, on, off)
    counters = off[FIELD]["interruptions"]
    assert counters == {key: int(key in invalid) for key in counters}
