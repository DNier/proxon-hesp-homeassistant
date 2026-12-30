"""Passive P2 recovery after a panel change. No commands or real connections."""

import hashlib
from dataclasses import replace

import pytest

from custom_components.proxon_hesp import bde_session, coordinator
from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.const import CONF_P2_BINDING
from custom_components.proxon_hesp.hesp import bde_window
from custom_components.proxon_hesp.hesp.bde_recovery import DeliveryRecovery
from tests.test_bde_control_entities import command_state
from tests.test_bde_ha_replay import cycle
from tests.test_bde_recovery import restart
from tests.test_bde_transaction import BOOST, COMFORT, ECO2, ECO3, NEXT, TRIGGER, frame


def rotation(status="1a930090", valves="a7000000", rpm=3300.0, state=COMFORT):
    rows = cycle(replace(state, rpm=rpm))
    # Match the positions of 051C, 020A, 006C and 0208 in the P2 archives.
    rows[31] = rows[64]
    rows[64] = frame("224000", 0x6C, bytes.fromhex(valves))
    rows[66] = frame("224000", 0x208, bytes.fromhex(status))
    return rows


@pytest.fixture(autouse=True)
def fingerprint(monkeypatch):
    # Keep the real integrity checks, substituting only the synthetic headers.
    rows = rotation()
    identity = b"".join(row[:-2] if row[0] == 16 else row[:8] for row in rows)
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(identity).hexdigest())


def observe(packets, *, reference_boost=True):
    observer = DeliveryRecovery()
    results = []
    for i, data in enumerate(packets):
        now = i * 0.05
        if sample := observer.feed(data, now, now, reference_boost=reference_boost):
            results.append(sample)
    return results


@pytest.mark.parametrize(
    ("status", "valves", "running"),
    [
        ("1a930090", "a7000000", True),
        ("1a130090", "a7000000", True),
        ("1a130090", "27000000", True),
        ("1a130090", "47000000", True),
        ("1a130090", "67000000", True),
        ("1a130090", "c7000000", True),
        ("1a130090", "e7000000", True),
        ("1a110080", "27000000", True),
        ("1a120080", "a7000000", False),
        ("1a120080", "e7000000", False),
    ],
)
def test_three_matching_complete_references_only(status, valves, running):
    rows = []
    for rpm in (3200.0, 3300.0, 3400.0):
        rows += rotation(status, valves, rpm if running else 0.0)
    assert not observe(rows)
    assert not observe(rows + [TRIGGER], reference_boost=False)
    (sample,) = observe(rows + [TRIGGER])
    assert sample.context and sample.level == 3 and sample.setting("boost") is False
    for other in ("mode", "target", "eco_level"):
        assert sample.setting(other) is None


@pytest.mark.parametrize(
    ("status", "valves"),
    [
        ("12110092", "27000000"),
        ("12930080", "27000000"),
        ("12930092", "27000000"),
        ("12930092", "a7000000"),
    ],
)
def test_eco_winter_heating_feedback_only_resolves_off_for_bound_boost(status, valves):
    rows = rotation(status, valves, state=ECO2)
    (sample,) = observe(rows * 3 + [TRIGGER])
    assert sample.context and sample.level == 2
    assert sample.setting("boost", reference_boost=True) is False
    assert sample.setting("boost") is None
    for other in ("mode", "target", "eco_level"):
        assert sample.setting(other) is None
    assert not observe(rows * 3 + [TRIGGER], reference_boost=False)
    assert not observe(rows * 2 + rotation(status, valves, 0, ECO2) + [TRIGGER])
    assert not observe(rows * 2 + rotation(status, valves, state=ECO3) + [TRIGGER])


@pytest.mark.parametrize("word", ["1a130092", "1a930082"])
def test_eco_winter_level_three_requires_exact_word_and_uninterrupted_mode(word):
    rows = rotation(word, "27000000", state=ECO3)
    (sample,) = observe(rows * 3 + [TRIGGER])
    assert sample.context and sample.level == 3
    assert sample.setting("boost", reference_boost=True) is False
    assert sample.setting("target") is None
    assert not observe(rows * 3 + [TRIGGER], reference_boost=False)
    for other in (ECO2, COMFORT, BOOST):
        assert not observe(rotation(word, state=other) * 3 + [TRIGGER])
    assert not observe(rows * 2 + rotation("1a930092", state=ECO3) + [TRIGGER])


@pytest.mark.parametrize(
    "rows",
    [
        rotation(rpm=0.0),
        rotation(rpm=-1),
        rotation(rpm=10001),
        rotation(rpm=float("nan")),
        rotation(rpm=float("inf")),
        rotation(valves="27000000"),  # Post-defrost continuity alone is insufficient.
        rotation(status="1a120080", rpm=100),
        rotation(status="1a110080", valves="27000000", rpm=0),
        rotation(status="22930080", valves="27000000", state=BOOST),
        rotation(state=ECO3),
        rotation(state=BOOST),
        rotation(state=replace(COMFORT, level=4)),
        rotation(state=replace(COMFORT, boost=True)),
    ],
)
def test_invalid_or_inferred_reference_cannot_resolve(rows):
    assert not observe(rows * 4 + [TRIGGER])


@pytest.mark.parametrize(
    ("pos", "different"),
    [
        (34, rotation(rpm=0.0)),
        (34, rotation(rpm=float("nan"))),
        (59, rotation(state=ECO3)),
        (64, rotation(valves="27000000")),
        (66, rotation(status="1a130090")),  # Also valid, different context.
        (67, rotation(state=BOOST)),
        (69, rotation(state=replace(COMFORT, level=4))),
    ],
)
def test_split_next_feedback_must_be_checked_before_recovery(pos, different):
    rows = rotation()
    opening = b"".join(rows[:pos]) + different[pos][:-1]
    assert not observe(rows * 3 + [opening, different[pos][-1:]])
    assert not observe(rows * 2 + different + [TRIGGER])
    (sample,) = observe(
        rows * 3 + [b"".join(rows[:pos]) + rows[pos][:-1], rows[pos][-1:]]
    )
    assert sample.setting("boost") is False


def test_delayed_fourth_receive_cannot_refresh_an_older_context():
    rows = rotation() * 3
    observer = DeliveryRecovery()
    for i, raw in enumerate(rows):
        assert observer.feed(raw, i * 0.05, i * 0.05, reference_boost=True) is None
    end = len(rows) * 0.05
    assert observer.feed(TRIGGER + NEXT[:-2], end, end, reference_boost=True) is None
    assert (
        observer.feed(NEXT[-2:-1], end + 1.2, end + 1.2, reference_boost=True) is None
    )
    assert observer.feed(NEXT[-1:], end + 2.2, end + 2.2, reference_boost=True) is None


@pytest.mark.parametrize("requested", [True, False])
async def test_restart_uses_off_and_preserves_outcome(
    hass, monkeypatch, tmp_path, requested
):
    async with restart(
        hass, monkeypatch, tmp_path, "boost", requested, not requested
    ) as (session, feed, issue, clock):
        monkeypatch.setattr(coordinator, "time", bde_session.time)
        rt = session.runtime
        rt.bde_display.reset()
        rt.fan_observation.reset()
        if requested:
            await session.journal.finish(
                "unconfirmed", "cyclic_values", conflict="boost"
            )
        original = session.journal.record
        for raw in rotation() * 3:
            feed(raw)
            rt.decoder.feed(raw)
        assert session.blocked and issue() is not None
        assert rt.fan_comparison() == {
            "status": "matching",
            "requested_level": 3,
            "controller_level": 3,
        }
        feed(TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked and issue() is None
        assert command_state(hass) == ("reconciled", "boost")
        assert session.attempted == session.confirmed == session.sent_bytes == 0
        reopened = BdeJournal()
        await reopened.open(hass, session.entry)
        assert reopened.record == replace(
            original, resolution="passive", observed=False
        )
        assert reopened.record.status == "unconfirmed"


@pytest.mark.parametrize(
    "key, value, previous",
    [("mode", "eco_winter", "comfort"), ("target", 20.5, 21.0), ("eco_level", 2, 3)],
)
async def test_only_independent_mode_reports_can_resolve_other_operations(
    hass, monkeypatch, tmp_path, key, value, previous
):
    async with restart(hass, monkeypatch, tmp_path, key, value, previous) as (
        session,
        feed,
        issue,
        clock,
    ):
        original = session.journal.record
        feed(*(rotation() * 4), TRIGGER)
        await hass.async_block_till_done()
        assert session._recovery.stable(clock.now) is None
        assert session.attempted == session.confirmed == session.sent_bytes == 0
        if key == "mode":
            # 020A independently establishes the current mode, never the old SET.
            assert not session.blocked and issue() is None
            assert command_state(hass) == ("reconciled", key)
            assert session.journal.record == replace(
                original, resolution="passive", observed="comfort"
            )
            assert session.journal.record.status == "unconfirmed"
        else:
            assert session.blocked and issue() is not None


@pytest.mark.parametrize("pin", [None, "bad"])
@pytest.mark.parametrize("rows", [rotation(), rotation("12100080", state=ECO2)])
async def test_context_does_not_span_a_lost_binding(
    hass, monkeypatch, tmp_path, pin, rows
):
    async with restart(hass, monkeypatch, tmp_path, "boost", True, False) as (
        session,
        feed,
        issue,
        _,
    ):
        entry = session.entry
        original = entry.options
        assert CONF_P2_BINDING in original
        feed(*(rows * 2))
        invalid = dict(original)
        if pin is None:
            invalid.pop(CONF_P2_BINDING)
        else:
            invalid[CONF_P2_BINDING] = pin
        # Exercise the interval before the entry listener reapplies options.
        async with session.runtime.config_update_lock:
            hass.config_entries.async_update_entry(entry, options=invalid)
            assert entry.options == invalid
            feed(*(rows * 4))
            hass.config_entries.async_update_entry(entry, options=original)
            feed(*(rows * 2))
        await hass.async_block_till_done()
        assert session.blocked and issue() is not None
        feed(*rows, TRIGGER)
        await hass.async_block_till_done()
        assert not session.blocked and session.journal.record.observed is False
