"""Only fresh, explicit D06 readings after a sustained return can form a pair."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_clock_return import ClockReturn, GapTimeline
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_auto_clock_sync import BERLIN_FALL, BERLIN_SPRING
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_action import restore_pending_clock
from tests.test_t300_clock_pair import BASE, READ, sample, words


def receipt(number, seconds, jump=0):
    return {
        "poll_id": number,
        "request_end_utc": (BASE + timedelta(seconds=seconds + jump)).isoformat(),
        "request_end_monotonic_ns": round(seconds * 1e9),
    }


def gap(seconds=300, jump=0):
    return {
        "before": receipt(1, -seconds, jump),
        "after": receipt(5, 0),
        "sample_interval_ns": round(seconds * 1e9),
        "failed_cycles": 3,
    }


@pytest.fixture
def history():
    return ClockReturn(t300.POLL_INTERVAL)


def test_no_gap_on_start_or_short_failure(history):
    history.poll(receipt(1, 0), 1)
    history.poll(receipt(2, 600), 1)
    history.returned({**gap(), "before": None, "sample_interval_ns": None}, 1)
    history.returned(gap(299.999), 1)
    assert history.snapshot() is None
    longer = ClockReturn(timedelta(seconds=120))
    longer.returned(gap(359), 1)
    assert longer.snapshot() is None


@pytest.mark.parametrize(
    ("generation", "jump", "expected"),
    [(None, 0, "unknown_connection"), (1, 3, "ha_time_discontinuity")],
)
def test_unreliable_gap(history, generation, jump, expected):
    history.returned(gap(jump=jump), generation)
    history.poll(receipt(6, 31), 1)
    assert history.snapshot()["status"] == expected


@pytest.mark.parametrize(
    ("next_poll", "generation", "expected"),
    [
        (receipt(6, 30), 2, "connection_changed"),
        (receipt(6, 31, 5), 1, "ha_time_discontinuity"),
        (receipt(6, 60), 1, "previous_poll_too_old"),
        (receipt(6, -1), 1, "ha_time_discontinuity"),
    ],
)
def test_no_comparison_after_unstable_return(history, next_poll, generation, expected):
    history.returned(gap(), 1)
    history.poll(next_poll, generation)
    history.poll(receipt(7, 62), 1)
    history.observe(sample(64))
    history.observe(sample(70))
    assert history.snapshot()["status"] == expected
    assert history.snapshot()["second_poll_id"] is None


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (sample(42), "device_behind"),
        (sample(42, 3), "inconsistent_samples"),
        (sample(42, generation=2), "connection_changed"),
        (sample(92), "previous_poll_too_old"),
        (sample(43, jump=2), "ha_time_discontinuity"),
        (sample(38), "too_close"),
        (sample(72), "previous_too_old"),
    ],
)
def test_comparison_cannot_include_old_samples(history, second, expected):
    history.returned(gap(), 1)
    history.poll(receipt(6, 29.99), 1)
    history.observe(sample(30))
    assert history.snapshot()["status"] == "awaiting_second_poll"
    history.poll(receipt(7, 31), 1)
    assert history.snapshot()["status"] == "awaiting_clock_pair"
    history.observe(sample(36))
    assert history.snapshot()["status"] == "first_observation"
    history.observe(second)
    report = history.snapshot()
    assert report["status"] == expected
    assert report["second_poll_id"] == 7
    assert report["first_check_utc"] == (BASE + timedelta(seconds=36)).isoformat()
    history.observe(sample(96))
    history.stop("poll_failed")
    assert history.snapshot() == report
    history.returned(gap(350), 2)
    assert history.snapshot()["first_check_utc"] is None


def test_late_manual_comparison_cannot_fill_a_missing_pair(history):
    history.returned(gap(), 1)
    for n in range(1, 4):
        history.poll(receipt(5 + n, 31 * n), 1)
    history.observe(sample(94))
    history.observe(sample(100))
    assert history.snapshot()["status"] == "clock_pair_missing"
    assert history.snapshot()["first_check_utc"] is None


def test_time_jump_at_first_failure_is_not_erased_by_recovery(history):
    failure = {
        "observed_utc": (BASE - timedelta(seconds=268)).isoformat(),
        "observed_monotonic_ns": -270 * 10**9,
    }
    history.returned({**gap(), "first_failure": failure}, 1)
    assert history.snapshot()["status"] == "ha_time_discontinuity"


@pytest.mark.parametrize(
    ("failure_at", "jump", "expected"),
    [
        (-210, 2, "ha_time_discontinuity"),
        (-90, 2, "ha_time_discontinuity"),
        (-90, 0, "device_behind"),
    ],
)
def test_failed_reopen_without_blocks_counts_until_recovery(
    history, failure_at, jump, expected
):
    outage = gap()
    timeline = GapTimeline(outage["before"])
    for stamp in (-270, -210, -90):
        offset = jump if stamp == failure_at else 0
        timeline.failed(
            {
                "observed_utc": (BASE + timedelta(seconds=stamp + offset)).isoformat(),
                "observed_monotonic_ns": stamp * 10**9,
            }
        )
    history.returned(outage, 1, timeline=timeline)
    history.poll(receipt(6, 31), 1)
    history.observe(sample(36))
    history.observe(sample(42))
    assert history.snapshot()["status"] == expected


@pytest.mark.parametrize("poll", [1, 2, 3])
def test_temporary_jump_at_final_block_start_cannot_disappear(history, poll):
    def cycle(index):
        end = 31 * (index - 1)
        start = receipt(4 + index, end - 3, 1.5 if index == poll else 0)
        return [
            {
                **receipt(4 + index, end),
                "request_start_utc": start["request_end_utc"],
                "request_start_monotonic_ns": start["request_end_monotonic_ns"],
            }
        ]

    history.returned(gap(), 1, blocks=cycle(1))
    history.poll(cycle(2), 1)
    history.observe(sample(56))
    history.poll(cycle(3), 1)
    history.observe(sample(66))
    assert history.snapshot()["status"] == "ha_time_discontinuity"
    assert history.snapshot()["second_check_utc"] is None


def test_first_d06_cannot_predate_the_second_poll_even_with_small_drift(history):
    history.returned(gap(), 1)
    history.poll(receipt(6, 31), 1)
    history.observe(sample(31.1, jump=-0.7))
    history.observe(sample(37, jump=-0.7))
    assert history.snapshot()["status"] == "ha_time_discontinuity"
    assert history.snapshot()["first_check_utc"] is None


@pytest.mark.parametrize(("stamp", "jump"), [(35.1, -0.5), (34.9, 0.5)])
def test_poll_must_follow_the_last_d06_in_both_time_bases(history, stamp, jump):
    history.returned(gap(), 1)
    history.poll(receipt(6, 31), 1)
    history.observe(sample(35))
    history.poll(receipt(7, stamp, jump), 1)
    history.observe(sample(41))
    assert history.snapshot()["status"] == "ha_time_discontinuity"
    assert history.snapshot()["second_check_utc"] is None


def test_intermediate_block_is_not_a_fresh_poll(history):
    history.returned(gap(), 1)
    history.poll([receipt(6, 59), receipt(6, 60)], 1)
    assert history.snapshot()["status"] == "previous_poll_too_old"
    assert history.snapshot()["second_poll_id"] is None


def _gap_clock(monkeypatch, runtime, now, *, start=BASE, jump_at=None, calls=None):
    class Wall(datetime):
        @classmethod
        def now(cls, tz):
            assert tz == UTC
            stamp = now()
            # A temporary adjustment during an intermediate block disappears
            # before I59/I60. The full poll still succeeds in either profile.
            if stamp == jump_at and calls and calls[-1] == REFERENCE_RANGES[3]:
                return start + timedelta(seconds=stamp + 2)
            return start + timedelta(seconds=stamp)

    monkeypatch.setattr(t300, "datetime", Wall)
    monkeypatch.setattr(t300, "_utcnow", lambda: Wall.now(UTC))
    monkeypatch.setattr(t300, "_snapshot_time", now)
    monkeypatch.setattr(
        t300, "time", SimpleNamespace(monotonic_ns=lambda: round(now() * 1e9))
    )
    monkeypatch.setattr(runtime._read_recovery, "_clock", now)
    return Wall


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
@pytest.mark.parametrize("jump_at", [None, 600])
async def test_failed_block_drift_survives_history_rotation_but_not_next_gap(
    monkeypatch, calendar_entry, jump_at
):
    entry, calls, _, _, mode = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    stamp = 0
    _gap_clock(monkeypatch, runtime, lambda: stamp, jump_at=jump_at, calls=calls)
    await runtime.async_refresh()
    mode[0] = "partial"
    for failure_at in range(300, 3600, 300):
        stamp = failure_at
        await runtime.async_refresh()
        assert not runtime.last_update_success
    recent = runtime.read_diagnostics["reference"]["stop_rule"]["recent_cycle_failures"]
    assert len(recent) == 8
    assert recent[0]["consecutive"] == 4
    mode[0] = None
    stamp = 3600
    await runtime.async_refresh()
    assert runtime.last_update_success
    report = runtime.read_diagnostics["reference"]["clock_after_read_gap"]
    assert report["failed_polls"] == 11
    assert report["status"] == (
        "ha_time_discontinuity" if jump_at else "awaiting_second_poll"
    )
    stamp = 3630
    mode[0] = "partial"
    await runtime.async_refresh()
    stamp = 3900
    mode[0] = None
    await runtime.async_refresh()
    stamp = 3931
    await runtime.async_refresh()
    report = runtime.read_diagnostics["reference"]["clock_after_read_gap"]
    assert report["failed_polls"] == 1
    assert report["status"] == "awaiting_clock_pair"
    assert calls == list(REFERENCE_RANGES) * 16


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
@pytest.mark.parametrize(
    ("due", "offset", "direction", "expected"),
    [
        (BERLIN_SPRING, -60, "device_behind", "matches_expected_shift"),
        (BERLIN_FALL, 60, "device_ahead", "matches_expected_shift"),
        (BERLIN_FALL, -60, "device_behind", "unexpected_dst_offset"),
        (BERLIN_SPRING, 0, "already_current", "already_current"),
    ],
)
async def test_recovery_and_time_change_share_one_observed_pair(
    hass, monkeypatch, calendar_entry, due, offset, direction, expected
):
    entry, calls, _, clock, mode = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    stamp = 0
    # Two stable polls after a 90-minute interruption. Both D06 replies
    # then arrive during the local 04:15 comparison minute.
    _gap_clock(monkeypatch, runtime, lambda: stamp, start=due - timedelta(seconds=5422))
    for t, failure in ((0, None), (30, "partial"), (5400, None), (5430, None)):
        stamp, mode[0] = t, failure
        await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES) * 4
    calls.clear()

    def report():
        return runtime.read_diagnostics["reference"]["clock_after_read_gap"]

    async def read():
        clock[:] = words(t300._utcnow(), offset)
        response = await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )
        return response["comparison_pair"]

    assert report()["status"] == "awaiting_clock_pair"
    stamp = 5432
    await read()
    assert report()["status"] == "first_observation"
    assert "time_change" not in report()
    stamp += 6
    pair = await read()
    assert calls == [READ, READ]
    saved = report()
    assert saved["status"] == pair["status"] == direction
    assert saved["first_check_utc"] == pair["previous_at_utc"]
    assert saved["second_check_utc"] == pair["current_at_utc"]
    assert (
        saved["time_change"]
        == pair["time_change"]
        == {
            "expected_change_minutes": 60 if due == BERLIN_SPRING else -60,
            "status": expected,
        }
    )
    # Later ordinary comparisons replace the manual diagnostic, but must
    # never rewrite the evaluation of this particular return.
    report()["time_change"].clear()
    pair["time_change"].clear()
    stamp += 60
    assert "time_change" not in await read()
    assert report() == saved
    assert saved["time_change"]["status"] == expected
    assert calls == [READ] * 3


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
@pytest.mark.parametrize(
    "outcome",
    ["earlier", "later", "current", "failed", "invalid", "jump_first", "jump_second"],
)
async def test_manual_pair_after_connection_loss(
    hass, monkeypatch, calendar_entry, outcome
):
    entry, calls, _, clock, mode = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    stamp = 0
    jump_at = {"jump_first": 5400, "jump_second": 5431}.get(outcome)
    Wall = _gap_clock(monkeypatch, runtime, lambda: stamp, jump_at=jump_at, calls=calls)

    def report():
        return runtime.read_diagnostics["reference"]["clock_after_read_gap"]

    async def read():
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )

    await runtime.async_refresh()
    assert report() is None
    stamp = 30
    mode[0] = "partial"
    await runtime.async_refresh()
    assert not runtime.last_update_success
    assert report() is None
    mode[0] = None
    stamp = 5400
    await runtime.async_refresh()
    assert runtime.last_update_success
    assert report()["gap_seconds"] == 5400
    assert calls == [*REFERENCE_RANGES] * 3
    if outcome == "jump_first":
        assert report()["status"] == "ha_time_discontinuity"
        return
    assert report()["status"] == "awaiting_second_poll"

    # A legitimate manual comparison before the second poll only belongs to
    # the usual manual diagnostics, never the gap observation.
    delta = {"earlier": -3, "later": 3, "current": 0}.get(outcome, -3)
    stamp += 24
    clock[:] = words(Wall.now(UTC), delta)
    await read()
    assert report()["first_check_utc"] is None
    stamp += 7
    await runtime.async_refresh()
    assert calls == [*REFERENCE_RANGES] * 3 + [READ, *REFERENCE_RANGES]
    if outcome == "jump_second":
        assert runtime.last_update_success
        assert report()["status"] == "ha_time_discontinuity"
        assert report()["second_poll_id"] is None
        return
    assert report()["status"] == "awaiting_clock_pair"
    calls.clear()
    stamp += 1
    assert (await read())["comparison_pair"]["status"] != "first_observation"
    assert report()["status"] == "first_observation"
    stamp += 5
    if outcome == "failed":
        mode[0] = "partial"
        await runtime.async_refresh()
        assert report()["status"] == "poll_failed"
        assert calls == [READ, *REFERENCE_RANGES]
    elif outcome == "invalid":
        clock[2] = 9
        with pytest.raises(ValueError, match="invalid_clock_weekday"):
            await runtime.async_read_clock()
        assert report()["status"] == "invalid_clock_weekday"
        assert calls == [READ, READ]
    else:
        await read()
        expected = {
            "earlier": "device_behind",
            "later": "device_ahead",
            "current": "already_current",
        }
        assert report()["status"] == expected[outcome]
        assert report()["second_check_utc"] == Wall.now(UTC).isoformat()
        report().clear()
        assert report()["failed_polls"] == 1
        assert calls == [READ, READ]
    assert all(call[0] != 6 for call in calls)


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
@pytest.mark.parametrize(
    ("calendar_entry", "due", "offset", "fault", "expected", "reads"),
    [
        ({c.CONF_T300_CLOCK_AFTER_GAP: True}, BASE, -3, None, "device_behind", 2),
        ({c.CONF_T300_CLOCK_AFTER_GAP: True}, BASE, -1, None, "minute_boundary", 2),
        (
            {c.CONF_T300_CLOCK_DST: True},
            BERLIN_FALL,
            60,
            None,
            "matches_expected_shift",
            2,
        ),
        (
            dict.fromkeys(c.T300_CLOCK_CHECKS, True),
            BERLIN_SPRING,
            -60,
            None,
            "matches_expected_shift",
            2,
        ),
        (
            {c.CONF_T300_CLOCK_DST: True},
            BERLIN_SPRING,
            60,
            None,
            "unexpected_dst_offset",
            2,
        ),
        (
            {c.CONF_T300_CLOCK_AFTER_GAP: True},
            BASE,
            -3,
            "clock_timeout",
            "read_failed",
            1,
        ),
        (
            {c.CONF_T300_CLOCK_AFTER_GAP: True},
            BASE,
            -3,
            "conflict",
            "inconsistent_samples",
            2,
        ),
        ({c.CONF_T300_CLOCK_AFTER_GAP: True}, BASE, -3, "firmware", "read_failed", 1),
        ({c.CONF_T300_CLOCK_DST: True}, BASE, -3, None, None, 0),
    ],
    indirect=["calendar_entry"],
)
async def test_opt_in_comparison_never_writes_or_retries(
    hass, monkeypatch, calendar_entry, due, offset, fault, expected, reads
):
    entry, calls, _, clock, mode = calendar_entry
    runtime = entry.runtime_data
    stamp = 0
    start = due - timedelta(seconds=322)
    _gap_clock(monkeypatch, runtime, lambda: stamp, start=start)

    async def delay(seconds):
        nonlocal stamp
        stamp += seconds
        if fault == "conflict":
            clock[:] = words(t300._utcnow(), 3)
        if fault == "firmware":
            runtime.unit._clock_firmware_epoch = object()

    monkeypatch.setattr(t300, "_guard_sleep", delay)
    clock[:] = words(t300._utcnow(), 0)
    await runtime.async_read_clock()
    manual = runtime.read_diagnostics["reference"]["last_manual_clock_reply"]
    saved = runtime.last_clock_comparison
    calls.clear()
    gap = entry.options.get(c.CONF_T300_CLOCK_AFTER_GAP)
    polls = [(0, None), (30, "partial"), (300, None)] if gap else [(300, None)]
    for when, mode[0] in polls:
        stamp = when
        await runtime.async_refresh()
        await hass.async_block_till_done()
        assert READ not in calls
    stamp = 330
    mode[0] = fault
    clock[:] = words(t300._utcnow(), offset)
    await runtime.async_refresh()
    await hass.async_block_till_done()
    ref = runtime.read_diagnostics["reference"]
    assert calls.count(READ) == reads
    assert ref["last_manual_clock_reply"] == manual
    assert ref["last_manual_clock_status"] == "same_minute"
    if expected is not None:
        assert runtime.last_clock_status == expected
        assert ref["last_automatic_clock_check"]["status"] == expected
    if fault or not reads:
        assert runtime.last_clock_comparison == saved
    else:
        assert runtime.last_clock_comparison["clock_difference_at_check"] == offset
    stamp = 360
    mode[0] = None
    await runtime.async_refresh()
    await hass.async_block_till_done()
    assert calls.count(READ) == reads
    assert all(fn in (3, 4) for fn, _, _ in calls)


@pytest.mark.parametrize(
    "calendar_entry", [{c.CONF_T300_CLOCK_DST: True}], indirect=True
)
@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
async def test_pending_clock_survives_automatic_dst_check(
    hass, monkeypatch, calendar_entry
):
    pending = await restore_pending_clock(hass, calendar_entry)
    entry, calls, _, _, _ = calendar_entry
    runtime = entry.runtime_data
    guard = runtime.reference_guard
    before = guard._path.read_bytes()
    calls.clear()
    stamp = 0
    _gap_clock(
        monkeypatch, runtime, lambda: stamp, start=BERLIN_SPRING - timedelta(seconds=22)
    )
    await runtime.async_refresh()
    stamp = 30
    await runtime.async_refresh()
    await hass.async_block_till_done()
    assert (
        runtime.read_diagnostics["reference"]["last_automatic_clock_check"]["status"]
        == "read_failed"
    )
    assert calls == list(REFERENCE_RANGES) * 2
    assert guard.pending == pending and guard._path.read_bytes() == before


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
@pytest.mark.parametrize(
    "calendar_entry",
    [dict.fromkeys((*c.T300_CLOCK_CHECKS, c.CONF_T300_CLOCK_AUTO_SYNC), True)],
    indirect=True,
)
@pytest.mark.parametrize(
    ("due", "gap", "offset", "mode_name", "result", "address"),
    [
        (BASE, True, -3, "sync", "verified", 201),
        (BASE, True, -1, "sync", None, None),
        (BASE, True, -3, "ignored_sync", "unconfirmed", 201),
        (BASE, True, -3, "manual", None, None),
        (BASE, True, -3, "changed", "rejected", None),
        (BERLIN_SPRING, False, -60, "hour", "verified", 200),
        (BERLIN_FALL, True, 60, "hour", "verified", 200),
        (BERLIN_SPRING, False, 60, "hour", None, None),
    ],
)
async def test_opt_in_clock_correction(
    hass, monkeypatch, calendar_entry, due, gap, offset, mode_name, result, address
):
    entry, calls, _, clock, mode = calendar_entry
    runtime = entry.runtime_data
    stamp = 0
    _gap_clock(monkeypatch, runtime, lambda: stamp, start=due - timedelta(seconds=322))

    async def delay(seconds):
        nonlocal stamp
        stamp += seconds
        if mode_name == "manual":
            await runtime.async_read_clock()

    if mode_name == "changed":
        preflight = runtime.commands._preflight

        async def change(check):
            await preflight(check)
            clock[1] += 1

        monkeypatch.setattr(runtime.commands, "_preflight", change)
    monkeypatch.setattr(t300, "_guard_sleep", delay)
    polls = [(0, None), (30, "partial"), (300, None)] if gap else [(300, None)]
    for when, mode[0] in polls:
        stamp = when
        await runtime.async_refresh()
        await hass.async_block_till_done()
        assert READ not in calls
    stamp = 330
    clock[:] = words(t300._utcnow(), offset)
    mode[0] = mode_name
    await runtime.async_refresh()
    await hass.async_block_till_done()
    report = runtime.read_diagnostics["reference"]["last_automatic_clock_check"]
    assert report.get("correction", {}).get("status") == result
    if result == "verified":
        assert clock == words(t300._utcnow(), 0)
        assert calls.count(READ) == 6  # pair, two preflight and two readback blocks
    assert (runtime.commands.write_guard.pending is not None) == (
        result == "unconfirmed"
    )
    stamp = 360
    await runtime.async_refresh()
    await hass.async_block_till_done()
    if result == "unconfirmed":
        # A new trigger must not retry or reconcile the earlier attempt.
        pending = runtime.commands.write_guard.pending
        read_count = calls.count(READ)
        for when, mode[0] in [(390, "partial"), (660, None), (690, "sync")]:
            stamp = when
            clock[:] = words(t300._utcnow(), -3)
            await runtime.async_refresh()
            await hass.async_block_till_done()
        assert runtime.commands.write_guard.pending == pending
        assert calls.count(READ) == read_count
    assert [op[1] for op in calls if op[0] in (6, 16)] == ([address] if address else [])
