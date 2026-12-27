"""Observe the ventilation response without changing command eligibility."""

import json
import struct
from dataclasses import replace
from math import inf, nan

import pytest

from custom_components.proxon_hesp.boost_response import BoostFanResponse
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.bde_transaction import BoostReceipt
from custom_components.proxon_hesp.hesp.decoder import Decoder
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import BOOST, COMFORT, frame, reply


def speeds(supply, extract):
    return frame("224000", 0xC9, struct.pack("<ff", supply, extract))


def rotation(state, supply, extract):
    reports = [raw for _, raw in state.telemetry()]
    return b"".join(reports[:-1]) + speeds(supply, extract) + reports[-1]


def receiver():
    response = BoostFanResponse()
    current = processed = 0

    def observe(source, readings):
        response.observe(source, readings, current, processed)

    decoder = Decoder(observe)

    def send(at, raw, delay=0):
        nonlocal current, processed
        current = at
        processed = 0 if at is None else at + delay
        decoder.feed(raw)

    return response, send


def test_series_binds_the_baseline_but_cannot_bridge_gaps_or_manual_reversal():
    response, send = receiver()
    assert response.series(0) is None
    send(0, rotation(COMFORT, 1700, 1750))
    start = response.series(0)
    assert start and len(start) == 32
    send(5, rotation(BOOST, 2450, 2500))
    assert response.series(5) == start
    send(6, reply(0x19A, False))
    assert response.series(6) is None
    send(7, reply(0x19A, True))
    send(10, rotation(BOOST, 2450, 2500))
    current = response.series(10)
    assert current and current != start
    assert response.series(16.51) is None
    send(17, rotation(COMFORT, 1700, 1750))
    assert response.series(17) not in (None, current, start)
    response.reset()
    assert response.series(17) is None


async def test_manual_boost_keeps_real_speeds_separate_from_demand_and_control(
    hass, monkeypatch
):
    async with replay(hass, monkeypatch, COMFORT, timers=True) as (
        session,
        writer,
        receive,
    ):
        rt = session.runtime
        await receive(101, rotation(COMFORT, 1700, 1750))
        assert rt.diagnostics()["bde_boost_fan_response"] is None
        await receive(106, rotation(replace(BOOST, controller=3), 1690, 1710))
        await receive(111, rotation(BOOST, 1930, 2080))
        await receive(116, rotation(BOOST, 2360, 2380))
        await receive(121, rotation(BOOST, 2510, 2550))
        await receive(126, rotation(replace(COMFORT, controller=4), 2555, 2580))
        await receive(131, rotation(COMFORT, 2210, 2250))
        await receive(136, rotation(COMFORT, 1920, 1960))
        diag = await async_get_config_entry_diagnostics(hass, session.entry)
        trace = diag["bde_boost_fan_response"]
        on, off = trace["on"], trace["off"]
        assert [x["offset_s"] for x in on] == [-5, 0, 5, 10]
        assert [x["active"] for x in on] == [False, True, True, True]
        assert [x["controller"] for x in on] == [3, 3, 4, 4]
        assert [x["requested"] for x in on] == [3, 4, 4, 4]
        assert [x["supply_rpm"] for x in on] == [1700, 1690, 1930, 2360]
        assert [x["extract_rpm"] for x in off] == [2550, 2580, 2250, 1960]
        assert [x["supply_control_raw"] for x in off] == [10000, 5200, 5200, 5200]
        assert [x["extract_control_raw"] for x in on] == [5200, 10000, 10000, 10000]
        assert [x["controller"] for x in off] == [4, 4, 3, 3]
        assert [x["requested"] for x in off] == [4, 3, 3, 3]
        assert all(x["compressor_rpm"] == 0 for x in on + off)
        on[0]["supply_rpm"] = 1
        assert rt.diagnostics()["bde_boost_fan_response"]["on"][0]["supply_rpm"] == 1700
        assert not session.confirmed and not session.attempted
        assert rt.boost_timing.remaining(136) is None
        await receive(141, rotation(BOOST, 1755, 1760))
        assert set(rt.diagnostics()["bde_boost_fan_response"]) == {"on"}
        assert rt.boost_timing.remaining(141) is None
        rt.configure_p2_reference_display(False)
        assert rt.diagnostics()["bde_boost_fan_response"] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("at", [None, -1, 0, 6.50001, inf, nan])
def test_broken_flag_spacing_never_pairs_across_window(at):
    response, send = receiver()
    send(0, rotation(COMFORT, 1540, 1650))
    send(at, rotation(BOOST, 1700, 1750))
    assert response.snapshot(1) is None
    send(10, rotation(BOOST, 1900, 1980))
    assert response.snapshot(10) is None


def test_window_freshness_and_receiver_reset():
    response, send = receiver()
    send(0, rotation(COMFORT, 1500, 1510))
    send(6.5, rotation(BOOST, 1520, 1590))
    assert response.snapshot(13) is not None
    assert response.snapshot(13.00001) is None
    send(14, rotation(COMFORT, 1600, 1700))
    assert response.snapshot(14) is None
    send(19, rotation(BOOST, 1600, 1700), delay=6.501)
    assert response.snapshot(25.501) is None
    send(24, rotation(COMFORT, 1700, 1800))
    send(29, rotation(BOOST, 1710, 1780))
    assert response.snapshot(29)
    response.reset()
    assert response.snapshot(29) is None


def receipt(active, edge):
    return BoostReceipt(
        active=active,
        minutes=30,
        preset=edge - 13,
        previous=edge - 8,
        dispatch=edge - 3,
        acknowledgement=edge - 2.98,
        flag=edge,
        readback=edge + 2,
        confirmed=edge + 5.5,
    )


def test_ha_receipts_follow_their_exact_edges_without_overwriting_each_other():
    response, send = receiver()
    send(0, rotation(COMFORT, 1690, 1700))
    send(5, rotation(BOOST, 1700, 1690))
    send(10, rotation(BOOST, 2150, 2180))
    response.bind("earlier", receipt(True, 4.999999))
    assert response.operations(11) is None
    response.bind("start", receipt(True, 5))
    response.bind("duplicate", receipt(True, 5))
    send(15, rotation(BOOST, 2700, 2680))
    send(20, rotation(COMFORT, 2710, 2700))
    send(25, rotation(COMFORT, 2240, 2250))
    # A passive ending is not evidence that HA sent a second command.
    assert set(response.operations(26)) == {"on"}
    response.bind("end", receipt(False, 20))
    pair = response.operations(26)
    assert pair["on"]["operation_id"] == "start"
    assert pair["off"]["operation_id"] == "end"
    pair["on"]["ms_from_set"]["flag"] = 0
    assert response.operations(26)["on"]["ms_from_set"]["flag"] == 3000
    send(30, rotation(BOOST, 2000, 2060))
    response.bind("late_start", receipt(True, 5))
    response.bind("late_end", receipt(False, 20))
    assert response.operations(31) is None


def test_ha_receipts_expire_with_the_matching_fan_samples():
    response, send = receiver()
    send(0, rotation(COMFORT, 1690, 1700))
    send(5, rotation(BOOST, 1700, 1690))
    send(10, rotation(BOOST, 2150, 2180))
    response.bind("start", receipt(True, 5))
    assert response.operations(16.5)["on"]["operation_id"] == "start"
    assert response.operations(16.50001) is None
    send(17, rotation(BOOST, 2660, 2650))
    assert response.operations(17) is None


@pytest.mark.parametrize(
    ("at", "reports"),
    [
        (11, reply(0x19A, False) + reply(0x19A, True)),
        (11, reply(0x19A, False)),
        (11, reply(0x19A, 2)),
        (None, reply(0x19A, False)),
    ],
    ids=["brief", "contradicted", "unknown", "untimed"],
)
def test_direct_interruption_between_cyclic_reports_breaks_the_pair(at, reports):
    response, send = receiver()
    send(0, rotation(COMFORT, 1690, 1700))
    send(5, rotation(BOOST, 1700, 1690))
    send(10, rotation(BOOST, 2150, 2180))
    response.bind("start", receipt(True, 5))
    assert set(response.operations(11)) == {"on"}
    send(at, reports)
    send(15, rotation(BOOST, 2190, 2220))
    assert response.snapshot(15) is None
    assert response.operations(15) is None
    send(20, rotation(COMFORT, 2280, 2290))
    send(25, rotation(COMFORT, 1660, 1700))
    response.bind("end", receipt(False, 20))
    assert set(response.snapshot(26)) == {"off"}
    assert set(response.operations(26)) == {"off"}


def test_direct_reversal_waits_for_cyclic_edge_and_prevents_late_binding():
    response, send = receiver()
    send(0, rotation(COMFORT, 1690, 1700))
    send(5, rotation(BOOST, 1700, 1690))
    send(10, rotation(BOOST, 2150, 2180))
    send(11, reply(0x19A, False))
    response.bind("late", receipt(True, 5))
    assert response.operations(11) is None
    assert response.snapshot(11) is None
    send(11.5, speeds(2400, 2480))
    send(12, reply(0x19A, False))
    send(15, rotation(COMFORT, 2260, 2240))
    assert set(response.snapshot(15)) == {"on", "off"}
    before = response.snapshot(15)["off"][0]
    assert before["offset_s"] == -5 and before["supply_rpm"] == 2150
    assert response.operations(15) is None


@pytest.mark.parametrize("event", ["new_connection", "gap", "reversal"])
def test_no_receipt_for_removed_or_already_reversed_flag(event):
    response, send = receiver()
    send(0, rotation(COMFORT, 1600, 1610))
    send(5, rotation(BOOST, 1620, 1610))
    if event == "new_connection":
        response.reset()
        send(10, rotation(BOOST, 2100, 2110))
    elif event == "gap":
        send(12, rotation(BOOST, 2100, 2110))
    else:
        send(10, rotation(COMFORT, 2100, 2110))
    response.bind("late", receipt(True, 5))
    assert response.operations(12) is None


def test_no_substitution_from_previous_rotation_or_direct_replies():
    response, send = receiver()
    send(0, rotation(COMFORT, 1600, 1700))
    send(5, BOOST.telemetry()[4][1] + reply(0x19A, True))
    send(5.1, frame("224000", 0x208, bytes.fromhex("22100080")))
    send(5.2, speeds(2000, 2010))  # next controller already seen, wrong side of flag
    sample = response.snapshot(5.2)["on"][1]
    assert sample["active"] and not sample["conflicting_inputs"]
    for key in (
        "controller",
        "requested",
        "supply_rpm",
        "extract_rpm",
        "supply_control_raw",
        "extract_control_raw",
        "compressor_rpm",
    ):
        assert sample[key] is None


def test_independent_inputs_corruption_and_fragmented_speed_report():
    response, send = receiver()
    send(0, rotation(COMFORT, 1600, 1700))
    block = rotation(replace(BOOST, rpm=3250), nan, 2025)
    send(5, block[:-21])
    assert response.snapshot(5)["on"][1]["extract_rpm"] is None
    send(5.1, block[-21:])
    send(5.2, COMFORT.telemetry()[5][1])
    send(5.3, BOOST.telemetry()[5][1])
    sample = response.snapshot(5.3)["on"][1]
    assert sample["compressor_rpm"] == 3250
    assert sample["supply_rpm"] is None and sample["extract_rpm"] == 2025
    assert sample["requested"] is None and sample["conflicting_inputs"] == ["fan_level"]
    # Rejected samples and bad checksums must not affect other values.
    invalid = bytearray(speeds(1500, 1600))
    invalid[-1] ^= 0x01
    send(5.4, bytes(invalid))
    assert response.snapshot(5.4)["on"][1] == sample
    json.dumps(sample, allow_nan=False)


def test_too_short_for_a_second_rotation_and_no_cross_run_reuse():
    response, send = receiver()
    send(0, rotation(COMFORT, 1500, 1550))
    send(5, rotation(BOOST, 1600, 1650))
    send(10, rotation(COMFORT, 1700, 1750))
    for i in range(1, 361):
        send(10 + 5 * i, rotation(COMFORT, 1800, 1850))
    trace = response.snapshot(1810)
    assert len(trace["off"]) == 4 and len(trace["on"]) == 2
    assert trace["off"][0]["supply_rpm"] == 1600
    send(1815, rotation(BOOST, 1830, 1970))
    assert len(response.snapshot(1815)["on"]) == 2
    assert "off" not in response.snapshot(1815)


def broken_flag(state):
    invalid = bytearray(state.telemetry()[4][1])
    invalid[-1] ^= 0x01
    return bytes(invalid)


def test_lost_flag_cannot_move_a_controller_reading_into_the_next_rotation():
    response, send = receiver()
    send(0, rotation(COMFORT, 1630, 1640))
    send(4.8, BOOST.telemetry()[3][1])
    send(4.9, broken_flag(BOOST))
    send(5, BOOST.telemetry()[5][1])
    send(9.8, COMFORT.telemetry()[4][1])
    send(9.9, COMFORT.telemetry()[5][1])
    send(14.7, rotation(BOOST, 1730, 1740))
    before = response.snapshot(14.7)["on"][0]
    assert before["controller"] is None
    assert before["requested"] == 3


def test_lost_flag_and_missing_leading_frames_do_not_backfill_speed():
    response, send = receiver()
    send(0, rotation(COMFORT, 1630, 1640))
    send(4.9, BOOST.telemetry()[4][1])
    send(5, BOOST.telemetry()[5][1])
    send(9.8, broken_flag(BOOST))
    send(9.9, speeds(1824, 1815))
    at_edge = response.snapshot(9.9)["on"][1]
    assert at_edge["requested"] == 4
    assert at_edge["supply_rpm"] is None and at_edge["extract_rpm"] is None


@pytest.mark.parametrize("delay", [0.0, 0.00001])
def test_conservative_receipt_windows_keep_only_on_time_fields(delay):
    response, send = receiver()
    send(0, rotation(COMFORT, 1630, 1640))
    reports = replace(BOOST, rpm=3200).telemetry()
    send(2.75 - delay, reports[0][1])
    send(4 - delay, reports[3][1])
    send(5, reports[4][1])
    send(6 + delay, reports[5][1])
    send(7 + delay, speeds(1824, 1815) + reports[6][1])
    at_edge = response.snapshot(7 + delay)["on"][1]
    for field, expected in {
        "compressor_rpm": 3200,
        "controller": 4,
        "requested": 4,
        "supply_rpm": 1824,
        "extract_rpm": 1815,
        "supply_control_raw": 10000,
        "extract_control_raw": 10000,
    }.items():
        assert at_edge[field] == (None if delay else expected)


def test_disagreement_before_flag_is_not_hidden_by_a_repeat():
    response, send = receiver()
    send(0, rotation(COMFORT, 1630, 1640))
    for state in (BOOST, COMFORT, BOOST):
        send(4.9, state.telemetry()[3][1])
    send(5, BOOST.telemetry()[4][1])
    send(10, rotation(BOOST, 1820, 1830))
    on = response.snapshot(10)["on"]
    assert on[1]["controller"] is None
    assert on[1]["conflicting_inputs"] == ["controller_fan_level"]
    assert on[2]["controller"] == 4 and not on[2]["conflicting_inputs"]
