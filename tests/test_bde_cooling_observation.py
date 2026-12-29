"""Passive P2 cooling comparison. Permission, operating mode and operation differ."""

import asyncio
from itertools import product
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.const import STALE_SECONDS
from custom_components.proxon_hesp.cooling_observation import CoolingObservation
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.decoder import MODES, Decoder, Reading
from custom_components.proxon_hesp.hesp.transport import NoSupportedData, probe
from tests import test_bde_ha_replay as panel
from tests.test_bde_control_entities import ALL, REF, create_entry
from tests.test_bde_transaction import COMFORT, NEXT, TRIGGER, frame, reply

DIRECT = "bde_cooling_readback"
CYCLIC = "bde_cooling_report"
MODE = frame("118000", 0x020A, b"\x03\0")
ECO = frame("118000", 0x020A, b"\x02\0")


def direct(value):
    return frame("124000", 0x022A, value.to_bytes(2, "little"))


def report(value):
    return frame("118000", 0x022C, value.to_bytes(2, "little"))


@pytest.mark.parametrize("value", [0, 1])
def test_exact_routes_never_refresh_telemetry_at_any_split(value):
    other = frame("118000", 0x022A, bytes.fromhex("0000a841"))
    raw = other + direct(value) + other + report(value) + other
    for split in range(len(raw) + 1):
        seen = []
        decoder = Decoder(lambda k, rs, seen=seen: seen.append((k, rs)))
        assert decoder.feed(raw[:split]) == decoder.feed(raw[split:]) == []
        assert seen == [
            (DIRECT, [Reading(DIRECT, value)]),
            (CYCLIC, [Reading(CYCLIC, value)]),
        ]
        assert decoder.stats.accepted == decoder.stats.bde_fan_replies == 0
        assert decoder.stats.bde_cooling_replies == 1
        assert decoder.stats.bde_cooling_reports == 1
        assert decoder.feed(MODE) == [Reading("operating_mode", "comfort")]


@pytest.mark.parametrize(("route", "dp"), [("124000", 0x22A), ("118000", 0x22C)])
def test_wrong_route_length_selector_or_checksum_has_no_meaning(route, dp):
    raw = frame(route, dp, b"\x01\0")
    invalid = [
        *(
            frame(r, dp, b"\x01\0")
            for r in (
                "104000",
                "314000",
                "124001",
                "118007",
                "224000",
                "118000",
                "124000",
            )
            if r != route
        ),
        frame(route, dp | 0x10000, b"\x01\0"),
        frame(route, dp | 0x1000000, b"\x01\0"),
        *(frame(route, dp, v) for v in (b"", b"\x01", bytes(4))),
        raw[:-1] + bytes([raw[-1] ^ 1]),
    ]
    seen = []
    decoder = Decoder(lambda k, _: seen.append(k))
    assert decoder.feed(b"".join(invalid)) == []
    assert seen == []
    assert decoder.stats.checksum_rejected == 1


async def test_cooling_packets_do_not_establish_a_gateway():
    reader = asyncio.StreamReader()
    reader.feed_data((direct(1) + report(1)) * 3)
    writer = MagicMock()
    writer.wait_closed = AsyncMock()
    with (
        patch(
            "custom_components.proxon_hesp.hesp.transport.open_stream",
            return_value=(reader, writer),
        ),
        pytest.raises(NoSupportedData),
    ):
        await probe("gateway.test", 4196, timeout=0.02)
    writer.write.assert_not_called()


def comparison(value=1):
    return [
        (1, MODE),
        (1.1, report(value)),
        (3, direct(value)),
        (6, MODE),
        (6.1, report(value)),
    ]


def with_windows(events):
    """Supply normal, independent receives around a synthetic direct answer."""
    for stamp, raw in events:
        if raw in (direct(0), direct(1)):
            yield stamp - 0.025, TRIGGER
            yield stamp, raw
            yield stamp + 0.055, NEXT
        else:
            yield stamp, raw


def replay(events, *, supply_windows=True):
    observer = CoolingObservation()
    at = 0
    decoder = Decoder(
        lambda k, rs: observer.observe(k, rs, at, at),
        on_rejected_candidate=observer.reject,
    )
    for stamp, raw in with_windows(events) if supply_windows else events:
        at = stamp
        observer.receive(raw, at)
        decoder.feed(raw)
    return observer


@pytest.mark.parametrize("value", [1, 0])
def test_manual_comfort_selection_at_reply_only(value):
    events = comparison(value)
    before = replay(events[:-1])
    assert before.snapshot(6)["comfort_selection_at_readback"] is None
    observation = replay(events)
    assert observation.snapshot(7) == {
        "readback": {"value": value, "age_seconds": 4},
        "reply_window_confirmed": True,
        "report": {"value": value, "age_seconds": 0},
        "comparison": {
            "mode": "comfort",
            "report_before": value,
            "readback": value,
            "report_after": value,
        },
        "comfort_selection_at_readback": bool(value),
    }
    assert observation.snapshot(3 + STALE_SECONDS)["readback"] is None
    assert (
        observation.snapshot(3 + STALE_SECONDS)["comfort_selection_at_readback"] is None
    )
    assert observation.snapshot(7 + STALE_SECONDS) is None
    observation.reset()
    assert observation.snapshot(7) is None


@pytest.mark.parametrize(("code", "mode"), MODES.items())
@pytest.mark.parametrize(("before", "answer", "after"), product((0, 1), repeat=3))
def test_comparison_keeps_both_original_neighbours_without_inferring_a_setting(
    code, mode, before, answer, after
):
    periodic = frame("118000", 0x020A, code.to_bytes(2, "little"))
    events = [
        (1, periodic + report(before)),
        (3, direct(answer)),
        (6, periodic + report(after)),
        (11, periodic + report(after)),
    ]
    observation = replay(events)
    sample = observation.snapshot(12)
    assert sample["comparison"] == {
        "mode": mode,
        "report_before": before,
        "readback": answer,
        "report_after": after,
    }
    proven = mode == "comfort" and before == answer == after
    assert sample["comfort_selection_at_readback"] is (bool(answer) if proven else None)
    # Neither a later matching report nor a caller mutating the diagnostic
    # export can extend the comparison beyond its original observation.
    sample["comparison"].clear()
    assert observation.snapshot(12)["comparison"]["report_before"] == before
    expired = observation.snapshot(1 + STALE_SECONDS)
    assert expired["readback"]["value"] == answer
    assert expired["comparison"] is expired["comfort_selection_at_readback"] is None


@pytest.mark.parametrize(
    "obstacle",
    [
        ECO,
        reply(0x191, 2),
        reply(0x191, 8),
        frame("118000", 0x022C, bytes(4)),
        frame("124000", 0x022A, bytes(4)),
        frame("124000", 0x0191, bytes(1)),
        frame("118000", 0x020A, bytes(1)),
        *(raw[:-1] + bytes([raw[-1] ^ 1]) for raw in (MODE, direct(0), report(0))),
    ],
)
def test_veto_in_wire_order_cannot_be_undone_by_another_matching_report(obstacle):
    events = comparison()[:3] + [(4, obstacle)] + comparison()[3:]
    first = replay(events).snapshot(7)
    assert first["comparison"] is None
    assert first["comfort_selection_at_readback"] is None
    later = replay(comparison() + [(7, obstacle), (11, MODE + report(1))]).snapshot(12)
    assert later["comparison"] is None
    assert later["comfort_selection_at_readback"] is None
    # A complete, independently received sequence is usable again.
    restored = replay(events + [(t + 10, data) for t, data in comparison(0)])
    assert restored.snapshot(17)["comfort_selection_at_readback"] is False


@pytest.mark.parametrize(
    "obstacle", [reply(0x191, 3), frame("118000", 0x022A, bytes(4))]
)
def test_same_mode_reply_or_different_route_does_not_break_sequence(obstacle):
    info = replay(comparison()[:3] + [(4, obstacle)] + comparison()[3:]).snapshot(7)
    assert info["comfort_selection_at_readback"] is True


@pytest.mark.parametrize("value", [0, 1])
def test_batched_periodic_reports_still_bracket_a_separate_direct_reply(value):
    pair = MODE + report(value)
    observation = replay([(1, pair), (3, direct(value)), (6, pair)])
    assert observation.snapshot(7)["comfort_selection_at_readback"] is bool(value)


@pytest.mark.parametrize(
    ("times", "expected"),
    [
        ((1, 1.5, 3, 4.5, 5), True),
        ((1, 1.5, 3, 7.5, 8), True),
        ((1, 6, 6.1, 6.2, 11), None),
        ((1, 1.1, 1.2, 1.3, 1.4), None),
        ((1, 1.51, 3, 6, 6.25), None),
        ((1, 1.25, 3, 6, 6.51), None),
        ((1, 1.5, 3, 4.5, 4.99), None),
        ((1, 1, 3, 4.49, 4.5), None),
        ((1, 1.25, 3, 7.51, 7.75), None),
        ((1, 1.25, 3, 7.5, 7.76), None),
    ],
)
def test_rotation_and_pair_bounds(times, expected):
    events = [(t, raw) for t, (_, raw) in zip(times, comparison(), strict=True)]
    assert replay(events).snapshot(12)["comfort_selection_at_readback"] is expected


@pytest.mark.parametrize(
    ("before", "after", "accepted"),
    [
        (124.503, 128.002999999, False),
        (124.503, 128.003, True),
        (1023.9, 1030.4, True),
        (1023.9, 1030.400000001, False),
    ],
)
def test_bundled_reports_match_inclusive_rotation_limits(before, after, accepted):
    pair = MODE + report(1)
    obs = replay([(before, pair), (before + 2, direct(1)), (after, pair)])
    assert obs.snapshot(after)["comfort_selection_at_readback"] is (
        True if accepted else None
    )


@pytest.mark.parametrize("value", [0, 1])
def test_observation_and_each_word_expire_at_exact_receive_deadline(value):
    # 130.003 - 100.003 is slightly below 30 in binary floating point.
    obs = replay([(99.003 + t, raw) for t, raw in comparison(value)])
    assert obs.snapshot(130.002999999)["comfort_selection_at_readback"] is bool(value)
    expired = obs.snapshot(130.003)
    assert expired["comfort_selection_at_readback"] is expired["comparison"] is None
    assert expired["readback"]["value"] == expired["report"]["value"] == value
    for source, key in ((DIRECT, "readback"), (CYCLIC, "report")):
        single = CoolingObservation()
        word = [Reading(source, value)]
        single.observe(source, word, 100.003, 130.003)
        assert single.snapshot(130.003) is None
        single.observe(source, word, 100.003, 130.002999999)
        assert single.snapshot(130.002999999)[key]["age_seconds"] == 29
        assert single.snapshot(130.003) is None


@pytest.mark.parametrize(
    "events",
    [
        [(1, ECO), (1.1, report(0)), (3, direct(0)), (6, ECO), (6.1, report(0))],
        [(1, ECO), *comparison()[1:]],
        comparison()[:3] + [(6, ECO), (6.1, report(1))],
        comparison()[:3] + [(4, reply(0x191, 2)), *comparison()[3:]],
        comparison()[:3] + [(4, reply(0x191, 3)), (6.1, report(1))],
        [(1, MODE), (1.1, report(0)), *comparison()[2:]],
        comparison()[:-1] + [(6.1, report(0))],
        comparison()[:3] + [(8, MODE), (8.1, report(1))],
        comparison()[:3] + [(6, MODE), (8, report(1))],
        [(1, MODE + report(1) + direct(1)), (6, MODE + report(1))],
        [(1, MODE + report(1)), (6, direct(1) + MODE + report(1))],
        [(1, report(1) + MODE), (3, direct(1)), (6, MODE + report(1))],
        [(1, MODE), (0.9, report(1)), *comparison()[2:]],
        comparison()[:2] + [(1.1, direct(1)), *comparison()[3:]],
        comparison()[:2] + [(1.05, direct(1)), *comparison()[3:]],
        comparison()[:3] + [(4, report(0)), *comparison()[3:]],
        comparison() + [(7, report(0)), (8, report(1))],
        comparison() + [(7, direct(1))],
        comparison() + [(7, ECO), (8, MODE)],
    ],
)
def test_ambiguous_or_different_context_never_assumes_permission(events):
    assert replay(events).snapshot(9)["comfort_selection_at_readback"] is None


@pytest.mark.parametrize("bad", [2, 0x100, 0x101, 0xFFFF])
@pytest.mark.parametrize(
    ("source", "build", "other"),
    [("readback", direct, "report"), ("report", report, "readback")],
)
def test_reserved_word_only_invalidates_its_own_route(bad, source, build, other):
    info = replay(comparison() + [(7, build(bad))]).snapshot(8)
    assert info[source] is None
    assert info[other]["value"] == 1
    assert info["comfort_selection_at_readback"] is None


@pytest.mark.parametrize("received", [None, 100 - STALE_SECONDS, 101])
def test_undated_late_or_future_replies_cannot_refresh_an_observation(received):
    obs = CoolingObservation()
    obs.observe(DIRECT, [Reading(DIRECT, 1)], 99, 99)
    obs.observe(DIRECT, [Reading(DIRECT, 0)], received, 100)
    assert obs.snapshot(100) is None


async def test_ha_passive_cooling_cannot_override_panel_or_refresh_reception(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    monkeypatch.setattr(panel, "create_entry", lambda *_: entry)
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        runtime = session.runtime
        assert runtime.diagnostics()["bde_cooling"] is None
        for index, expected in enumerate([True, False, True]):
            start = 100 + index * 7
            for t, raw in with_windows(comparison(int(expected))):
                await receive(start + t, raw)
            info = await async_get_config_entry_diagnostics(hass, entry)
            assert info["bde_cooling"]["comfort_selection_at_readback"] is expected
            assert not ({DIRECT, CYCLIC} & set(info["fresh_keys"]))
            assert session.cooling_readback() is expected
            # A matching permission pair cannot resolve a local boost change.
            await receive(start + 6.5, reply(0x19A, 1))
            with pytest.raises(HomeAssistantError) as error:
                await runtime.async_bde_control("mode", "eco_winter")
            assert error.value.translation_key == "bde_control_panel_conflict"
            assert session.diagnostics()["panel_conflict"] == "intensive_ventilation"
            assert session.journal.record is None
        last = runtime.last_valid_received
        values = runtime.values.copy()
        await receive(124, direct(0) + report(0))
        assert runtime.last_valid_received == last
        assert runtime.values == values
        assert runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()
        runtime.configure_p2_reference_display(False)
        await receive(125, direct(1) + report(1))
        assert runtime.diagnostics()["bde_cooling"] is None
        runtime.configure_p2_reference_display(True)
        assert runtime.diagnostics()["bde_cooling"] is None
        await receive(126, direct(0))
        assert runtime.diagnostics()["bde_cooling"]["readback"]["value"] == 0
        await receive(127, None)
        assert runtime.diagnostics()["bde_cooling"] is None


async def test_ha_mode_change_and_bad_checksum_end_the_comparison(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        runtime = session.runtime
        await receive(101, ECO + report(0))
        await receive(103, direct(0))
        await receive(106, ECO + report(0))
        info = runtime.diagnostics()["bde_cooling"]
        assert info["comparison"] == {
            "mode": "eco_winter",
            "report_before": 0,
            "readback": 0,
            "report_after": 0,
        }
        assert info["comfort_selection_at_readback"] is None

        await receive(111, MODE + report(1))
        assert runtime.diagnostics()["bde_cooling"]["comparison"] is None
        await receive(113, direct(1))
        raw = direct(0)
        await receive(116, raw[:-1] + bytes([raw[-1] ^ 1]) + MODE + report(1))
        info = runtime.diagnostics()["bde_cooling"]
        assert info["comparison"] is None
        assert info["readback"] is None
        assert info["report"]["value"] == 1
        assert info["comfort_selection_at_readback"] is None
        assert runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
        writer.writelines.assert_not_called()


async def test_split_reply_invalidates_only_that_point(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        for t, raw in with_windows(comparison()):
            await receive(100 + t, raw)
        await receive(107, direct(1)[:5])
        await receive(108, direct(1)[5:] + report(1))
        info = session.runtime.diagnostics()["bde_cooling"]
        assert info["readback"] is None
        assert info["report"] == {"value": 1, "age_seconds": 0}
        assert info["comparison"] is None
        assert info["comfort_selection_at_readback"] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("incoming", [MODE, ECO, None])
async def test_cooling_diagnostic_waits_for_receiver(hass, monkeypatch, incoming):
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        for t, raw in with_windows(comparison(1)):
            await receive(100 + t, raw)
        diagnostic = session.runtime.diagnostics
        assert diagnostic()["bde_cooling"]["comfort_selection_at_readback"] is True
        queued = []
        asyncio.get_running_loop().call_soon(
            lambda: queued.append(diagnostic()["bde_cooling"])
        )
        await receive(107, incoming)
        assert queued == [None]
        info = diagnostic()["bde_cooling"]
        if incoming == MODE:
            assert info["comfort_selection_at_readback"] is True
        else:
            assert info is None or info["comfort_selection_at_readback"] is None
        writer.write.assert_not_called()


@pytest.mark.parametrize("lag", [0, 0.01])
@pytest.mark.parametrize("queued", ["pair", "trigger", "readback"])
@pytest.mark.parametrize("value", [0, 1])
async def test_reference_reselection_excludes_already_received_bytes(
    hass, monkeypatch, tmp_path, lag, queued, value
):
    hass.config.config_dir = str(tmp_path)
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        runtime = session.runtime
        runtime.configure_p2_reference_display(False)
        pair = MODE + report(value)

        def reselect():
            # The transport already stamped a single read. HA processes
            # the configuration change before its reader task resumes.
            with patch.object(
                panel.coordinator.time, "monotonic", return_value=101 + lag
            ):
                runtime.configure_p2_reference_display(True)

        asyncio.get_running_loop().call_soon(reselect)
        await receive(
            101, {"pair": pair, "trigger": TRIGGER, "readback": direct(value)}[queued]
        )
        assert runtime.diagnostics()["bde_cooling"] is None
        if queued == "trigger":
            await receive(101.025, direct(value))
            await receive(101.080, NEXT)
            assert (
                runtime.diagnostics()["bde_cooling"]["reply_window_confirmed"] is False
            )
        elif queued == "pair":
            for t, raw in with_windows([(103, direct(value)), (106, pair)]):
                await receive(t, raw)
            info = runtime.diagnostics()["bde_cooling"]
            assert info["reply_window_confirmed"] is True
            assert info["comparison"] is info["comfort_selection_at_readback"] is None

        # A complete, independently dated comparison remains usable.
        for t, raw in with_windows(comparison(1 - value)):
            await receive(110 + t, raw)
        fresh = runtime.diagnostics()["bde_cooling"]
        assert fresh["comfort_selection_at_readback"] is bool(1 - value)
        assert runtime.application_bytes_sent == 0
        writer.write.assert_not_called()


@pytest.mark.parametrize(
    "slot",
    [
        [(3.025, direct(1))],
        [(3, TRIGGER), (3.025, direct(1))],
        [(3, TRIGGER), (3.025, direct(1)), (3.323025, NEXT)],
        [(3, TRIGGER), (3.025, direct(1)), (3.080, TRIGGER), (3.09, NEXT)],
        [(3, TRIGGER + direct(1)), (3.080, NEXT)],
        [(3, TRIGGER), (3.025, direct(1) + NEXT)],
        [(3, TRIGGER), (3.025, direct(1)), (3.080, NEXT + TRIGGER)],
        [(3, TRIGGER), (3.025, direct(1)), (3.080, NEXT[:-1] + bytes([NEXT[-1] ^ 1]))],
        [
            (3, TRIGGER[:-1] + bytes([TRIGGER[-1] ^ 1])),
            (3.025, direct(1)),
            (3.080, NEXT),
        ],
        [(3, TRIGGER[:5]), (3.001, TRIGGER[5:]), (3.025, direct(1)), (3.080, NEXT)],
        [(3, TRIGGER), (3.060, direct(1)), (3.080, NEXT)],
        [(3, TRIGGER), (3.055, direct(1)), (3.066, NEXT)],
        [(3, TRIGGER), (3.025, direct(1)), (3.100000001, NEXT)],
    ],
)
def test_unconfirmed_reply_window_keeps_only_the_observations(slot):
    events = comparison()[:2] + slot + comparison()[3:]
    info = replay(events, supply_windows=False).snapshot(7)
    assert info["readback"]["value"] == info["report"]["value"] == 1
    assert info["comparison"]["mode"] == "comfort"
    assert info["reply_window_confirmed"] is False
    assert info["comfort_selection_at_readback"] is None


@pytest.mark.parametrize("value", [0, 1])
@pytest.mark.parametrize(
    ("start", "end", "inside"),
    [
        (1.099999999, 1.18, False),
        (1.1, 1.18, True),
        (5.92, 6, True),
        (5.92, 6.000000001, False),
    ],
)
def test_complete_slot_must_fit_between_the_original_reports(value, start, end, inside):
    rows = comparison(value)
    slot = [(start, TRIGGER), (start + 0.025, direct(value)), (end, NEXT)]
    events = rows[:2] + slot + rows[3:] + [(11, MODE + report(value))]
    result = replay(events, supply_windows=False).snapshot(12)
    # Each partial observation is genuine even when their clocks disagree.
    assert result["comparison"]["readback"] == value
    assert result["reply_window_confirmed"] is True
    assert result["comfort_selection_at_readback"] is (bool(value) if inside else None)


@pytest.mark.parametrize("end", [3.066, 3.100])
def test_closed_reply_does_not_confirm_a_later_unframed_reply(end):
    events = (
        comparison()[:2]
        + [(3, TRIGGER), (3.054, direct(1)), (end, NEXT)]
        + comparison()[3:]
    )
    info = replay(events, supply_windows=False).snapshot(7)
    assert info["comfort_selection_at_readback"] is True
    events.extend([(8, direct(1)), (11, MODE + report(1))])
    info = replay(events, supply_windows=False).snapshot(12)
    assert info["comparison"]["mode"] == "comfort"
    assert info["reply_window_confirmed"] is False
    assert info["comfort_selection_at_readback"] is None


async def test_repeated_trigger_vetoes_selection_even_if_cyclic_values_agree(
    hass, monkeypatch, tmp_path
):
    hass.config.config_dir = str(tmp_path)
    async with panel.replay(hass, monkeypatch, COMFORT) as (session, writer, receive):
        events = [
            (101, MODE + report(1)),
            (103, TRIGGER),
            (103.025, direct(1)),
            (103.080, frame("108000", 0x02D9, b"\x01\0")),
            (103.099, TRIGGER),
            (103.1844, NEXT),
            (106, MODE + report(1)),
        ]
        for stamp, raw in events:
            await receive(stamp, raw)
        info = session.runtime.diagnostics()["bde_cooling"]
        assert info["comparison"]["mode"] == "comfort"
        assert info["comfort_selection_at_readback"] is None
        assert session.runtime.application_bytes_sent == 0
        writer.write.assert_not_called()
