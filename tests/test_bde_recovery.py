"""Reconcile from new traffic only. No HA gateway, polling or bus writes."""

import asyncio
import hashlib
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import bde_session, coordinator
from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import CONF_P2_BINDING, DOMAIN
from custom_components.proxon_hesp.hesp import bde_window, transport
from custom_components.proxon_hesp.hesp.bde_recovery import (
    BdeRecovery,
    DeliveryRecovery,
)
from tests.test_bde_command_feedback import status
from tests.test_bde_control_entities import ALL, REF, command_state, create_entry, ids
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import (
    BOOST,
    COMFORT,
    COOLER,
    ECO2,
    ECO3,
    TRIGGER,
    reply,
)


@pytest.fixture(autouse=True)
def synthetic_cycle(monkeypatch):
    ident = b"".join(f[:-2] if f[0] == 16 else f[:8] for f in cycle(COMFORT))
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(ident).hexdigest())


@pytest.mark.parametrize(
    "fault",
    [
        "gap",
        "crc",
        "duplicate",
        "reply",
        "identity",
        "target",
        "stage",
        "boost",
        "mode",
        "slow",
    ],
)
def test_only_complete_regular_cycles_qualify(fault):
    recovery = BdeRecovery()
    now = 100.0
    for turn in range(3):
        frames = cycle(COMFORT)
        if turn == 2:
            if fault == "crc":
                frames[67] = frames[67][:-1] + bytes([frames[67][-1] ^ 1])
            if fault == "duplicate":
                frames[82] = frames[81]
            if fault == "reply":
                frames[66] = reply(0x19A, True)
            if fault == "identity":
                frames[4], frames[5] = frames[5], frames[4]
            if fault == "stage":
                frames = cycle(replace(COMFORT, controller=2))
            if fault == "target":
                frames = cycle(COOLER)
            if fault == "boost":
                frames = cycle(replace(COMFORT, boost=True))
            if fault == "mode":
                frames = cycle(ECO3)
        for i, raw in enumerate(frames):
            if fault == "gap" and (turn, i) == (2, 70):
                now += 1.6
            assert recovery.feed(raw, now) is None
            now += 0.06 if fault == "slow" else 0.05
    assert recovery.feed(TRIGGER, now) is None


def test_partial_next_cycle_and_silence_revoke_manual_evidence():
    recovery = BdeRecovery()
    now = 100
    for raw in cycle(ECO2) * 3:
        assert recovery.feed(raw, now) is None
        now += 0.05
    assert recovery.feed(TRIGGER, now).level == 2
    assert recovery.stable(now + 1.501) is None
    # In a separate stream an already received change also disqualifies the
    # previous evidence even if it shares a TCP receive with a cycle boundary.
    recovery.reset()
    for raw in cycle(ECO2) * 3:
        assert recovery.feed(raw, now) is None
        now += 0.05
    assert recovery.feed(b"".join(cycle(ECO3)[:70]), now) is None


@pytest.mark.parametrize(
    ("starts", "split", "first"),
    [
        ((100, 104.9, 109.8, 113.4), 3, 113.3),  # shortest cycle: 3.5 s
        ((100, 104.9, 109.9, 116.2), 2, 109.7),  # longest cycle: 6.5 s
        ((100, 104.9, 109.3, 113.1), 3, 113.0),  # shortest series: 13 s
        ((100.1, 105.5, 111.2, 117), 0, 100.0),  # longest series: 17 s
    ],
)
@pytest.mark.parametrize("early", [None, "delivery", "dispatch"])
def test_split_start_cannot_hide_a_short_or_long_recovery_cycle(
    starts, split, first, early
):
    recovery = DeliveryRecovery()
    frames = cycle(COMFORT)
    for turn, end in enumerate(starts):
        if turn == split:
            # Only one of the two observations exceeds its bound by 1 µs.
            dispatch = first - 0.000001 if early == "dispatch" else first
            begin = first - 0.000001 if early == "delivery" else first
            assert recovery.feed(TRIGGER[:-1], dispatch + 0.015625, begin) is None
            raw = TRIGGER[-1:]
        else:
            raw = TRIGGER
        sample = recovery.feed(raw, end + 0.015625, end)
        if turn < 3:
            assert sample is None
            following = first if turn + 1 == split else starts[turn + 1]
            for i, frame in enumerate(frames[1:], 1):
                now = end + (following - end) * i / len(frames)
                assert recovery.feed(frame, now + 0.015625, now) is None
    if early:
        assert sample is None
    else:
        assert sample and sample.setting("boost") is False


@asynccontextmanager
async def restart(
    hass, monkeypatch, tmp_path, key, desired, previous, *, moved=False, revoked=False
):
    """Simulate a power loss between a durable reservation and its outcome."""
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, **ALL})
    old = BdeJournal()
    await old.open(hass, entry)
    await old.reserve(entry, key, desired, previous)
    if revoked:
        hass.config_entries.async_update_entry(entry, options={REF: True})
    if moved:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "host": "other.test"}
        )
    writer = Mock()
    writer.is_closing.return_value = False
    monkeypatch.setattr(transport, "select", Mock(return_value=([], [], [])))
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(
        bde_session, "time", SimpleNamespace(monotonic=lambda: clock.now)
    )

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        reader = asyncio.StreamReader()
        writer_callback(writer)
        reader.feed_data(b"".join(cycle(COMFORT)))
        yield reader

    monkeypatch.setattr(coordinator, "open_receiver", receiver)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    session = entry.runtime_data._bde_session
    assert session.blocked
    assert session.journal.record == old.record
    if moved:
        assert not entry.options and not session.permissions
        assert not any(ids(hass).values())
    elif revoked:
        assert not any(ids(hass).values())
    else:
        switch = hass.states.get(ids(hass)["boost"])
        assert switch.state == "off" and switch.attributes["write_blocked"]

    def feed(*frames):
        for raw in frames:
            clock.now += 0.05
            entry.runtime_data._capture_data(raw, clock.now)

    def issue():
        return ir.async_get(hass).async_get_issue(DOMAIN, session._issue_id)

    try:
        assert issue() is not None
        yield session, feed, issue, clock
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        writer.write.assert_not_called()


@pytest.mark.parametrize("reason", ["delivery_gap", "dispatch_gap", "stale", "mixed"])
async def test_delivery_and_dispatch_must_both_support_passive_recovery(
    hass, monkeypatch, tmp_path, reason
):
    async with restart(hass, monkeypatch, tmp_path, "boost", True, False) as (
        session,
        feed,
        issue,
        clock,
    ):
        regular = cycle(COMFORT)
        start = clock.now
        for i, raw in enumerate([*regular, *regular, *regular, TRIGGER]):
            stamp = start + (i + 1) * 0.05
            if reason == "delivery_gap" and i > 220:
                stamp += 1.49
            clock.now = stamp
            if reason == "delivery_gap" and i == 220:
                # At the reader the 1.54 s transport gap looks like 1.45 s.
                clock.now += 0.09
            if reason == "dispatch_gap" and i == 294:
                clock.now += 1.46
            if reason == "stale" and i == 294:
                clock.now += 1.51
            if reason == "mixed" and i == 220:
                stamp = None
            session.runtime._capture_data(raw, stamp)
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        assert session.confirmed == 0
        feed(*(regular * 4), TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked and issue() is None
        assert session.journal.record.status == "unconfirmed"


async def test_duplicate_discards_recovery_progress_and_requires_new_cycles(
    hass, monkeypatch, tmp_path
):
    async with restart(hass, monkeypatch, tmp_path, "boost", True, False) as (
        session,
        feed,
        issue,
        _,
    ):
        rotation = cycle(COMFORT)
        feed(*(rotation * 2))
        other = MockConfigEntry(
            domain=DOMAIN, unique_id="other", data=dict(session.entry.data)
        )
        other.add_to_hass(hass)
        feed(*(rotation * 4))
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        assert command_state(hass) == ("unconfirmed", "boost")
        # A configuration correction does not itself reconcile a command.
        hass.config_entries.async_update_entry(
            other, data={**other.data, "host": "different.test"}
        )
        feed(*(rotation * 2))
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        feed(*rotation, TRIGGER)
        await hass.async_block_till_done()
        assert command_state(hass) == ("reconciled", "boost")
        assert session.journal.record.status == "unconfirmed"
        assert session.confirmed == 0 and not session.blocked


async def test_recovery_visible_without_grants_even_after_reload(
    hass, monkeypatch, tmp_path
):
    async with restart(
        hass, monkeypatch, tmp_path, "boost", True, False, revoked=True
    ) as (session, feed, issue, _):
        entry = session.entry
        assert command_state(hass) == ("unconfirmed", "boost")
        feed(*(cycle(COMFORT) * 3), TRIGGER)
        await hass.async_block_till_done()
        assert command_state(hass) == ("reconciled", "boost")
        assert issue() is None
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert not any(ids(hass).values())
        assert command_state(hass) == ("reconciled", "boost")
        assert not entry.runtime_data.bde_permissions
        assert status(hass).attributes["boost_observed"] == "off"


@pytest.mark.parametrize("change", ["device", "port", "binding", "reference"])
async def test_revoked_controls_need_three_new_cycles_after_identity_conflict(
    hass, monkeypatch, tmp_path, change
):
    async with restart(
        hass, monkeypatch, tmp_path, "boost", True, False, revoked=True
    ) as (session, feed, issue, _):
        entry = session.entry
        initial = session.journal.record
        regular = cycle(COMFORT)
        feed(*(regular * 2))
        restore, foreign = {
            "device": ({"unique_id": entry.unique_id}, {"unique_id": "different"}),
            "port": ({"data": entry.data}, {"data": {**entry.data, "port": 4296}}),
            "binding": (
                {"options": entry.options},
                {"options": {**entry.options, CONF_P2_BINDING: "0" * 64}},
            ),
            "reference": (
                {"options": entry.options},
                {"options": {**entry.options, REF: False}},
            ),
        }[change]
        # HA listeners have not applied the edit yet. A matching stream from
        # the previous owner must still stop counting towards recovery.
        async with session.runtime.config_update_lock:
            assert hass.config_entries.async_update_entry(entry, **foreign)
            feed(*(regular * 3))
            assert hass.config_entries.async_update_entry(entry, **restore)
        await hass.async_block_till_done()
        feed(*(regular * 2))
        await hass.async_block_till_done()
        assert issue() is not None and session.journal.record == initial
        assert session.blocked and not session.permissions
        feed(*regular, TRIGGER)
        await hass.async_block_till_done()
        assert session.journal.record == replace(
            initial, resolution="passive", observed=False
        )
        assert issue() is None and not session.blocked
        assert not session.permissions and not any(ids(hass).values())
        assert session.attempted == session.confirmed == session.sent_bytes == 0


@pytest.mark.parametrize(
    ("key", "desired", "previous", "observed", "actual"),
    [
        ("boost", True, False, BOOST, True),
        ("boost", True, False, COMFORT, False),
        ("boost", False, True, COMFORT, False),
        ("boost", False, True, BOOST, True),
        ("boost", True, False, ECO2, False),
        ("boost", False, True, ECO3, False),
        ("mode", "eco_winter", "comfort", ECO3, "eco_winter"),
        (
            "mode",
            "eco_winter",
            "comfort",
            replace(ECO3, level=1, controller=3),
            "eco_winter",
        ),
        ("target", 20.5, 21.0, COOLER, 20.5),
        ("target", 20.5, 21.0, replace(COMFORT, target=22.0), 22.0),
    ],
)
async def test_passive_recovery_never_promotes_old_outcome(
    hass, monkeypatch, tmp_path, key, desired, previous, observed, actual
):
    async with restart(hass, monkeypatch, tmp_path, key, desired, previous) as (
        session,
        feed,
        issue,
        _,
    ):
        assert issue().translation_key == (
            "bde_control_boost_stop_waiting"
            if key == "boost" and desired is False
            else "bde_control_waiting"
        )
        assert command_state(hass) == ("unconfirmed", key)
        direction = ("on" if desired else "off") if key == "boost" else None
        assert status(hass).attributes.get("boost_request") == direction
        assert "boost_observed" not in status(hass).attributes
        assert status(hass).attributes["missing_confirmation"] == "unknown"
        frames = cycle(observed)
        feed(*(frames * 2))
        session.disconnect()
        feed(*(frames * 2))
        assert session.blocked
        feed(*frames, TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked
        assert issue() is None
        result = session.diagnostics()
        assert result["status"] == "unconfirmed"
        assert result["resolution"] == "passive"
        assert command_state(hass) == ("reconciled", key)
        assert status(hass).attributes.get("boost_request") == direction
        if key == "boost":
            assert status(hass).attributes["boost_observed"] == (
                "on" if actual else "off"
            )
        else:
            assert "boost_observed" not in status(hass).attributes
        assert result["observed"] == actual
        assert result["settings_attempted"] == result["settings_confirmed"] == 0
        assert result["previous"] == previous and result["requested"] == desired
        # A second restart keeps the original outcome and the observed state.
        reopened = BdeJournal()
        await reopened.open(hass, session.entry)
        assert not reopened.blocked
        assert reopened.record == session.journal.record


@pytest.mark.parametrize(
    "state",
    [
        replace(ECO2, controller=3),
        replace(ECO3, controller=2),
        replace(BOOST, mode=2),
        replace(ECO3, level=4),
        replace(ECO3, mode=1),
        replace(ECO3, mode=4),
        replace(ECO3, mode=0),
    ],
)
async def test_local_programme_must_establish_boost_off(
    hass, monkeypatch, tmp_path, state
):
    async with restart(
        hass, monkeypatch, tmp_path, "boost", True, False, revoked=True
    ) as (session, feed, issue, _):
        original = session.journal.record
        feed(*(cycle(state) * 3), *cycle(ECO3), *cycle(ECO3))
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        assert session.journal.record == original
        feed(*cycle(ECO3), TRIGGER)
        await hass.async_block_till_done()
        assert issue() is None and not session.permissions
        assert session.journal.record == replace(
            original, resolution="passive", observed=False
        )
        assert status(hass).attributes["boost_request"] == "on"
        assert status(hass).attributes["boost_observed"] == "off"
        assert session.runtime.eco_selection() is None


@pytest.mark.parametrize(
    ("key", "requested", "previous", "baseline", "changed", "pos"),
    [
        ("target", 20.5, 21.0, COMFORT, COOLER, 53),
        ("boost", True, False, COMFORT, BOOST, 67),
        ("eco_level", 3, 2, ECO2, ECO3, 69),
    ],
)
@pytest.mark.parametrize("tail", ["unchanged", "changed", "bad_crc", "disconnect"])
async def test_restart_waits_for_last_byte_before_reconciliation(
    hass, monkeypatch, tmp_path, key, requested, previous, baseline, changed, pos, tail
):
    async with restart(hass, monkeypatch, tmp_path, key, requested, previous) as (
        session,
        feed,
        issue,
        _,
    ):
        operation = session.journal.record.operation_id
        frames = cycle(baseline)
        feed(*(frames * 3))
        # A fourth trigger closes the three cycles. A new setting in the
        # same receive is missing only the last byte of its checksum.
        following = cycle(changed) if tail == "changed" else frames
        field = following[pos]
        feed(b"".join(frames[:pos]) + field[:-1])
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        if key == "eco_level":
            with pytest.raises(HomeAssistantError) as error:
                await session.reconcile_eco(operation, previous)
            assert error.value.translation_key == "bde_control_mismatch"

        if tail == "disconnect":
            session.disconnect()
        else:
            feed(bytes([field[-1] ^ int(tail == "bad_crc")]))
        await hass.async_block_till_done()
        if tail != "unchanged":
            assert session.blocked and issue() is not None
            if key == "eco_level":
                with pytest.raises(HomeAssistantError):
                    await session.reconcile_eco(operation, previous)
            # Fresh matching cycles must still be able to resolve to what
            # the panel now shows, even when it differs from the request.
            if tail != "disconnect":
                feed(*following[pos + 1 :])
            feed(*(following * 3), TRIGGER)
            await hass.async_block_till_done()

        expected = requested if tail == "changed" else previous
        if key == "eco_level":
            assert session.blocked
            await session.reconcile_eco(operation, expected)
        assert not session.blocked and issue() is None
        record = session.journal.record
        assert record.observed == expected
        assert record.status == "unconfirmed"
        assert record.resolution == ("manual" if key == "eco_level" else "passive")
        assert session.attempted == session.confirmed == 0


@pytest.mark.parametrize("requested,previous", [(COOLER, COMFORT), (COMFORT, COOLER)])
@pytest.mark.parametrize("split", [1, -1], ids=["first-byte", "last-byte"])
async def test_restart_split_target_reply_vetoes_prior_cycles(
    hass, monkeypatch, tmp_path, requested, previous, split
):
    async with restart(
        hass, monkeypatch, tmp_path, "target", requested.target, previous.target
    ) as (session, feed, issue, _):
        original = session.journal.record
        # The fourth trigger would settle the requested 0227 value. The same
        # read already contains the start of a contrary direct 0194 reply.
        direct = reply(0x194, previous.target)
        feed(*(cycle(requested) * 3), TRIGGER + direct[:split])
        await hass.async_block_till_done()
        assert session.blocked and session.journal.record == original

        # The direct reply vetoes the old evidence but cannot resolve alone.
        following = cycle(previous)
        feed(direct[split:], *following[1:], *(following * 3))
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        assert session.journal.record == original
        feed(TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked and issue() is None
        assert session.attempted == session.confirmed == 0
        reopened = BdeJournal()
        await reopened.open(hass, session.entry)
        assert reopened.record == replace(
            original, resolution="passive", observed=previous.target
        )


@pytest.mark.parametrize("moved", [True, False])
async def test_no_resolution_on_another_endpoint_or_programme(
    hass, monkeypatch, tmp_path, moved
):
    async with restart(
        hass, monkeypatch, tmp_path, "target", 20.5, 21.0, moved=moved
    ) as (session, feed, issue, _):
        feed(*(cycle(COOLER if moved else ECO3) * 4))
        await hass.async_block_till_done()
        assert session.blocked
        assert command_state(hass) == (
            ("binding_error", None) if moved else ("unconfirmed", "target")
        )
        assert issue().translation_key == (
            "bde_control_binding" if moved else "bde_control_waiting"
        )


@pytest.mark.parametrize("contrary", [1, 3, 4])
async def test_eco_repair_rejects_an_inconsistent_panel_reply(
    hass, monkeypatch, tmp_path, contrary
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        operation = session.journal.record.operation_id
        # The recovery parser sees stable demand. Feed an independent panel
        # observation to the telemetry decoder to isolate the extra guard.
        feed(*(cycle(ECO2) * 3), TRIGGER)

        def telemetry(raw):
            with monkeypatch.context() as patch:
                patch.setattr(session, "feed", Mock())
                session.runtime._capture_data(raw, clock.now)
            session.runtime.decoder.feed(raw)

        telemetry(b"".join(cycle(ECO2)) + reply(0x196, contrary))
        with pytest.raises(HomeAssistantError) as error:
            await session.reconcile_eco(operation, 2)
        assert error.value.translation_key == "bde_control_mismatch"
        assert session.blocked and issue() is not None
        clock.now += 0.1
        telemetry(reply(0x196, 2))
        await session.reconcile_eco(operation, 2)
        assert not session.blocked and issue() is None
        assert session.diagnostics()["status"] == "unconfirmed"


async def test_admin_can_verify_stored_eco_selection_only_with_live_evidence(
    hass, monkeypatch, tmp_path, hass_admin_user, hass_read_only_user
):
    async with restart(hass, monkeypatch, tmp_path, "eco_level", 2, 3) as (
        session,
        feed,
        issue,
        clock,
    ):
        assert issue().translation_key == "bde_control_eco_level"
        operation_id = issue().translation_placeholders["operation_id"]
        assert operation_id == session.journal.record.operation_id

        admin = Context(user_id=hass_admin_user.id)

        async def verify(level="2", op=operation_id, context=admin):
            await hass.services.async_call(
                DOMAIN,
                "reconcile_bde_eco_level",
                {
                    "config_entry_id": session.entry.entry_id,
                    "operation_id": op,
                    "fixed_level": level,
                },
                blocking=True,
                context=context,
            )

        with pytest.raises(HomeAssistantError):
            await verify()
        feed(*(cycle(ECO2) * 3), TRIGGER)
        assert session.blocked
        with pytest.raises(Unauthorized):
            await verify(context=Context(user_id=hass_read_only_user.id))
        with pytest.raises(Unauthorized):
            await verify(context=Context())
        with pytest.raises(HomeAssistantError):
            await verify("3")
        with pytest.raises(HomeAssistantError):
            await verify(op="0" * 32)
        clock.now += 1.6
        with pytest.raises(HomeAssistantError):
            await verify()
        assert session.blocked
        session.disconnect()
        feed(*(cycle(ECO2) * 3), TRIGGER)
        await verify()
        assert not session.blocked and issue() is None
        assert session.diagnostics()["resolution"] == "manual"
        assert session.diagnostics()["status"] == "unconfirmed"
        with pytest.raises(HomeAssistantError):
            await verify()


def test_bundled_ha_reception_can_resolve_but_never_qualify_a_slot():
    recovery = BdeRecovery()
    gate = bde_window.BdeWindow()
    frames = cycle(BOOST) * 3 + [TRIGGER]
    for i in range(0, len(frames), 15):
        data = b"".join(frames[i : i + 15])
        sample = recovery.feed(data, 100 + i * 0.05)
        if i == 0:
            gate.feed(data, 100)
            assert not gate.ready
        if i == 15:
            with pytest.raises(ValueError, match="discontinuity"):
                gate.feed(data, 100.75)
            assert not gate.ready
    assert sample and sample.boost and sample.level == 4


def test_audit_replays_exports_individually_without_lending_evidence(tmp_path):
    import json
    from datetime import UTC, datetime

    from tools.audit_bde_recovery import audit

    rows = [
        {
            "hex": raw.hex(),
            "received_utc": datetime.fromtimestamp(100 + i * 0.05, UTC).isoformat(),
        }
        for i, raw in enumerate(cycle(COMFORT) * 3 + [TRIGGER])
    ]
    paths = []
    for i, chunks in enumerate((rows, rows[:175], rows[175:], [])):
        path = tmp_path / f"{i}.json"
        path.write_text(
            json.dumps(
                {"data": {"event_capture": {"passive_capture": {"chunks": chunks}}}}
            )
        )
        paths.append(path)
    assert audit(paths) == {
        "captures": 3,
        "empty": 1,
        "stable": 1,
        "with_stored_eco_sequence": 0,
        "median_seconds_to_stable": 14.7,
        "with_timing_candidate": 0,
        "longest_possible_isolated_run": 295,
        "required_isolated_run": 6,
        "too_short_even_before_timing_checks": 0,
        "largest_bundle_frames": 0,
        "complete_bundles": 0,
        "frames_in_complete_bundles": 0,
        "gaps_over_350ms": 0,
        "bundles_after_gap": 0,
        "isolated_triggers": 8,
        "bundled_triggers": 0,
        "bundled_triggers_after_gap": 0,
    }
    bundled = [rows[0], {**rows[98], "hex": b"".join(cycle(COMFORT)).hex()}]
    paths[0].write_text(
        json.dumps(
            {"data": {"event_capture": {"passive_capture": {"chunks": bundled}}}}
        )
    )
    result = audit(paths[:1])
    assert result["largest_bundle_frames"] == result["frames_in_complete_bundles"] == 98
    assert result["isolated_triggers"] == result["bundled_triggers_after_gap"] == 1
    assert result["with_timing_candidate"] == 0
    assert not any(key.startswith("processing") for key in result)


@pytest.mark.parametrize(
    ("index", "shift_us", "expected"),
    [
        (391, 6000, 1),  # 02D9 request to reply: 14 ms
        (391, 6001, 0),
        (391, -4000, 1),  # 24 ms
        (391, -4001, 0),
        (295, -8000, 1),  # 02D9 reply to 02DF: 72 ms
        (295, -8001, 0),
        (295, 15000, 1),  # 95 ms
        (295, 15001, 0),
    ],
)
def test_audit_preserves_panel_boundaries_at_modern_utc(index, shift_us, expected):
    from datetime import UTC, datetime, timedelta

    from tools.audit_bde_recovery import replay

    # Keep microsecond precision across a day change. The same intervals
    # rounded via Unix float seconds can flip the decision at either limit.
    start = datetime(2026, 12, 25, 23, 59, 50, 5, tzinfo=UTC)
    chunks = []
    for i, raw in enumerate(cycle(COMFORT) * 4 + [TRIGGER]):
        us = i // 2 * 100_000 + i % 2 * 80_000
        stamp = start + timedelta(microseconds=us + (shift_us if i == index else 0))
        chunks.append({"received_utc": stamp.isoformat(), "hex": raw.hex()})
    first, timing = replay(chunks)
    assert timing.candidates == expected
    assert first == 14.7


@pytest.mark.parametrize(("gap_us", "expected"), [(350_000, 0), (350_001, 1)])
def test_audit_preserves_exact_gap_across_offsets(gap_us, expected):
    from tools.audit_bde_recovery import replay

    _, timing = replay(
        [
            {"received_utc": "2026-12-26T01:00:00.000001+01:00", "hex": TRIGGER.hex()},
            {
                "received_utc": f"2026-12-26T00:00:00.{gap_us + 1}Z",
                "hex": cycle(COMFORT)[1].hex(),
            },
        ]
    )
    assert timing.rejections == timing.gaps == expected
