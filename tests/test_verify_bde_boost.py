"""Fail closed when an exported trial cannot be tied to the same observations."""

from copy import deepcopy

import pytest

from tests.test_bde_operation_captures import capture_trial
from tools import verify_bde_boost as audit


async def test_incomplete_trial(hass, monkeypatch, tmp_path, subtests):
    original = await capture_trial(hass, monkeypatch, tmp_path, interrupted=False)
    for path, replacement, reason in [
        ("0.bde_controls.status", "pending", "baseline"),
        ("0.connected", False, "receiver"),
        ("0.bde_boost_series", "b" * 32, "series"),
        ("1.bde_boost_series", None, "series"),
        ("0.bde_controls.settings_attempted", False, "counter"),
        ("1.application_bytes_sent", 58, "counters"),
        ("1.bde_controls.settings_attempted", 2, "counters"),
        ("2.reconnects", 1, "counters"),
        ("1.clock_bytes_attempted", 1, "counters"),
        ("2.bde_controls.enabled", ["boost", "mode"], "configuration"),
        ("2.bde_controls.status", "unconfirmed", "operation"),
        ("1.bde_boost_operations.on.operation_id", "a" * 32, "operation"),
        ("1.bde_boost_operations.on.previous", None, "operation"),
        ("2.bde_boost_operations.off.readback", True, "operation"),
        ("2.bde_boost_operations.off.preset_minutes", 60, "operation"),
        ("2.bde_boost_operations.off.ms_from_set.acknowledgement", 60, "timing"),
        ("1.bde_boost_operations.on.ms_from_set.readback", 20, "timing"),
        ("2.bde_boost_operations.off.ms_from_set.confirmed", 5000, "controller_time"),
        ("2.bde_boost_fan_response.on.0.supply_rpm", 1520, "pair"),
        ("1.bde_boost_fan_response.on.1.controller", 2, "feedback"),
        ("2.bde_boost_fan_response.off.2.requested", 4, "feedback"),
        ("2.bde_boost_fan_response.off.3.controller", 4, "feedback"),
        ("1.bde_boost_fan_response.on.1.extract_control_raw", 5200, "fans"),
        ("1.bde_boost_fan_response.on.2.extract_rpm", float("nan"), "measurement"),
        ("1.bde_boost_fan_response.on.2.supply_rpm", 0, "fans"),
        ("2.bde_boost_fan_response.off.0.compressor_rpm", 2050, "feedback"),
        (
            "2.bde_boost_fan_response.off.2.conflicting_inputs",
            ["fan_level"],
            "feedback",
        ),
        ("1.bde_boost_fan_response.on.3.offset_s", 11.6, "rounds"),
        ("2.bde_boost_last_run.first_on_to_first_off_s", 5, "duration"),
        ("2.bde_boost_last_run.on_reports", 3, "intervals"),
        ("2.bde_boost_last_run.longest_flag_interval_s", 4.8, "intervals"),
        ("2.bde_boost_last_run.confirmed_start_minutes", None, "run"),
    ]:
        with subtests.test(field=path):
            reports = deepcopy(original)
            node = reports
            *keys, field = path.split(".")
            for key in keys:
                node = node[int(key) if isinstance(node, list) else key]
            node[field] = replacement
            with pytest.raises(audit.Incomplete, match=f"^{reason}$"):
                audit._trial(*reports)


async def test_order_and_identity(hass, monkeypatch, tmp_path):
    before, on, off = await capture_trial(
        hass, monkeypatch, tmp_path, interrupted=False
    )
    with pytest.raises(audit.Incomplete, match="timestamp"):
        audit._trial(before, on, on)
    off["bde_controls"]["operation_id"] = off["bde_boost_operations"]["off"][
        "operation_id"
    ] = on["bde_controls"]["operation_id"]
    with pytest.raises(audit.Incomplete, match="operation_id"):
        audit._trial(before, on, off)


@pytest.mark.parametrize("raw", [b"{", b'{"data": {}, "data": {}}', b'{"private": 3}'])
def test_invalid_export_does_not_disclose_path_or_content(tmp_path, capsys, raw):
    path = tmp_path / "private.json"
    path.write_bytes(raw)
    assert audit.main([str(path)] * 3) == 2
    assert capsys.readouterr().out == "invalid_export\n"
    assert path.read_bytes() == raw
