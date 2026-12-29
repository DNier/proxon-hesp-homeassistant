"""An Eco lock needs the stored choice from this link, never just the demand."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import bde_session, coordinator
from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.hesp.transport import ReceiptReader
from tests.test_bde_command_feedback import status
from tests.test_bde_control_entities import command_state
from tests.test_bde_ha_replay import cycle
from tests.test_bde_recovery import restart
from tests.test_bde_recovery import synthetic_cycle as synthetic_cycle
from tests.test_bde_transaction import (
    BOOST,
    COMFORT,
    ECO2,
    ECO3,
    NEXT,
    TRIGGER,
    frame,
    reply,
)
from tools.audit_bde_recovery import audit


def _receiver(session, feed, clock):
    def receive(*frames, delay=0.05, lag=0.0):
        for raw in frames:
            clock.now += delay - 0.05
            if lag:
                clock.now += 0.05
                session.runtime._capture_data(raw, clock.now - lag)
            else:
                feed(raw)
            session.runtime.decoder.feed(raw)

    return receive


@pytest.mark.parametrize(
    "observed", [ECO2, ECO3, replace(ECO3, mode=1, level=4), replace(ECO2, level=1)]
)
@pytest.mark.parametrize("revoked", [False, True])
async def test_panel_choice_with_fresh_cycles_unlocks_without_sending(
    hass, monkeypatch, tmp_path, observed, revoked
):
    async with restart(
        hass, monkeypatch, tmp_path, "eco_level", 2, 3, revoked=revoked
    ) as (session, feed, issue, clock):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        initial = session.journal.record
        receive = _receiver(session, feed, clock)
        frames = cycle(observed)
        receive(*frames, TRIGGER)
        receive(reply(0x196, observed.level), delay=0.022)
        receive(NEXT, delay=0.059)
        receive(*frames[2:], *frames, *frames)
        assert session.blocked and issue() is not None
        assert session.runtime.eco_selection() == observed.level
        receive(TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked and issue() is None
        assert command_state(hass) == ("reconciled", "eco_level")
        assert status(hass).attributes["resolution"] == "panel"
        assert status(hass).attributes["missing_confirmation"] == "unknown"
        assert session.attempted == session.confirmed == session.sent_bytes == 0
        reopened = BdeJournal()
        await reopened.open(hass, session.entry)
        assert reopened.record == replace(
            initial, resolution="panel", observed=observed.level
        )
        assert not reopened.blocked
        if revoked:
            assert not session.permissions


@pytest.mark.parametrize(
    "fault",
    [
        "other_mode",
        "other_demand",
        "prior_unknown",
        "bundled_trigger",
        "bundled_reply",
        "split",
        "missing_close",
        "split_close",
        "wrong_choice",
        "unsupported",
        "late_reply",
        "late_dispatch",
        "late_delivery",
        "early_close",
        "opposite",
        "mode_change",
        "disconnect",
        "invalid_crc",
        "no_recent_selection",
    ],
)
async def test_no_passive_unlock_with_ambiguous_stored_choice(
    hass, monkeypatch, tmp_path, fault
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        initial = session.journal.record
        receive = _receiver(session, feed, clock)
        frames = cycle(ECO2)
        before = cycle({"other_mode": COMFORT, "other_demand": ECO3}.get(fault, ECO2))
        if fault == "bundled_trigger":
            receive(*before[:-1], before[-1] + TRIGGER)
        elif fault == "prior_unknown":
            receive(TRIGGER)
        else:
            receive(*before, TRIGGER, lag=0.05 if fault == "late_delivery" else 0)
        raw = reply(0x196, {"wrong_choice": 3, "unsupported": 5}.get(fault, 2))
        if fault == "split":
            receive(raw[:-1], raw[-1:], delay=0.011)
        elif fault == "bundled_reply":
            receive(raw + NEXT, delay=0.022)
        elif fault == "late_dispatch":
            receive(raw, delay=0.07, lag=0.048)
        else:
            receive(raw, delay=0.061 if fault == "late_reply" else 0.022)
        if fault == "split_close":
            receive(NEXT[:-1], NEXT[-1:], delay=0.03)
        elif fault not in ("bundled_reply", "missing_close"):
            receive(NEXT, delay=0.031 if fault == "early_close" else 0.059)
        if fault == "disconnect":
            session.disconnect()
        if fault == "opposite":
            receive(reply(0x196, 3))
        if fault == "invalid_crc":
            receive(b"\x00" * 10)
        if fault == "no_recent_selection":
            session.runtime.fan_observation.reset()
        receive(*frames[2:])
        if fault == "mode_change":
            receive(*cycle(COMFORT))
        receive(*(frames * 3), TRIGGER)
        await hass.async_block_till_done()
        assert session.blocked and session.journal.record == initial
        assert issue() is not None


async def test_manual_comparison_needs_fresh_eco_feedback_after_a_delayed_rotation(
    hass, monkeypatch, tmp_path
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        receive = _receiver(session, feed, clock)
        initial = session.journal.record
        regular = cycle(ECO2)
        receive(*(regular * 3), TRIGGER)
        assert session.runtime.fan_comparison()["status"] == "matching"
        # Five deliveries keep the transport live, but none contains
        # a new mode, fan request, controller stage or boost flag.
        receive(*regular[1:6], delay=1.2)
        assert session.runtime.fan_comparison() is None
        with pytest.raises(HomeAssistantError) as error:
            await session.reconcile_eco(initial.operation_id, 2)
        assert error.value.translation_key == "bde_control_mismatch"
        assert session.blocked and session.journal.record == initial
        assert issue() is not None
        receive(*regular[6:], *(regular * 3), TRIGGER)
        await session.reconcile_eco(initial.operation_id, 2)
        assert session.journal.record == replace(
            initial, resolution="manual", observed=2
        )
        assert status(hass).attributes["resolution"] == "manual"
        assert status(hass).attributes["missing_confirmation"] == "unknown"
        assert session.attempted == session.confirmed == session.sent_bytes == 0


@pytest.mark.parametrize(
    "position", (59, 66, 67, 69), ids=("mode", "controller", "boost", "demand")
)
async def test_partial_eco_feedback_ages_from_its_first_byte(
    hass, monkeypatch, tmp_path, position
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        receive = _receiver(session, feed, clock)
        initial = session.journal.record
        regular = cycle(ECO2)
        field = regular[position]
        receive(*(regular * 2))
        receive(*regular[:position], delay=0.01)
        receive(field[:4])
        first_byte = clock.now
        receive(field[4:-1], field[-1:], delay=0.7)
        receive(*regular[position + 1 :], *regular[:position])
        # All other inputs are fresh. This one only appears fresh if its
        # checksum byte is mistaken for the beginning of the reply.
        assert clock.now - first_byte == pytest.approx(6.25)
        with pytest.raises(HomeAssistantError) as error:
            await session.reconcile_eco(initial.operation_id, 2)
        assert error.value.translation_key == "bde_control_mismatch"
        assert session.blocked and session.journal.record == initial
        assert issue() is not None
        receive(field)
        await session.reconcile_eco(initial.operation_id, 2)
        assert not session.blocked and issue() is None
        assert session.attempted == session.confirmed == session.sent_bytes == 0


async def test_manual_comparison_must_wait_for_bytes_already_in_reader(
    hass, monkeypatch, tmp_path
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        receive = _receiver(session, feed, clock)
        receive(*(cycle(ECO2) * 3), TRIGGER)
        initial = session.journal.record
        reader = ReceiptReader()
        session.runtime._reader = reader
        reader.feed_data(reply(0x196, 3))
        with pytest.raises(HomeAssistantError) as error:
            await session.reconcile_eco(initial.operation_id, 2)
        assert error.value.translation_key == "bde_control_mismatch"
        assert issue() is not None and session.journal.record == initial
        receive(await reader.read(1024))
        receive(*(cycle(ECO2) * 3), TRIGGER)
        with pytest.raises(HomeAssistantError):
            await session.reconcile_eco(initial.operation_id, 2)
        assert session.blocked


def test_stored_selection_audit_never_borrows_a_preceding_rotation(tmp_path):
    rows = []
    now = datetime(2026, 12, 27, tzinfo=UTC)
    frames = cycle(ECO2)
    stored = reply(0x196, 2)
    for raw in frames + [TRIGGER, stored, NEXT] + frames[2:] + frames * 2 + [TRIGGER]:
        now += timedelta(milliseconds=22 if raw == stored else 50)
        rows.append({"hex": raw.hex(), "received_utc": now.isoformat()})
    files = []
    for i, chunks in enumerate((rows, rows[:99], rows[99:])):
        path = tmp_path / f"private-{i}.json"
        path.write_text(
            json.dumps(
                {"data": {"event_capture": {"passive_capture": {"chunks": chunks}}}}
            )
        )
        files.append(path)
    assert audit(files[1:])["with_stored_eco_sequence"] == 0
    result = audit(files)
    assert result["with_stored_eco_sequence"] == 1
    assert "private" not in repr(result)


@pytest.mark.parametrize("observed", [COMFORT, BOOST], ids=["off", "on"])
async def test_delayed_fragment_cannot_reconcile_boost_after_fan_feedback_expired(
    hass, monkeypatch, tmp_path, observed
):
    async with restart(
        hass, monkeypatch, tmp_path, "boost", True, False, revoked=True
    ) as (session, feed, issue, clock):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        receive = _receiver(session, feed, clock)
        original = session.journal.record
        regular = cycle(observed)
        receive(*(regular * 3), TRIGGER + NEXT[:-4])
        assert session.runtime.fan_comparison()["status"] == "matching"
        # A regular request arrives in fragments. The stream remains live
        # while the last mode, fan levels and intensive flag all expire.
        receive(*(bytes([byte]) for byte in NEXT[-4:]), delay=1.2)
        await hass.async_block_till_done()
        assert session.runtime.fan_comparison() is None
        assert session.blocked and session.journal.record == original
        assert issue() is not None
        receive(b"".join(regular[2:]))
        await hass.async_block_till_done()
        assert not session.blocked and issue() is None
        assert session.journal.record == replace(
            original, resolution="passive", observed=observed.boost
        )
        assert not session.permissions and session.sent_bytes == 0


@pytest.mark.parametrize("position", ["first", "last", "next"])
async def test_all_ones_do_not_resolve_an_open_boost_request(
    hass, monkeypatch, tmp_path, position
):
    async with restart(hass, monkeypatch, tmp_path, "boost", True, False) as (
        session,
        feed,
        issue,
        clock,
    ):
        receive = _receiver(session, feed, clock)
        flags = frame("118000", 0x1F8, bytes.fromhex("ffffffff"))
        frames = cycle(BOOST)
        window = frames * 3
        if position == "next":
            receive(*window, b"".join(frames[:67]) + flags)
        else:
            window[67 if position == "first" else 263] = flags
            receive(*window, TRIGGER)
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        assert session.journal.record.unresolved
        session.disconnect()
        receive(*(frames * 3), TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked and session.journal.record.observed is True
