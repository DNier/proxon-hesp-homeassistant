"""Verify sampled compressor standstill between, not just around, boost edges."""

from copy import deepcopy
from dataclasses import replace

import pytest

from tests import test_bde_ha_boost_transitions as steps
from tests.test_bde_boost_response import receiver, rotation
from tests.test_bde_operation_captures import capture_trial
from tests.test_bde_transaction import BOOST, COMFORT, FILLER
from tools import verify_bde_boost as audit


@pytest.mark.parametrize(
    "rpm", [2350, None, float("nan")], ids=["on", "missing", "invalid"]
)
async def test_compressor_between_confirmed_operations(
    hass, monkeypatch, tmp_path, rpm
):
    async def between(change):
        original = steps.cycle

        def middle(state):
            frames = original(state)
            if rpm is None:
                frames[34] = FILLER
            return frames

        with monkeypatch.context() as patch:
            patch.setattr(steps, "cycle", middle)
            await change.rotation(replace(BOOST, rpm=rpm or 0))
        await change.rotation(BOOST)
        await change.rotation(BOOST)

    trial = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False, between=between
    )
    assert all(
        row["compressor_rpm"] == 0
        for rows in trial[-1]["bde_boost_fan_response"].values()
        for row in rows
    )
    with pytest.raises(audit.Incomplete, match="^compressor$"):
        audit._trial(*trial)
    last = trial[-1]["bde_boost_compressor"]
    assert last["latest_stopped"] is True
    assert last["running"] == (1 if rpm == 2350 else 0)
    assert last["unverified"] == (0 if rpm == 2350 else 1)


async def test_round_counts_must_cover_both_commands(hass, monkeypatch, tmp_path):
    original = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    key = "bde_boost_compressor"
    first, middle, last = (d[key]["rounds"] for d in original)
    assert first > 0 and last - middle == middle - first == 9
    for data in original:
        counts = data[key]
        assert counts["latest_stopped"] is True
        assert counts["running"] == counts["unverified"] == 0
        # A previous start and a missed round before the baseline are harmless.
        counts["rounds"] += 2
        counts["running"] += 1
        counts["unverified"] += 1
    audit._trial(*original)
    for index, name, value in (
        (0, "rounds", 2),
        (1, "rounds", first + 4),
        (2, "rounds", middle + 4),
        (2, "running", 0),
        (1, "running", 2),
        (1, "unverified", 2),
        (0, "latest_stopped", False),
        (2, "latest_stopped", 1),
        (1, "unverified", True),
        (0, "running", -1),
        (2, "rounds", 50.0),
    ):
        trial = deepcopy(original)
        trial[index][key][name] = value
        with pytest.raises(audit.Incomplete, match="^compressor$"):
            audit._trial(*trial)
    for mask in range(1, 8):
        trial = deepcopy(original)
        for i, data in enumerate(trial):
            if mask & (1 << i):
                del data[key]
        with pytest.raises(audit.Incomplete, match="^compressor$"):
            audit._trial(*trial)


@pytest.mark.parametrize("rpm", [0, 2700, float("nan")])
def test_extra_reading_between_flags_cannot_hide_behind_zero(rpm):
    response, send = receiver()
    assert response.compressor(0) is None
    send(0, rotation(COMFORT, 1720, 1740))
    start = response.series(0)
    send(4, replace(COMFORT, rpm=rpm).telemetry()[0][1])
    assert response.compressor(4)["latest_stopped"] is (rpm == 0)
    send(5, rotation(COMFORT, 1720, 1740))
    assert response.compressor(5) == {
        "rounds": 2,
        "running": int(rpm == 2700),
        "unverified": int(rpm != 2700),
        "latest_stopped": False,
    }
    send(10, rotation(COMFORT, 1720, 1740))
    assert response.compressor(10)["latest_stopped"] is True
    assert response.series(10) == start
    assert response.compressor(16.51) is None
    send(20, rotation(COMFORT, 1720, 1740))
    assert response.series(20) != start
    assert response.compressor(20) == {
        "rounds": 1,
        "running": 0,
        "unverified": 0,
        "latest_stopped": True,
    }


def test_spacing_of_compressor_reports_is_independent_of_flag_spacing():
    response, send = receiver()
    # Both flags are 5 s apart and each compressor field leads by <= 2.25 s.
    # The 7 s gap between compressor readings still leaves a hole.
    frames = [raw for _, raw in COMFORT.telemetry()]
    send(0, frames[0])
    send(2, b"".join(frames[1:]))
    assert response.compressor(2)["latest_stopped"] is True
    assert response.compressor(6.51)["latest_stopped"] is False
    send(7, b"".join(frames))
    assert response.compressor(7)["unverified"] == 1
    assert response.compressor(7)["latest_stopped"] is False
    response.reset()
    assert response.compressor(7) is None
