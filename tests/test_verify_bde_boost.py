"""Fail closed when an exported trial cannot be tied to the same observations."""

import struct
from copy import deepcopy
from dataclasses import replace

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests.test_bde_operation_captures import capture_trial
from tests.test_bde_transaction import COMFORT, frame, reply
from tools import verify_bde_boost as audit


async def test_extra_direct_reply_between_exports(hass, monkeypatch, tmp_path):
    async def redundant_on(session):
        # A second positive response leaves both the fan edges and the
        # latest 019A state consistent, but breaks the isolated exchange.
        assert session.runtime.decoder.feed(reply(0x19A, True)) == []

    trial = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, after_on=redundant_on
    )
    assert [d["statistics"]["bde_boost_replies"] for d in trial] == [0, 2, 5]
    with pytest.raises(audit.Incomplete, match="^reply_counts$"):
        audit._trial(*trial)


async def test_each_leg_requires_its_own_direct_replies(
    hass, monkeypatch, tmp_path, subtests
):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    for field, expected in (("bde_boost_replies", 2), ("bde_duration_replies", 1)):
        # These are receiver totals. Replies before the first export are OK.
        for i, data in enumerate(trial):
            assert data["statistics"][field] == i * expected
            data["statistics"][field] += 7
        audit._trial(*trial)
        for position in range(3):
            stats = trial[position]["statistics"]
            n = stats[field]
            for value in (n - 1, n + 1, float(n), True, -1):
                with subtests.test(position=position, field=field, value=value):
                    with monkeypatch.context() as patch:
                        patch.setitem(stats, field, value)
                        with pytest.raises(audit.Incomplete, match="^reply_counts$"):
                            audit._trial(*trial)
            with monkeypatch.context() as patch:
                patch.delitem(stats, field)
                with pytest.raises(audit.Incomplete, match="^reply_counts$"):
                    audit._trial(*trial)
    for data in trial:
        del data["statistics"]
    with pytest.raises(audit.Incomplete, match="^reply_counts$"):
        audit._trial(*trial)


async def test_aborted_reservation_between_exports(hass, monkeypatch, tmp_path):
    async def abort_during_save(session):
        reserve = session.journal.reserve
        with monkeypatch.context() as patch:

            async def reserve_while_receiving(*args):
                await reserve(*args)
                patch.setattr(type(session.runtime), "pending_input", True)

            patch.setattr(session.journal, "reserve", reserve_while_receiving)
            with pytest.raises(HomeAssistantError) as error:
                await session.runtime.async_bde_control("boost", False)
            assert error.value.translation_key == "bde_control_boost_stop_aborted"
            assert session.journal.record.status == "aborted"
            assert session.diagnostics()["handoff_rejections"] == {}

    trial = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, after_on=abort_during_save
    )
    with pytest.raises(audit.Incomplete, match="^reservations$"):
        audit._trial(*trial)
    assert [d["bde_controls"]["reservations_started"] for d in trial] == [0, 1, 3]
    # Removing the complete counter series must not hide this attempt.
    for data in trial:
        del data["bde_controls"]["reservations_started"]
    with pytest.raises(audit.Incomplete, match="^reservations$"):
        audit._trial(*trial)


async def test_reservations_must_cover_the_whole_trial(
    hass, monkeypatch, tmp_path, subtests
):
    original = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    assert [d["bde_controls"]["reservations_started"] for d in original] == [0, 1, 2]
    for mask in range(1, 8):
        with subtests.test(mask=mask):
            trial = deepcopy(original)
            for i, data in enumerate(trial):
                if mask & (1 << i):
                    del data["bde_controls"]["reservations_started"]
            with pytest.raises(audit.Incomplete, match="^reservations$"):
                audit._trial(*trial)
    for counts in (
        (None, None, None),
        (False, 1, 2),
        (0, True, 2),
        (0, 1, 2.0),
        (0, "1", 2),
        (-1, 0, 1),
        (0, 2, 3),
        (3, 3, 4),
        (3, 4, 3),
    ):
        with subtests.test(counts=counts):
            trial = deepcopy(original)
            for data, n in zip(trial, counts, strict=True):
                data["bde_controls"]["reservations_started"] = n
            with pytest.raises(audit.Incomplete, match="^reservations$"):
                audit._trial(*trial)
    for data in original:
        # Extra reservations before the baseline are harmless.
        data["bde_controls"]["reservations_started"] += 3
    audit._trial(*original)
    for data in original:
        data["bde_controls"]["settings_attempted"] += 4
    with pytest.raises(audit.Incomplete, match="^reservations$"):
        audit._trial(*original)


async def test_withheld_handoffs_cannot_hide_between_exports(
    hass, monkeypatch, tmp_path, subtests
):
    original = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    # Counts predating the trial are harmless. A change at any point, even
    # before the first byte was sent, makes this a different experiment.
    for data in original:
        assert data["bde_controls"]["handoff_rejections"] == {}
        data["bde_controls"]["handoff_rejections"] = {
            "prerequisite": {"time_budget": 1}
        }
    audit._trial(*original)
    for i, value in [
        (0, {}),
        (1, {"prerequisite": {"time_budget": 2}}),
        (2, {"prerequisite": {"time_budget": True}}),
        (2, {"prerequisite": {"time_budget": 1.0}}),
        (1, None),
    ]:
        with subtests.test(i=i, value=value):
            trial = deepcopy(original)
            trial[i]["bde_controls"]["handoff_rejections"] = value
            with pytest.raises(audit.Incomplete, match="^handoffs$"):
                audit._trial(*trial)
    for bad in [
        {"set": {}},
        {"set": {"other": 1}},
        {"unknown": {"time_budget": 1}},
        {"set": {"pending_input": 0}},
        [],
        None,
    ]:
        with subtests.test(bad=bad):
            trial = deepcopy(original)
            for data in trial:
                data["bde_controls"]["handoff_rejections"] = bad
            with pytest.raises(audit.Incomplete, match="^handoffs$"):
                audit._trial(*trial)
    for key in ("abort_step", "abort_reason"):
        trial = deepcopy(original)
        trial[1]["bde_controls"][key] = "set" if key == "abort_step" else "time_budget"
        with pytest.raises(audit.Incomplete, match="^operation$"):
            audit._trial(*trial)
    for data in original:
        del data["bde_controls"]["handoff_rejections"]
        with pytest.raises(audit.Incomplete, match="^handoffs$"):
            audit._trial(*original)


async def test_incomplete_trial(hass, monkeypatch, tmp_path, subtests):
    original = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    for path, replacement, reason in [
        ("0.bde_controls.status", "pending", "baseline"),
        ("0.bde_boost_timer.remaining_minutes", 1, "baseline"),
        ("0.bde_boost_timer.remaining_minutes", False, "baseline"),
        ("0.connected", False, "receiver"),
        ("0.bde_boost_series", "b" * 32, "series"),
        ("1.bde_boost_series", None, "series"),
        ("0.bde_controls.settings_attempted", False, "counter"),
        ("0.bde_controls.panel_options.mode", "eco_winter", "fresh_feedback"),
        ("1.bde_controls.panel_options", None, "fresh_feedback"),
        ("2.bde_controls.panel_options", {}, "fresh_feedback"),
        ("2.bde_controls.rejected_inputs", ["fan_level"], "fresh_feedback"),
        ("1.bde_controls.rejected_inputs", ["intensive_ventilation"], "fresh_feedback"),
        ("1.fan_control.supply.status", "control_not_fresh", "fresh_feedback"),
        ("0.fan_control.extract.raw_control", 10000, "fresh_feedback"),
        ("1.fan_control.supply.raw_control", 5200, "fresh_feedback"),
        ("2.fan_control.extract.raw_control", 10000, "fresh_feedback"),
        ("1.bde_boost_readback.active", False, "readback"),
        ("1.bde_boost_readback.active", 1, "readback"),
        ("2.bde_boost_readback.active", True, "readback"),
        ("1.bde_boost_readback.age_seconds", 30, "readback"),
        ("1.bde_boost_duration_readback.minutes", 60, "readback"),
        ("2.bde_boost_duration_readback.age_seconds", False, "readback"),
        ("1.bde_boost_timer.preset_readback_minutes", 60, "readback"),
        ("2.bde_controls.observed", True, "operation"),
        ("1.bde_mode_readback", {"mode": "eco_winter", "age_seconds": 2}, "readback"),
        (
            "2.bde_target_readback",
            {"temperature_c": 20.5, "age_seconds": 4},
            "readback",
        ),
        ("1.application_bytes_sent", 58, "counters"),
        ("1.bde_controls.settings_attempted", 2, "counters"),
        ("2.reconnects", 1, "counters"),
        ("1.clock_bytes_attempted", 1, "counters"),
        ("2.bde_controls.enabled", ["boost", "mode"], "configuration"),
        ("2.bde_controls.status", "unconfirmed", "operation"),
        ("1.bde_boost_operations.on.operation_id", "a" * 32, "operation"),
        ("1.bde_boost_operations.on.previous", None, "operation"),
        ("2.bde_boost_operations.off.readback", True, "operation"),
        ("2.bde_boost_operations.off.preset_minutes", 60, "operation"),
        ("2.bde_boost_operations.off.ms_from_set.acknowledgement", 60, "timing"),
        ("2.bde_boost_operations.off.ms_from_set.previous", -1, "timing"),
        ("2.bde_boost_operations.off.ms_from_set.preset", -4900, "timing"),
        ("2.bde_boost_operations.off.ms_from_set.readback", 4000, "timing"),
        ("1.bde_boost_operations.on.ms_from_set.readback", 20, "timing"),
        ("2.bde_boost_operations.off.ms_from_set.confirmed", 5000, "controller_time"),
        ("2.bde_boost_operations.off.ms_from_set.confirmed", 7500, "controller_time"),
        ("2.bde_boost_fan_response.on.0.supply_rpm", 1520, "pair"),
        ("1.bde_boost_fan_response.on.1.controller", 2, "feedback"),
        ("2.bde_boost_fan_response.off.2.requested", 4, "feedback"),
        ("2.bde_boost_fan_response.off.3.controller", 4, "feedback"),
        ("1.bde_boost_fan_response.on.1.extract_control_raw", 5200, "fans"),
        ("1.bde_boost_fan_response.on.2.extract_rpm", float("nan"), "measurement"),
        ("1.bde_boost_fan_response.on.2.supply_rpm", 0, "fans"),
        ("2.bde_boost_fan_response.off.0.compressor_rpm", 2050, "feedback"),
        (
            "2.bde_boost_fan_response.off.2.conflicting_inputs",
            ["fan_level"],
            "feedback",
        ),
        ("1.bde_boost_fan_response.on.3.offset_s", 11.6, "rounds"),
        ("2.bde_boost_last_run.first_on_to_first_off_s", 5, "duration"),
        ("2.bde_boost_last_run.on_reports", 3, "intervals"),
        ("2.bde_boost_last_run.on_reports", 12, "intervals"),
        ("2.bde_boost_last_run.longest_flag_interval_s", 4.8, "intervals"),
        ("2.bde_boost_last_run.confirmed_start_minutes", None, "run"),
        (
            "2.bde_boost_duration_comparison.basis",
            "observed_preset",
            "duration_comparison",
        ),
        ("2.bde_boost_duration_comparison.during", "uncertain", "duration_comparison"),
        ("2.bde_boost_duration_comparison.result", "compatible", "duration_comparison"),
        ("2.bde_boost_duration_comparison.minutes", 120, "duration_comparison"),
        ("1.bde_boost_duration_comparison", {}, "duration_comparison"),
        ("1.bde_boost_timer.remaining_minutes", 0, "run"),
        ("1.bde_boost_timer.remaining_minutes", 31, "run"),
        ("1.bde_boost_timer.remaining_minutes", 30.0, "run"),
        ("1.bde_boost_timer.remaining_minutes", True, "run"),
        ("1.bde_boost_timer.remaining_minutes", None, "run"),
        ("1.bde_boost_timer.remaining_minutes", 29, "run_time"),
        ("2.bde_boost_timer.remaining_minutes", 17, "run"),
        ("2.bde_boost_timer.remaining_minutes", False, "run"),
    ]:
        with subtests.test(field=path):
            reports = deepcopy(original)
            node = reports
            *keys, field = path.split(".")
            for key in keys:
                node = node[int(key) if isinstance(node, list) else key]
            node[field] = replacement
            with pytest.raises(audit.Incomplete, match=f"^{reason}$"):
                audit._trial(*reports)


@pytest.mark.parametrize("edge", ["on", "off"])
@pytest.mark.parametrize("rpm", ["supply_rpm", "extract_rpm"])
async def test_fan_response_requires_both_speeds_by_second_follow_up(
    hass, monkeypatch, tmp_path, subtests, edge, rpm
):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    direction = 1 if edge == "on" else -1
    first_export = 1 if edge == "on" else 2
    for delta in (0, -1, 1):
        with subtests.test(delta=delta):
            reports = deepcopy(trial)
            # Keep the ON trace identical across both exports.
            for report in reports[first_export:]:
                rows = report["bde_boost_fan_response"][edge]
                before = rows[0][rpm]
                # Either fan may still move the other way in both early rounds.
                rows[1][rpm] = before - direction * 10
                rows[2][rpm] = before - direction * 20
                rows[3][rpm] = before + direction * delta
            if delta > 0:
                audit._trial(*reports)
            else:
                with pytest.raises(audit.Incomplete, match="^fan_response$"):
                    audit._trial(*reports)


async def test_minimum_separation_in_exported_microseconds(hass, monkeypatch, tmp_path):
    reports = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    timing = reports[2]["bde_boost_operations"]["off"]["ms_from_set"]
    # 4750 ms between triggers, 4–60 ms for replies and 4–7.5 ms for SET.
    # Endpoints can round to the boundary in the microsecond-resolution export.
    for preset, previous, readback, field in (
        (-9573, -4879, 4921, "preset"),
        (-9779, -4694, 4921, "previous"),
        (-9779, -4879, 4746.5, "readback"),
        (-9444, -4740, 4921, "preset"),
        (-9779, -4697.5, 4746.5, "previous"),
        (-9447.5, -4700, 4746.5, "preset"),
    ):
        timing.update(preset=preset, previous=previous, readback=readback)
        audit._trial(*reports)
        timing[field] += -0.001 if field == "readback" else 0.001
        with pytest.raises(audit.Incomplete, match="^timing$"):
            audit._trial(*reports)


@pytest.mark.parametrize("direction", ["on", "off"])
async def test_deferred_baseline_needs_an_extra_rotation(
    hass, monkeypatch, tmp_path, direction
):
    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False
    )
    wait = {"before_delivery": 1438.042, "queue": 65.542}
    # A previous operation's delay has no bearing on the new trial.
    before["bde_controls"]["boost_baseline_wait_us"] = wait
    audit._trial(before, on, off)
    current = on if direction == "on" else off
    current["bde_controls"]["boost_baseline_wait_us"] = wait
    with pytest.raises(audit.Incomplete, match="^timing$"):
        audit._trial(before, on, off)

    # Include the ON receipt stored a second time in the OFF export.
    def update(**changes):
        for data in (on, off) if direction == "on" else (off,):
            data["bde_boost_operations"][direction]["ms_from_set"].update(changes)

    for preset, previous, readback, field in (
        (-14323, -4879, 4921, "preset"),
        (-14194, -4740, 4921, "preset"),
        (-14197.5, -4700, 4746.5, "preset"),
        (-14590, -4694, 4921, "previous"),
    ):
        timing = dict(preset=preset, previous=previous, readback=readback)
        update(**timing)
        audit._trial(before, on, off)
        update(**{field: timing[field] + 0.001})
        with pytest.raises(audit.Incomplete, match="^timing$"):
            audit._trial(before, on, off)


async def test_deferred_baseline_only_for_a_short_queue_overrun(
    hass, monkeypatch, tmp_path, subtests
):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    off = trial[2]
    off["bde_boost_operations"]["off"]["ms_from_set"]["preset"] -= 4900
    control = off["bde_controls"]
    field = "boost_baseline_wait_us"
    # Older exports need no marker. Durations are rounded separately to ns.
    audit._trial(*trial)
    for before, queue in ((1438.042, 65.542), (1499.999, 0), (0, 1500), (1500, 0)):
        control[field] = {"before_delivery": before, "queue": queue}
        audit._trial(*trial)
    for bad in (
        None,
        [],
        {"queue": 1000},
        {"before_delivery": 1400, "queue": 200, "other": 1},
        {"before_delivery": 1438.042, "queue": 61.956},
        {"before_delivery": 1500.001, "queue": 1},
        {"before_delivery": 1, "queue": 1500.001},
        {"before_delivery": 1500, "queue": -0.001},
        {"before_delivery": True, "queue": 1500},
        {"before_delivery": 1500, "queue": float("nan")},
    ):
        with subtests.test(value=bad):
            control[field] = bad
            with pytest.raises(audit.Incomplete, match="^baseline_wait$"):
                audit._trial(*trial)


async def test_start_confirmation_and_off_preparation_cannot_overlap(
    hass, monkeypatch, tmp_path
):
    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False
    )

    # The OFF preset arrives 30.941 s after the first ON flag, which is
    # 3375 ms after SET with the 5 ms turnaround.
    def update_start(**changes):
        for data in (on, off):
            data["bde_boost_operations"]["on"]["ms_from_set"].update(changes)

    update_start(confirmed=34316.002)
    audit._trial(before, on, off)
    update_start(confirmed=34316.003)
    with pytest.raises(audit.Incomplete, match="^run_time$"):
        audit._trial(before, on, off)
    # The preset cannot have been bound if SET preceded the last OFF flag.
    update_start(confirmed=9900, flag=4900.001)
    audit._trial(before, on, off)
    update_start(flag=4900.002)
    with pytest.raises(audit.Incomplete, match="^run_time$"):
        audit._trial(before, on, off)


@pytest.mark.parametrize("direction", ["on", "off"])
async def test_controller_confirmation_needs_its_own_following_flag(
    hass, monkeypatch, tmp_path, direction
):
    reports = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    # The first controller match is followed by 01F8 at 3375 + 4900 ms.
    # Separate timestamps are rounded to microseconds on export.
    for data in reports[1:] if direction == "on" else reports[2:]:
        data["bde_boost_operations"][direction]["ms_from_set"]["confirmed"] = 8274.998
    audit._trial(*reports)
    for data in reports[1:] if direction == "on" else reports[2:]:
        data["bde_boost_operations"][direction]["ms_from_set"]["confirmed"] = 8274.997
    with pytest.raises(audit.Incomplete, match="^controller_time$"):
        audit._trial(*reports)


async def test_remaining_minutes_require_a_long_enough_run(hass, monkeypatch, tmp_path):
    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False
    )
    run = off["bde_boost_last_run"]
    timer = on["bde_boost_timer"]
    # Extending the synthetic ON phase also adds one stopped 051C per round.
    compressor = off["bde_boost_compressor"]
    other_rounds = compressor["rounds"] - run["on_reports"]
    # One more interval can fit, but none could be as long as 6.5 seconds.
    run.update(on_reports=11, longest_flag_interval_s=6.5)
    with pytest.raises(audit.Incomplete, match="^intervals$"):
        audit._trial(before, on, off)
    # On a longer run the preset and direct answer can already have expired.
    del timer["preset_readback_minutes"]
    on["bde_boost_duration_readback"] = None
    on["bde_boost_readback"] = None
    for count, minutes in ((16, 29), (360, 1)):
        compressor["rounds"] = other_rounds + count
        off["bde_boost_trial_context"]["steady_boost"]["rounds"] = count - 3
        run.update(
            on_reports=count,
            longest_flag_interval_s=4.9,
            first_on_to_first_off_s=round(count * 4.9, 6),
            first_on_to_last_on_s=round((count - 1) * 4.9, 6),
            preceding_off_to_first_off_s=round((count + 1) * 4.9, 6),
        )
        timer["remaining_minutes"] = minutes
        audit._trial(before, on, off)


async def test_older_series_must_not_mix_duration_schemas(hass, monkeypatch, tmp_path):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    audit._trial(*trial)
    key = "bde_boost_duration_comparison"
    for data in trial[:2]:
        del data[key]
        with pytest.raises(audit.Incomplete, match="duration_comparison"):
            audit._trial(*trial)
    del trial[2][key]
    audit._trial(*trial)


async def test_order_and_identity(hass, monkeypatch, tmp_path):
    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False
    )
    with pytest.raises(audit.Incomplete, match="timestamp"):
        audit._trial(before, on, on)
    off["bde_controls"]["operation_id"] = off["bde_boost_operations"]["off"][
        "operation_id"
    ] = on["bde_controls"]["operation_id"]
    with pytest.raises(audit.Incomplete, match="operation_id"):
        audit._trial(before, on, off)


@pytest.mark.parametrize("raw", [b"{", b'{"data": {}, "data": {}}', b'{"private": 3}'])
def test_invalid_export_does_not_disclose_path_or_content(tmp_path, capsys, raw):
    path = tmp_path / "private.json"
    path.write_bytes(raw)
    assert audit.main([str(path)] * 3) == 2
    assert capsys.readouterr().out == "invalid_export\n"
    assert path.read_bytes() == raw


@pytest.mark.parametrize("requested", [False, True])
async def test_trial_after_passive_restart_recovery(
    hass, monkeypatch, tmp_path, requested, subtests
):
    exports = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, prior_boost=requested
    )
    before, on, off = exports
    prior = before["bde_controls"]
    assert prior["status"] == "unconfirmed"
    assert prior["resolution"] == "passive"
    assert prior["requested"] is requested
    assert prior["observed"] is False
    assert prior["settings_attempted"] == prior["settings_confirmed"] == 0
    assert prior["reservations_started"] == 0
    audit._trial(*exports)
    for field, value, reason in [
        ("blocked", True, "receiver"),
        ("operation_id", None, "baseline"),
        ("operation_id", "not-an-id", "baseline"),
        ("operation_id", on["bde_controls"]["operation_id"], "operation_id"),
        ("last_setting", "target", "baseline"),
        ("resolution", None, "baseline"),
        ("resolution", "manual", "baseline"),
        ("resolution", "panel", "baseline"),
        ("observed", True, "baseline"),
        ("observed", 0, "baseline"),
        ("previous", requested, "baseline"),
        ("requested", int(requested), "baseline"),
        ("missing_confirmation", None, "baseline"),
        ("panel_conflict", "controller_fan_level", "baseline"),
        ("rejected_inputs", ["intensive_ventilation"], "baseline"),
    ]:
        with subtests.test(field=field, value=value):
            changed = {**before, "bde_controls": {**prior, field: value}}
            with pytest.raises(audit.Incomplete, match=f"^{reason}$"):
                audit._trial(changed, on, off)
    stale = [k for k in before["fresh_keys"] if k != "intensive_ventilation"]
    for field, value, reason in [
        ("fresh_keys", stale, "baseline"),
        ("bde_boost_timer", {"status": "off", "remaining_minutes": 5}, "baseline"),
        ("bde_boost_series", None, "series"),
    ]:
        with subtests.test(field=field):
            with pytest.raises(audit.Incomplete, match=f"^{reason}$"):
                audit._trial({**before, field: value}, on, off)


async def test_trial_needs_fresh_context_at_each_export(hass, monkeypatch, tmp_path):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    for data in trial:
        for name in (
            "compressor_rpm",
            "fan_supply_rpm",
            "fan_extract_control",
            "controller_fan_level",
            "operating_mode",
            "intensive_ventilation",
        ):
            others = [key for key in data["fresh_keys"] if key != name]
            assert others != data["fresh_keys"]
            with monkeypatch.context() as patch:
                patch.setitem(data, "fresh_keys", others)
                with pytest.raises(audit.Incomplete, match="^fresh_feedback$"):
                    audit._trial(*trial)
    # The room thermometer and the independent Eco choice are unrelated.
    for data in trial:
        data["bde_controls"]["rejected_inputs"] = ["room_temperature"]
        data["bde_eco_fan_level_readback"] = {"level": 2, "age_seconds": 4}
    audit._trial(*trial)
    for data in trial:
        del data["bde_controls"]["panel_options"]
        with pytest.raises(audit.Incomplete, match="^fresh_feedback$"):
            audit._trial(*trial)


async def test_each_export_needs_current_cyclic_fan_levels(hass, monkeypatch, tmp_path):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    key = "bde_boost_fan_state"
    for data, expected in zip(trial, (3, 4, 3), strict=True):
        state = data[key]
        assert state == {
            "requested": expected,
            "controller": expected,
            "controller_basis": "reported_status_word",
        }
        for field in state:
            alternatives = (
                ("derived_status_word", "inferred_continuity")
                if field == "controller_basis"
                else (7 - expected, float(expected))
            )
            for value in (None, *alternatives):
                with monkeypatch.context() as patch:
                    patch.setitem(state, field, value)
                    with pytest.raises(audit.Incomplete, match="^fresh_feedback$"):
                        audit._trial(*trial)
        with monkeypatch.context() as patch:
            patch.delitem(data, key)
            with pytest.raises(audit.Incomplete, match="^fresh_feedback$"):
                audit._trial(*trial)
    audit._trial(*trial)
    for data in trial:
        del data[key]
    with pytest.raises(audit.Incomplete, match="^historical_evidence$"):
        audit._trial(*trial)
    # A legacy trio can predate the other diagnostics as well.
    for data in trial:
        del data["bde_boost_compressor"]
        for field in ("panel_options", "reservations_started", "handoff_rejections"):
            del data["bde_controls"][field]
    with pytest.raises(audit.Incomplete, match="^historical_evidence$"):
        audit._trial(*trial)


async def test_later_reports_cannot_borrow_the_confirmed_off_level(
    hass, monkeypatch, tmp_path
):
    exports = {}

    async def observe(change):
        async def sample(key):
            exports[key] = await async_get_config_entry_diagnostics(
                hass, change.session.entry
            )

        # Both confirmed operations and all stored fan rows remain intact.
        await change.rotation(replace(COMFORT, controller=4))
        await sample("different")
        # An unknown 0208 in the same delivery supersedes a matching 3.
        at = 100 + change.turn * 4.9
        await change.receive(
            at - 0.01,
            frame("224000", 0x0208, bytes.fromhex("1a100080"))
            + frame("224000", 0x0208, bytes.fromhex("ffffffff")),
        )
        await sample("unknown")
        for _ in range(6):
            await change.rotation(COMFORT)
        await sample("expired")
        at = 100 + change.turn * 4.9
        await change.receive(at - 0.015, frame("124000", 0x0192, b"\x04\x00"))
        await sample("direct")
        await change.receive(at - 0.005, frame("124000", 0x0192, b"\x03\x00"))
        await sample("corrected")
        # A separate cycle must settle the conflict before the fixture's no-op.
        await change.rotation(COMFORT)

    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, after_off=observe
    )
    audit._trial(before, on, off)
    for key, level in (("different", 4), ("unknown", None)):
        data = exports[key]
        assert data["bde_boost_fan_response"] == off["bde_boost_fan_response"]
        assert data["bde_boost_fan_state"]["controller"] == level
        with pytest.raises(audit.Incomplete, match="^fresh_feedback$"):
            audit._trial(before, on, data)
    with pytest.raises(audit.Incomplete, match="^steady_off$"):
        audit._trial(before, on, exports["expired"])
    direct = exports["direct"]
    assert direct["bde_boost_readback"] is None
    assert direct["bde_controller_fan_level_readback"] == {"level": 4, "age_seconds": 0}
    with pytest.raises(audit.Incomplete, match="^readback$"):
        audit._trial(before, on, direct)
    with pytest.raises(audit.Incomplete, match="^steady_off$"):
        audit._trial(before, on, exports["corrected"])


@pytest.mark.parametrize(
    ("register", "kind", "value"), [(0xC9, "rpm", 1740), (0xD7, "control", 5200)]
)
async def test_rejected_fan_fields_after_completed_edges(
    hass, monkeypatch, tmp_path, subtests, register, kind, value
):
    exports = {}

    async def observe(change):
        # A later round cannot change the four stored samples at either edge.
        await change.rotation(COMFORT)
        at = 100 + change.turn * 4.9
        entry = change.session.entry
        good = frame("224000", register, struct.pack("<ff", value, value))
        for index, direction in enumerate(("supply", "extract")):
            pair = [value, value]
            pair[index] = float("nan")
            bad = frame("224000", register, struct.pack("<ff", *pair))
            for rejected, payload in ((True, good + bad), (False, bad + good)):
                at += 0.001
                await change.receive(at, payload)
                report = await async_get_config_entry_diagnostics(hass, entry)
                exports[f"fan_{direction}_{kind}", rejected] = report

    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, after_off=observe
    )
    for (field, rejected), data in exports.items():
        with subtests.test(field=field, rejected=rejected):
            assert data["bde_boost_fan_response"] == off["bde_boost_fan_response"]
            if rejected:
                with pytest.raises(audit.Incomplete, match="^fresh_feedback$"):
                    audit._trial(before, on, data)
                assert data["bde_controls"]["rejected_inputs"] == [field]
            elif kind == "rpm":
                # Feedback recovered, but both bad samples broke continuity.
                assert data["bde_controls"].get("rejected_inputs", []) == []
                context = data["bde_boost_trial_context"]
                assert context["interruptions"][field] == 2
                assert context["unconfirmed"] == []
                with pytest.raises(audit.Incomplete, match="^trial_context$"):
                    audit._trial(before, on, data)
            else:
                # Recovery does not erase the contradictory drive sample.
                with pytest.raises(audit.Incomplete, match="^steady_off$"):
                    audit._trial(before, on, data)


@pytest.mark.parametrize(
    "source", ["bde_controller_fan_level_readback", "bde_requested_fan_level_readback"]
)
async def test_direct_fan_level_only_compared_after_confirmation(
    hass, monkeypatch, tmp_path, source
):
    trial = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    for position, old, new in ((1, 3, 4), (2, 4, 3)):
        report = trial[position]
        # 019A is nine whole seconds old. Final confirmation followed it
        # by 3.779 s. A reply five whole seconds old may still predate it.
        report[source] = {"level": old, "age_seconds": 10}
        audit._trial(*trial)
        report[source]["age_seconds"] = 5
        audit._trial(*trial)
        report[source]["age_seconds"] = 4
        with pytest.raises(audit.Incomplete, match="^readback$"):
            audit._trial(*trial)
        report[source]["level"] = new
        audit._trial(*trial)

    # An expired 019A is at least 30 s old. A reply aged 26 s can still
    # predate confirmation, but one aged 25 s definitely followed it.
    report["bde_boost_readback"] = None
    report[source] = {"level": 4, "age_seconds": 26}
    audit._trial(*trial)
    for level, age in ((4, 25), (4, 2), (False, 1), (3.0, 2), (5, 3), (3, -1), (3, 30)):
        report[source] = {"level": level, "age_seconds": age}
        with pytest.raises(audit.Incomplete, match="^readback$"):
            audit._trial(*trial)
