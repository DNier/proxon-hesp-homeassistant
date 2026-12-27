"""A short wall-clock adjustment can be hidden between successive D06 replies."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_clock_return import ClockReturn
from custom_components.proxon_hesp.t300_commands import CommandRejected
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_pair import BASE, READ, sample, words
from tests.test_t300_clock_return import gap, receipt


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
@pytest.mark.parametrize(
    ("wall", "expected"),
    [
        # The second dispatch is 1.4 seconds ahead of monotonic time. By
        # receipt only 0.9 seconds remain, so comparing replies alone misses it.
        ((0, 0.1, 7.4, 7.5), "inconsistent_samples"),
        # Both delays are small separately but together exceed the limit.
        ((0, 0.8, 7.4, 8.0), "inconsistent_samples"),
        # Neither reply differs from its predecessor by over a second.
        # The first receipt and next dispatch move in opposite directions.
        ((0, 0.7, 5.4, 6.6), "inconsistent_samples"),
        ((0, 0.1, 7.0, 7.6), "device_behind"),
    ],
)
async def test_manual_pair_checks_dispatch_and_receipt(
    monkeypatch, calendar_entry, wall, expected
):
    entry, calls, _, clock, _ = calendar_entry
    runtime = entry.runtime_data
    calls.clear()
    clock[:] = words(BASE, -3)
    sent, received, sent_again, received_again = wall
    timestamps = iter((0, 0.1, 6, 6.6))
    # Each call observes host time for the minute guard, dispatch and response.
    instants = iter((sent, sent, received, sent_again, sent_again, received_again))
    monkeypatch.setattr(t300, "_snapshot_time", lambda: next(timestamps))
    monkeypatch.setattr(
        t300, "_utcnow", lambda: BASE + timedelta(seconds=next(instants))
    )
    first = await runtime.async_read_clock()
    assert first["comparison_pair"]["status"] == "first_observation"
    second = await runtime.async_read_clock()
    assert second["comparison_pair"]["status"] == expected
    assert (
        runtime.read_diagnostics["reference"]["last_manual_clock_pair"]["status"]
        == expected
    )
    assert second["device_minus_ha_minutes"] == -3
    assert calls == [READ, READ]


@pytest.mark.parametrize(
    ("delay", "expected"),
    [
        (0.75, "ha_time_discontinuity"),
        (-0.75, "ha_time_discontinuity"),
        (0.5, "device_behind"),
    ],
)
def test_gap_checks_total_host_shift_after_return(delay, expected):
    history = ClockReturn(t300.POLL_INTERVAL)
    history.returned(gap(), 1)
    history.poll(receipt(6, 31, delay), 1)
    history.observe(sample(36, jump=2 * delay))
    history.observe(sample(42, jump=2 * delay))
    report = history.snapshot()
    assert report["status"] == expected
    if expected == "ha_time_discontinuity":
        assert report["first_check_utc"] is None
        assert report["second_check_utc"] is None


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
@pytest.mark.parametrize("conflict", ["before_gap", "first_poll", "second_poll", None])
async def test_recovery_before_first_ever_d06(calendar_entry, monkeypatch, conflict):
    entry, calls, values, clock, mode = calendar_entry
    runtime = entry.runtime_data
    stamp = 0

    class Wall(datetime):
        @classmethod
        def now(cls, tz):
            assert tz == UTC
            return BASE + timedelta(seconds=stamp)

    monkeypatch.setattr(t300, "datetime", Wall)
    monkeypatch.setattr(t300, "_utcnow", lambda: Wall.now(UTC))
    monkeypatch.setattr(t300, "_snapshot_time", lambda: stamp)
    monkeypatch.setattr(
        t300, "time", SimpleNamespace(monotonic_ns=lambda: round(stamp * 1e9))
    )
    monkeypatch.setattr(runtime._read_recovery, "_clock", lambda: stamp)

    def report():
        return runtime.read_diagnostics["reference"]["clock_after_read_gap"]

    async def preflight(software):
        values[4, 81] = software
        values[3, 39] = 0
        refusal = (
            "unsupported_t300_firmware"
            if software == 37
            else "t300_modbus_write_not_enabled"
        )
        with pytest.raises(CommandRejected, match=refusal):
            await runtime.async_set_legionella(False)
        reads = [(4, 81, 1)]
        if software == 38:
            reads.append((3, 39, 1))
        assert calls == reads
        calls.clear()

    async def poll():
        await runtime.async_refresh()
        assert calls == list(REFERENCE_RANGES)
        calls.clear()

    calls.clear()
    await poll()
    if conflict == "before_gap":
        await preflight(37)
    stamp = 30
    mode[0] = "partial"
    await poll()
    mode[0] = None
    stamp = 5400
    await poll()
    if conflict == "first_poll":
        await preflight(37)
    stamp += 31
    await poll()
    if conflict == "second_poll":
        await preflight(37)
    await preflight(38)

    stamp += 1
    clock[:] = words(Wall.now(UTC), -3)
    await runtime.async_read_clock()
    stamp += 5
    later = await runtime.async_read_clock()
    assert calls == [READ, READ]
    assert later["comparison_pair"]["status"] == "device_behind"
    if conflict:
        assert report()["status"] == "firmware_changed"
        assert report()["first_check_utc"] is None
    else:
        assert report()["status"] == "device_behind"
        assert report()["first_check_utc"] is not None
