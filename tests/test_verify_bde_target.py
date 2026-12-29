"""Verify the offline target check against the actual HA diagnostics exporter."""

import json
import struct
from copy import deepcopy

import pytest

from custom_components.proxon_hesp import coordinator, event_capture
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from tests.test_bde_temperature_ha import ACK, READ
from tests.test_bde_temperature_ha import panel as panel
from tests.test_bde_transaction import COMFORT, COOLER, frame, reply
from tools import verify_bde_target as audit


async def _samples(panel, monkeypatch, *, delayed=False, extra_turns=0):
    session = panel.session
    monkeypatch.setattr(coordinator, "datetime", event_capture.datetime)
    session.runtime.event_capture.configure(True)
    samples = []

    async def snapshot():
        report = await async_get_config_entry_diagnostics(panel.hass, session.entry)
        samples.append(deepcopy(report))

    await panel.cycle(COMFORT)
    await snapshot()
    for before, after in ((COMFORT, COOLER), (COOLER, COMFORT)):
        async with panel.change(before, after) as task:
            await panel.cycle(before, READ, reply(0x0194, before.target))
            command = frame("314000", 0x0194, struct.pack("<f", after.target))
            if delayed:
                await panel.cycle(before, command, ACK)
                await panel.cycle(after)
            else:
                await panel.cycle(after, command, ACK)
            await panel.cycle(after, READ, reply(0x0194, after.target))
            await task
        for _ in range(extra_turns):
            await panel.cycle(after)
        await snapshot()
    return samples


@pytest.mark.parametrize("delayed", [True, False])
async def test_round_trip(panel, monkeypatch, delayed):
    trial = await _samples(panel, monkeypatch, delayed=delayed)
    audit._trial(*trial)


async def test_expired_direct_values_with_a_rolling_capture(panel, monkeypatch):
    trial = await _samples(panel, monkeypatch, extra_turns=13)
    assert all(data["bde_target_readback"] is None for data in trial)
    assert _chunks(trial[1])[0] != _chunks(trial[2])[0]
    audit._trial(*trial)


def _chunks(data):
    return data["event_capture"]["passive_capture"]["chunks"]


def _replace(data, original, changed):
    assert len(original) == len(changed)
    row = next(r for r in reversed(_chunks(data)) if r["hex"] == original.hex())
    row["hex"] = changed.hex()


def _target(value):
    return frame("118000", 0x0227, struct.pack("<f", value))


@pytest.mark.parametrize(
    ("index", "original", "changed", "code"),
    [
        (0, _target(21.0), _target(20.5), "baseline"),
        (1, reply(0x0194, 21.0), reply(0x0194, 20.5), "reply"),
        (1, reply(0x0194, 20.5), reply(0x0194, 21.0), "reply"),
        (2, reply(0x0194, 21.0), reply(0x0194, 20.5), "reply"),
        (2, _target(21.0), _target(20.5), "cyclic"),
        (2, _target(20.5), _target(21.0), "cyclic"),
        (
            2,
            frame("118000", 0x0226, struct.pack("<f", 21.25)),
            frame("118000", 0x0226, struct.pack("<f", 23.0)),
            "room",
        ),
    ],
)
async def test_disagreeing_valid_frames(
    panel, monkeypatch, index, original, changed, code
):
    trial = await _samples(panel, monkeypatch)
    _replace(trial[index], original, changed)
    with pytest.raises(audit.Incomplete, match=f"^{code}$"):
        audit._trial(*trial)


@pytest.mark.parametrize(
    ("violation", "code"),
    [
        ("operation_id", "operation"),
        ("reconnect", "counters"),
        ("extra_attempt", "counters"),
        ("extra_response", "counters"),
        ("gap", "series"),
        ("different_history", "overlap"),
        ("before_export", "overlap"),
        ("drive", "fresh_feedback"),
        ("rpm", "fresh_feedback"),
        ("missing_readback", "readback"),
        ("old_readback", "readback"),
        ("clock", "timestamp"),
    ],
)
async def test_ha_outcome_alone_is_insufficient(panel, monkeypatch, violation, code):
    trial = await _samples(panel, monkeypatch)
    _, lower, restored = trial
    control = restored["bde_controls"]
    match violation:
        case "operation_id":
            control["operation_id"] = lower["bde_controls"]["operation_id"]
        case "reconnect":
            restored["reconnects"] += 1
        case "extra_attempt":
            control["reservations_started"] += 1
        case "extra_response":
            restored["statistics"]["bde_target_replies"] += 1
        case "gap":
            restored["bde_boost_series"] = "0" * 32
        case "different_history":
            rows = _chunks(restored)
            first = next(r for r in rows if r["hex"] == _target(21.0).hex())
            first["hex"] = _target(20.5).hex()
        case "before_export":
            prior = lower["event_capture"]["passive_capture"]
            prior["exported_at_utc"] = _chunks(restored)[prior["chunk_count"]][
                "received_utc"
            ]
        case "drive":
            restored["fan_control"]["extract"]["raw_control"] = 4000
        case "rpm":
            restored["fresh_keys"].remove("compressor_rpm")
        case "missing_readback":
            restored["bde_target_readback"] = None
        case "old_readback":
            restored["bde_target_readback"]["age_seconds"] += 10
        case "clock":
            restored["last_valid_received_utc"] = "2035-01-02T00:00:00+00:00"
    with pytest.raises(audit.Incomplete, match=f"^{code}$"):
        audit._trial(*trial)


async def test_cli_reports_fixed_codes_only(panel, monkeypatch, tmp_path, capsys):
    trial = await _samples(panel, monkeypatch)

    def verify():
        files = [tmp_path / f"private-{i}.json" for i in range(3)]
        for path, data in zip(files, trial, strict=True):
            path.write_text(json.dumps({"data": data}, default=str))
        files_as_args = list(map(str, files))
        assert audit.main(files_as_args) == 0
        assert (
            capsys.readouterr().out == "consistent_measurements panel_check_separate\n"
        )
        _replace(trial[2], ACK, frame("13c000", 0x019A))
        files[-1].write_text(json.dumps({"data": trial[2]}, default=str))
        assert audit.main(files_as_args) == 1
        assert capsys.readouterr().out == "incomplete fields_or_stream\n"
        files[0].write_text('{"data": {}, "data": "private"}')
        assert audit.main(files_as_args) == 2
        assert capsys.readouterr().out == "invalid_export\n"

    await panel.hass.async_add_executor_job(verify)
