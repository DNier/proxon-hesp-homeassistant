"""Bounded register evidence preserves raw words, time bases and explicit gaps."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.proxon_hesp import t300_evidence as evidence


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        ns = 10_000_000_000
        utc = datetime(2020, 1, 1, tzinfo=UTC)

        def advance(self, nanoseconds):
            self.ns += nanoseconds
            self.utc += timedelta(microseconds=nanoseconds // 1000)

    value = Clock()
    monkeypatch.setattr(evidence.time, "monotonic_ns", lambda: value.ns)
    monkeypatch.setattr(evidence, "_utc_now", lambda: value.utc)
    return value


def arguments(clock, **changes):
    start_ns, start_utc = clock.ns, clock.utc
    clock.advance(10_000_000)
    return {
        "function": 4,
        "address": 13,
        "count": 1,
        "words": [1440],
        "poll_id": 1,
        "request_start_utc": start_utc,
        "request_end_utc": clock.utc,
        "request_start_monotonic_ns": start_ns,
        "request_end_monotonic_ns": clock.ns,
        **changes,
    }


def test_default_is_off_and_start_never_overwrites_implicitly(clock):
    recorder = evidence.T300EvidenceRecorder()
    assert recorder.status()["status"] == "idle"
    assert not recorder.record(**arguments(clock))
    assert recorder.export()["records"] == []
    recorder.start(60)
    assert recorder.record(**arguments(clock))
    original = recorder.export()
    with pytest.raises(ValueError, match="already_recording"):
        recorder.start(60, replace=True)
    recorder.stop()
    with pytest.raises(ValueError, match="requires_replace"):
        recorder.start(60)
    assert recorder.export()["records"] == original["records"]
    new = recorder.start(60, replace=True)
    assert new["capture_id"] != original["capture_id"]
    assert new["replaced_capture"] == {
        "capture_id": original["capture_id"],
        "records": 1,
    }
    assert recorder.record(**arguments(clock))
    assert recorder.export()["records"][0]["sequence"] == 2
    assert recorder.records_since(0)["prior_capture_not_retained"] is True
    restarted = evidence.T300EvidenceRecorder()
    restarted.start(60)
    assert restarted.record(**arguments(clock))
    assert restarted.status()["capture_id"] != new["capture_id"]
    assert restarted.status()["last_sequence"] == 1
    with pytest.raises(ValueError, match="invalid_sequence"):
        restarted.records_since(2)


@pytest.mark.parametrize("duration", [0, -1, 172801, True, 1.5, "60"])
def test_duration_limits_are_enforced_without_a_ui(duration):
    with pytest.raises(ValueError, match="duration_seconds"):
        evidence.T300EvidenceRecorder().start(duration)


@pytest.mark.parametrize(
    "limits",
    [
        {"max_entries": 0},
        {"max_entries": 100001},
        {"max_bytes": 0},
        {"max_bytes": evidence.MAX_BYTES + 1},
        {"max_entries": True},
    ],
)
def test_constructor_limits_are_real(limits):
    with pytest.raises(ValueError):
        evidence.T300EvidenceRecorder(**limits)


def test_record_and_exports_are_immutable_copies_and_not_wire_frames(clock):
    recorder = evidence.T300EvidenceRecorder()
    recorder.start(60)
    request = arguments(clock)
    assert recorder.record(**request)
    request["words"][0] = 9999
    snapshot = recorder.export()
    assert snapshot["format"] == "raw_register_words"
    assert snapshot["validation"] == "backend_validated_response"
    assert snapshot["wire_frames_available"] is False
    assert snapshot["records"][0]["words"] == [1440]
    assert snapshot["records"][0]["backend_validated_response"] is True
    assert not {"crc", "tx", "rx", "frame"} & snapshot["records"][0].keys()
    snapshot["records"][0]["words"].clear()
    snapshot["records"].clear()
    assert recorder.export()["records"][0]["words"] == [1440]
    assert json.loads(json.dumps(recorder.export())) == recorder.export()


def test_monotonic_duration_survives_utc_step_and_timezone_is_normalized(clock):
    recorder = evidence.T300EvidenceRecorder()
    recorder.start(1)
    request = arguments(clock)
    request["request_start_utc"] = request["request_start_utc"].astimezone(
        timezone(timedelta(hours=2))
    )
    request["request_end_utc"] -= timedelta(seconds=5)
    assert recorder.record(**request)
    row = recorder.export()["records"][0]
    assert row["request_start_utc"].endswith("+00:00")
    assert row["duration_ns"] == 10_000_000
    assert row["clock_discontinuity"] is True
    assert row["utc_minus_monotonic_duration_ns"] == -5_000_000_000
    clock.utc += timedelta(days=100)
    assert recorder.status()["active"]
    clock.advance(990_000_000)
    status = recorder.status()
    assert status["status"] == "duration_limit"
    assert status["elapsed_seconds"] == 1
    assert status["clock_discontinuities"] == 1
    assert not recorder.record(**arguments(clock))
    assert recorder.stop()["status"] == "duration_limit"
    assert recorder.status()["ignored_while_inactive"] == 1


def test_maximum_duration_is_48_hours_and_late_record_is_not_admitted(clock):
    recorder = evidence.T300EvidenceRecorder()
    started = recorder.start(48 * 3600)
    assert started["deadline_monotonic_ns"] - clock.ns == 172800 * 1_000_000_000
    clock.advance(172800 * 1_000_000_000)
    assert not recorder.record(**arguments(clock))
    assert recorder.status()["record_count"] == 0
    assert recorder.status()["status"] == "duration_limit"


def test_entry_limit_stops_without_sampling_or_overwriting(clock):
    recorder = evidence.T300EvidenceRecorder(max_entries=2)
    recorder.start(60)
    assert recorder.record(**arguments(clock))
    assert recorder.record(**arguments(clock, words=[1460]))
    assert not recorder.record(**arguments(clock))
    result = recorder.export()
    assert result["status"] == "entry_limit"
    assert result["truncated"] is True
    assert result["sampling"] is False
    assert result["overwritten_records"] == 0
    assert [row["words"] for row in result["records"]] == [[1440], [1460]]


def test_byte_limit_rejects_whole_receipt_and_reports_the_gap(clock):
    recorder = evidence.T300EvidenceRecorder(max_bytes=1)
    recorder.start(60)
    assert not recorder.record(**arguments(clock))
    result = recorder.export()
    assert result["status"] == "byte_limit"
    assert result["stored_json_bytes"] == 0
    assert result["attempted_records"] == result["rejected_records"] == 1
    assert result["last_sequence"] == 1
    assert result["records"] == []
    assert result["truncated"] is True


def test_exact_byte_budget_accepts_complete_receipt_then_stops(clock):
    base_ns, base_utc = clock.ns, clock.utc
    probe = evidence.T300EvidenceRecorder()
    probe.start(60)
    request = arguments(clock)
    assert probe.record(**request)
    size = probe.status()["stored_json_bytes"]
    clock.ns, clock.utc = base_ns, base_utc
    recorder = evidence.T300EvidenceRecorder(max_bytes=size)
    recorder.start(60)
    clock.advance(10_000_000)
    assert recorder.record(**request)
    assert recorder.status()["stored_json_bytes"] == size
    assert recorder.status()["status"] == "byte_limit"
    assert recorder.status()["record_count"] == 1


def test_error_receipts_keep_context_and_valid_words_can_have_decode_error(clock):
    recorder = evidence.T300EvidenceRecorder()
    recorder.start(60)
    assert recorder.record(
        **arguments(clock, words=None, error="ModbusTimeoutError", poll_id=7)
    )
    assert recorder.record(
        **arguments(clock, words=[37], error="unsupported_firmware", address=81)
    )
    result = recorder.export()
    failed, interpreted = result["records"]
    assert failed["words"] is None
    assert failed["backend_validated_response"] is False
    assert failed["poll_id"] == 7
    assert interpreted["words"] == [37]
    assert interpreted["backend_validated_response"] is True
    assert result["error_records"] == 2


def test_boundary_and_overlapping_request_times_remain_visible(clock):
    recorder = evidence.T300EvidenceRecorder()
    recorder.start(60)
    request = arguments(clock)
    request["request_start_monotonic_ns"] -= 1_000_000
    assert recorder.record(**request)
    request = arguments(clock)
    request["request_start_monotonic_ns"] -= 1_000_000
    assert recorder.record(**request)
    result = recorder.export()
    assert result["records"][0]["started_before_capture"] is True
    assert result["records"][1]["overlaps_previous_request"] is True
    assert result["overlapping_requests"] == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"function": 5},
        {"address": -1},
        {"address": True},
        {"count": 2},
        {"words": [True]},
        {"words": []},
        {"words": [65536]},
        {"words": None},
        {"poll_id": "poll"},
        {"error": "error with details"},
        {"error": "e" * 65},
        {"request_start_utc": datetime(2020, 1, 1)},
        {"request_end_monotonic_ns": 1},
        {"request_end_monotonic_ns": evidence.MAX_INTEGER},
    ],
)
def test_invalid_receipts_are_rejected_with_visible_sequence_gap(clock, changes):
    recorder = evidence.T300EvidenceRecorder()
    recorder.start(60)
    with pytest.raises(ValueError):
        recorder.record(**arguments(clock, **changes))
    assert recorder.record(**arguments(clock))
    result = recorder.export()
    assert result["attempted_records"] == 2
    assert result["rejected_records"] == 1
    assert result["truncated"] is True
    assert [row["sequence"] for row in result["records"]] == [2]


def test_incremental_export_preserves_duplicates_and_bounded_pages(clock):
    recorder = evidence.T300EvidenceRecorder()
    recorder.start(60)
    stamp = clock.utc
    for _ in range(4):
        assert recorder.record(
            **arguments(clock, request_start_utc=stamp, request_end_utc=stamp)
        )
    first = recorder.records_since(0, limit=2)
    assert [row["sequence"] for row in first["records"]] == [1, 2]
    assert first["next_sequence"] == 2 and first["has_more"] is True
    second = recorder.records_since(first["next_sequence"], limit=2)
    assert [row["sequence"] for row in second["records"]] == [3, 4]
    assert second["next_sequence"] == 4 and second["has_more"] is False
    assert all(row["request_end_utc"] == stamp.isoformat() for row in second["records"])
    first["records"][0]["words"][0] = 0
    assert recorder.records_since(0, limit=1)["records"][0]["words"] == [1440]
    assert recorder.records_since(4)["records"] == []
    for cursor, limit in [(-1, 1), (5, 1), (True, 1), (0, 0), (0, 10001)]:
        with pytest.raises(ValueError):
            recorder.records_since(cursor, limit=limit)


def test_default_capacity_retains_100000_receipts_and_pages_without_full_decode(
    clock, monkeypatch
):
    recorder = evidence.T300EvidenceRecorder()
    recorder.start(86400)
    for poll_id in range(100_000):
        assert recorder.record(**arguments(clock, poll_id=poll_id))
    result = recorder.status()
    assert result["status"] == "entry_limit"
    assert result["record_count"] == 100_000
    assert result["stored_json_bytes"] <= evidence.MAX_BYTES
    loads = evidence.json.loads
    decoded = []

    def decode(raw):
        decoded.append(1)
        return loads(raw)

    monkeypatch.setattr(evidence.json, "loads", decode)
    tail = recorder.records_since(99_990, limit=8)
    assert len(tail["records"]) == 8
    assert len(decoded) == 8
    assert tail["next_sequence"] == 99_998
    assert tail["has_more"] is True
