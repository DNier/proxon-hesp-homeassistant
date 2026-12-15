"""T300 requests never start around the full wall-clock minute."""

from datetime import UTC, datetime

import pytest

from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_minute_guard import minute_edge_delay
from tests.test_t300_reference import EXPECTED, reference  # noqa: F401


def at(second: int, microsecond: int = 0) -> datetime:
    return datetime(2026, 12, 10, 12, 0, second, microsecond, tzinfo=UTC)


@pytest.mark.parametrize(
    "now,delay",
    [
        (at(30), 0.0),
        (at(56, 999_999), 0.0),
        (at(57), 6.0),
        (at(58, 500_000), 4.5),
        (at(59, 900_000), 3.1),
        (at(0), 3.0),
        (at(2, 500_000), 0.5),
        (at(3), 0.0),
    ],
)
def test_delay_moves_a_request_past_second_three(now, delay):
    assert minute_edge_delay(now) == pytest.approx(delay)


async def test_reads_wait_for_the_guard_and_report_it(reference, monkeypatch):  # noqa: F811
    _, owner, unit = reference
    clock = iter([at(58, 500_000)])
    monkeypatch.setattr(t300, "_utcnow", lambda: next(clock, at(10)))
    slept = []

    async def sleep(delay):
        slept.append((delay, len(unit.calls)))

    monkeypatch.setattr(t300, "_guard_sleep", sleep)
    await owner.async_refresh()
    assert owner.last_update_success
    assert slept == [(pytest.approx(4.5), 0)]
    assert unit.calls == [(4, 81, 1), *EXPECTED]
    guard = owner.read_diagnostics["minute_edge_guard"]
    assert guard["waits"] == 1
    assert guard["wait_seconds_total"] == 4.5
    assert (guard["no_request_start_from_second"], guard["until_second"]) == (57, 3)


async def test_unload_during_the_wait_sends_nothing(reference, monkeypatch, caplog):  # noqa: F811
    _, owner, unit = reference
    monkeypatch.setattr(t300, "_utcnow", lambda: at(0))

    async def sleep(_delay):
        owner.closing = True

    monkeypatch.setattr(t300, "_guard_sleep", sleep)
    await owner.async_refresh()
    assert not owner.last_update_success
    assert unit.calls == []
    # No request left the host, so the refusal neither counts nor latches.
    diag = owner.read_diagnostics["reference"]
    assert not diag["stopped"]
    assert diag["stop_rule"]["failed_cycles_total"] == 0

    assert "Error fetching T300 data" not in caplog.text
