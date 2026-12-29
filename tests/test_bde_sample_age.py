"""Age control inputs from the first contributing bytes on the HA receiver."""

import asyncio

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.const import STALE_SECONDS
from custom_components.proxon_hesp.hesp import transport
from tests.test_bde_display import COMFORT_BLANK_SOURCES
from tests.test_bde_ha_replay import cycle
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import ECO3, frame, reply
from tests.test_heat_recovery import CYCLE, ESTIMATE

START = 101.0
LIMIT = START + STALE_SECONDS
RPM, TARGET, MODE = (raw for _, raw in ECO3.telemetry()[:3])


def remaining(skip):
    return b"".join(raw for raw in cycle(ECO3) if raw != skip)


async def no_confirmation(hass, panel):
    """Avoid HA silently skipping an unavailable entity."""
    ctx = Context()
    with pytest.raises(HomeAssistantError) as error:
        await panel.session.runtime.async_bde_control("mode", "eco_winter", context=ctx)
    assert error.value.translation_key == "bde_control_unavailable"
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx)
    assert error.value.translation_key == "bde_result_missing"
    assert panel.session.journal.record is None
    panel.writer.write.assert_not_called()


async def verify_fresh(hass, panel):
    ctx = Context()
    await _select_mode(hass, ctx)
    assert (await _check(hass, ctx))["status"] == "unchanged"
    assert panel.session.journal.record is None
    assert panel.session.runtime.application_bytes_sent == 0
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("raw", "keys"),
    [
        (MODE, ("operating_mode",)),
        (RPM, ("raw_051c", "compressor_rpm")),
        (TARGET, ("target_temperature",)),
    ],
    ids=["mode", "compressor", "target"],
)
@pytest.mark.parametrize("cut", [1, 8], ids=["partial-header", "complete-header"])
async def test_fragment_age_survives_multiple_reads(hass, panel, raw, keys, cut):
    rt = panel.session.runtime
    # The preceding rotation ends in undecoded bytes. They predate this
    # fragment and must not be used as its first receipt after resync.
    await panel.receive(START, raw[:cut])
    await panel.receive(START + 4, raw[cut:9])
    await panel.receive(START + 9, raw[9:-1])
    # Finish the old sample and deliver the remaining fresh inputs in one read.
    await panel.receive(LIMIT - 0.001, raw[-1:] + remaining(raw))
    assert all(rt.get(key) is not None for key in keys)
    await verify_fresh(hass, panel)
    await panel.receive(LIMIT, remaining(raw))
    assert all(rt.get(key) is None for key in keys)
    await no_confirmation(hass, panel)
    # The other inputs are still fresh. Only this one needs replacing.
    await panel.receive(LIMIT + 1, raw)
    await verify_fresh(hass, panel)


@pytest.mark.parametrize(
    "old", [MODE, RPM, reply(0x191, 2)], ids=["same-key", "two-values", "direct"]
)
async def test_fresh_tail_does_not_inherit_fragment_age(hass, panel, old):
    rt = panel.session.runtime
    await panel.receive(START, old[:-2])
    await panel.receive(LIMIT, old[-2:] + MODE + remaining(MODE))
    assert rt.get("operating_mode").value == "eco_winter"
    if old == reply(0x191, 2):
        assert rt.diagnostics()["bde_mode_readback"] is None
        # A fresh mode in the same read cannot settle an ambiguous 0191.
        with pytest.raises(HomeAssistantError) as error:
            await _select_mode(hass, Context())
        assert error.value.translation_key == "bde_control_panel_conflict"
        await panel.receive(LIMIT + 1, MODE)
    await verify_fresh(hass, panel)


@pytest.mark.parametrize("partial", [False, True], ids=["merged", "bounded-drain"])
async def test_coalesced_callbacks_keep_oldest_age(hass, panel, monkeypatch, partial):
    rt = panel.session.runtime
    reader = rt._reader
    # The receiver reads at most 4096 bytes. Pad so that the mode spans
    # two reads in the second case. These neutral frames carry no settings.
    neutral = frame("118007", 0x191, b"\x00\x00")
    prefix = neutral * (4096 // len(neutral) if partial else 1)
    if partial:
        assert len(prefix) < 4096 < len(prefix) + len(MODE)
    before = rt.decoder.stats.bytes_received
    with monkeypatch.context() as clock:
        # The real ReceiptReader sees three callbacks before its next read.
        for at, piece in (
            (START, prefix + MODE[:1]),
            (START + 5, MODE[1:8]),
            (LIMIT, MODE[8:]),
        ):
            clock.setattr(transport.time, "monotonic", lambda at=at: at)
            reader.feed_data(piece)
        await asyncio.sleep(0)
        assert rt.decoder.stats.bytes_received == before + len(prefix) + len(MODE)
        assert reader.oldest_received_at == START and reader.received_at is None
        assert not reader.has_pending_data
    await panel.receive(LIMIT, remaining(MODE))
    assert rt.get("operating_mode") is None
    await no_confirmation(hass, panel)
    await panel.receive(LIMIT + 1, MODE)
    assert reader.oldest_received_at == reader.received_at == LIMIT + 1
    await verify_fresh(hass, panel)


async def test_merged_direct_response_cannot_release_an_earlier_result(hass, panel):
    rt = panel.session.runtime
    ctx = Context()
    await _select_mode(hass, ctx)
    rt._reader.feed_data(reply(0x191, 2))
    rt._reader.feed_data(MODE)
    await asyncio.sleep(0)
    assert rt.decoder.stats.bde_mode_replies == 1
    assert rt.diagnostics()["bde_mode_readback"] is None
    with pytest.raises(HomeAssistantError) as error:
        await _check(hass, ctx)
    assert error.value.translation_key == "bde_result_missing"
    with pytest.raises(HomeAssistantError) as error:
        await _select_mode(hass, Context())
    assert error.value.translation_key == "bde_control_panel_conflict"
    await panel.receive(START, MODE)
    await verify_fresh(hass, panel)


@pytest.mark.parametrize("cut", [1, 8, -1])
async def test_display_led_and_stage_keep_their_own_receipt_deadlines(panel, cut):
    rt = panel.session.runtime
    mode, status, valve, rpm = COMFORT_BLANK_SOURCES
    for at in (101, 106, 111, 116):
        await panel.receive(at, mode + status + valve + rpm)
    assert rt.get_bde_operating_display() == "blank"
    await panel.receive(117, mode[:cut])
    await panel.receive(120, mode[cut:] + status + valve + rpm)
    assert rt.values["operating_mode"][1] == 117
    assert rt.values["raw_0208"][1] == 120
    await panel.receive(123, TARGET)
    assert rt.get_bde_operating_display() == "blank"
    await panel.receive(123.001, TARGET)
    assert rt.get_bde_operating_display_state() == "stale_sources"
    assert rt.get("controller_fan_level").value == 3
    await panel.receive(125, TARGET)
    assert rt.bde_display.green_led_basis(125) == "display_reference"
    await panel.receive(125.001, TARGET)
    assert rt.get("controller_fan_level") is None
    assert rt.bde_display.green_led_basis(125.001) == "inferred_continuity"
    await panel.receive(129.001, TARGET)
    assert rt.get_bde_green_led() is None
    assert rt.get("operating_mode").value == "comfort"
    panel.writer.write.assert_not_called()


@pytest.mark.parametrize(
    ("index", "limit"), [(0, 30), (1, 30), (2, 15), (3, 15), (4, 30)]
)
@pytest.mark.parametrize("delay", ["fragment", "queued", "merged"])
async def test_heat_recovery_ages_each_input_from_its_first_byte(
    panel, monkeypatch, index, limit, delay
):
    rt = panel.session.runtime
    all_frames = b"".join(CYCLE)
    other = b"".join(CYCLE[:index] + CYCLE[index + 1 :])
    for at in range(101, 162, 5):
        await panel.receive(at, all_frames)
    assert rt.get_heat_recovery_estimate() == ESTIMATE

    sample = CYCLE[index]
    if delay == "fragment":
        await panel.receive(162, sample[:3])
        await panel.receive(163, sample[3:-1])
        await panel.receive(165, sample[-1:] + other)
    else:
        # Defer the real reader task and optionally combine two callbacks.
        with monkeypatch.context() as clock:
            clock.setattr(transport.time, "monotonic", lambda: 162)
            rt._reader.feed_data(sample)
            clock.setattr(transport.time, "monotonic", lambda: 165)
            if delay == "merged":
                rt._reader.feed_data(other)
            await asyncio.sleep(0)
            assert not rt._reader.has_pending_data
    deadline = 162 + limit
    for at in range(166, deadline, 5):
        await panel.receive(at, other)
    await panel.receive(deadline, other)
    assert rt.get_heat_recovery_estimate() == ESTIMATE
    await panel.receive(deadline + 0.001, other)
    assert rt.get_heat_recovery_estimate() is None
    await panel.receive(deadline + 1, all_frames)
    if index == 4:
        # Temperatures alone do not interrupt a continuous guard interval.
        assert rt.get_heat_recovery_estimate() == ESTIMATE
    else:
        assert rt.get_heat_recovery_estimate() is None
        for at in range(deadline + 6, deadline + 61, 5):
            await panel.receive(at, all_frames)
            assert rt.get_heat_recovery_estimate() is None
        await panel.receive(deadline + 61, all_frames)
        assert rt.get_heat_recovery_estimate() == ESTIMATE
    assert rt.application_bytes_sent == 0
    panel.writer.write.assert_not_called()
