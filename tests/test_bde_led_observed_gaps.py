"""Synthetic receiver regressions for the newly observed finite LED contexts.

The source frames reuse published vectors. Changed payloads, their checksums,
combined sequences and receipt times below are synthetic, not new captures.
"""

import asyncio
import json
import struct
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.bde_display import BdeDisplay
from custom_components.proxon_hesp.const import (
    CONF_P2_REFERENCE_DISPLAY,
    DOMAIN,
    PROFILE,
)
from custom_components.proxon_hesp.hesp.checksum import checksum
from custom_components.proxon_hesp.hesp.decoder import Decoder

PUBLIC_FRAMES = json.loads(
    (Path(__file__).parent / "fixtures/bde_display_frames.json").read_text()
)["frames"]
RPM, MODE, VALVES, STATUS = (bytes.fromhex(frame["hex"]) for frame in PUBLIC_FRAMES[:4])


def synthetic_payload(frame: bytes, payload: bytes) -> bytes:
    body = frame[:8] + payload
    return body + checksum(body).to_bytes(2, "little")


STATUS_12930082 = synthetic_payload(STATUS, bytes.fromhex("12930082"))
STATUS_12930080 = synthetic_payload(STATUS, bytes.fromhex("12930080"))
STATUS_12930092 = synthetic_payload(STATUS, bytes.fromhex("12930092"))
STATUS_12930090 = synthetic_payload(STATUS, bytes.fromhex("12930090"))
STATUS_1A100080 = synthetic_payload(STATUS, bytes.fromhex("1a100080"))
STATUS_1A930082 = synthetic_payload(STATUS, bytes.fromhex("1a930082"))
STATUS_1A930092 = synthetic_payload(STATUS, bytes.fromhex("1a930092"))
STATUS_1A930080 = synthetic_payload(STATUS, bytes.fromhex("1a930080"))
STATUS_1A930090 = synthetic_payload(STATUS, bytes.fromhex("1a930090"))
STATUS_1A130080 = synthetic_payload(STATUS, bytes.fromhex("1a130080"))
STATUS_1A130090 = synthetic_payload(STATUS, bytes.fromhex("1a130090"))
STATUS_1A110080 = synthetic_payload(STATUS, bytes.fromhex("1a110080"))
STATUS_1A110090 = synthetic_payload(STATUS, bytes.fromhex("1a110090"))
STATUS_1AD30080 = synthetic_payload(STATUS, bytes.fromhex("1ad30080"))
STATUS_1AD30090 = synthetic_payload(STATUS, bytes.fromhex("1ad30090"))
STATUS_22930080 = synthetic_payload(STATUS, bytes.fromhex("22930080"))
VALVES_2701 = synthetic_payload(VALVES, bytes.fromhex("27010000"))
VALVES_67 = synthetic_payload(VALVES, bytes.fromhex("67000000"))
VALVES_47 = synthetic_payload(VALVES, bytes.fromhex("47000000"))
VALVES_A7 = synthetic_payload(VALVES, bytes.fromhex("a7000000"))
VALVES_C7 = synthetic_payload(VALVES, bytes.fromhex("c7000000"))
VALVES_E7 = synthetic_payload(VALVES, bytes.fromhex("e7000000"))
VALVES_25 = synthetic_payload(VALVES, bytes.fromhex("25000000"))
COMFORT = synthetic_payload(MODE, bytes.fromhex("0300"))
STOVE = synthetic_payload(MODE, bytes.fromhex("0400"))
ECO_SUMMER = synthetic_payload(MODE, bytes.fromhex("0100"))
DARK_STATUS = synthetic_payload(STATUS, bytes.fromhex("0a100080"))
STOPPED = synthetic_payload(RPM, struct.pack("<f", 0))
COMFORT_STOPPED = (COMFORT, STATUS_1A100080, VALVES_25, STOPPED)
STATUS_12100080 = synthetic_payload(STATUS, bytes.fromhex("12100080"))
STATUS_22100080 = synthetic_payload(STATUS, bytes.fromhex("22100080"))
VALVES_65 = synthetic_payload(VALVES, bytes.fromhex("65000000"))
VALVES_45 = synthetic_payload(VALVES, bytes.fromhex("45000000"))

WINTER_RUNNING_BLANK = (MODE, STATUS_1A930080, VALVES, RPM)
COMFORT_RUNNING_BLANK = (COMFORT, STATUS_1A130090, VALVES_A7, RPM)
COMFORT_LED_GAP_CONTEXTS = (
    (COMFORT, STATUS_1A930080, VALVES, RPM),
    (COMFORT, STATUS_1A130080, VALVES, RPM),
    COMFORT_RUNNING_BLANK,
)
OBSERVED_CONTEXTS = (
    (MODE, STATUS_12930080, VALVES, RPM),
    (MODE, STATUS_12930082, VALVES_67, RPM),
    (MODE, STATUS_12930082, VALVES_47, RPM),
    (MODE, STATUS_12930092, VALVES, RPM),
    (MODE, STATUS_1A930092, VALVES, RPM),
    (MODE, STATUS_1A930092, VALVES_A7, RPM),
    (MODE, STATUS_12930090, VALVES, RPM),
    (MODE, STATUS_12930090, VALVES_A7, RPM),
    (MODE, STATUS_12930090, VALVES_C7, RPM),
    (MODE, STATUS_12930090, VALVES_E7, RPM),
    WINTER_RUNNING_BLANK,
    (MODE, STATUS_12930092, VALVES_C7, RPM),
    (MODE, STATUS_12930092, VALVES_E7, RPM),
    (MODE, STATUS_1A930082, VALVES_67, RPM),
    (MODE, STATUS_1A930092, VALVES_47, RPM),
    (MODE, STATUS_1A930092, VALVES_67, RPM),
    (MODE, STATUS_1A930092, VALVES_E7, RPM),
    (COMFORT, STATUS_1A930080, VALVES, RPM),
    (COMFORT, STATUS_1A930080, VALVES_47, RPM),
    (COMFORT, STATUS_1A930080, VALVES_67, RPM),
    (COMFORT, STATUS_1A930090, VALVES, RPM),
    (COMFORT, STATUS_1A930090, VALVES_A7, RPM),
    (COMFORT, STATUS_1A930090, VALVES_C7, RPM),
    (COMFORT, STATUS_1A930090, VALVES_E7, RPM),
    (COMFORT, STATUS_1A110080, VALVES, RPM),
    (COMFORT, STATUS_1A110090, VALVES, RPM),
    (COMFORT, STATUS_1A110090, VALVES_A7, RPM),
    (COMFORT, STATUS_1AD30080, VALVES_2701, RPM),
    (COMFORT, STATUS_1AD30090, VALVES, RPM),
    (COMFORT, STATUS_1AD30090, VALVES_A7, RPM),
    (MODE, STATUS_1A930090, VALVES, RPM),
    (MODE, STATUS_1A930090, VALVES_A7, RPM),
    (COMFORT, STATUS_22930080, VALVES, RPM),
    (COMFORT, STATUS_1A130090, VALVES, RPM),
    COMFORT_RUNNING_BLANK,
    (STOVE, STATUS_1A930080, VALVES, RPM),
)


@pytest.fixture(
    params=OBSERVED_CONTEXTS,
    ids=(
        "12930080-27",
        "12930082-67",
        "12930082-47",
        "12930092-27",
        "1a930092-27",
        "1a930092-a7",
        "winter-12930090-27",
        "winter-12930090-a7",
        "winter-12930090-c7",
        "winter-12930090-e7",
        "winter-1a930080-27",
        "winter-12930092-c7",
        "winter-12930092-e7",
        "winter-1a930082-67",
        "winter-1a930092-47",
        "winter-1a930092-67",
        "winter-1a930092-e7",
        "comfort-1a930080-27",
        "comfort-1a930080-47",
        "comfort-1a930080-67",
        "comfort-1a930090-27",
        "comfort-1a930090-a7",
        "comfort-1a930090-c7",
        "comfort-1a930090-e7",
        "comfort-1a110080-27",
        "comfort-1a110090-27",
        "comfort-1a110090-a7",
        "comfort-1ad30080-2701",
        "comfort-1ad30090-27",
        "comfort-1ad30090-a7",
        "winter-1a930090-27",
        "winter-1a930090-a7",
        "comfort-22930080-27",
        "comfort-1a130090-27",
        "comfort-1a130090-a7",
        "stove-1a930080-27",
    ),
)
def context(request):
    return request.param


@pytest.fixture
def stream():
    display = BdeDisplay(p2_reference=True, supports_green_led=True)
    clock = SimpleNamespace(now=0.0)
    decoder = Decoder(
        lambda source, readings: display.observe(source, readings, clock.now)
    )

    def feed(data: bytes, at: float) -> None:
        clock.now = at
        decoder.feed(data)

    return display, feed


def test_observed_unavailable_sequences_keep_the_led_on(stream):
    display, feed = stream
    feed(MODE + STATUS_12930082 + VALVES + RPM, 0)
    assert display.green_led(0) is True
    for at, frame in (
        (1, VALVES_67),
        (2, VALVES_47),
        (3, VALVES),
        (4, STATUS_12930080),
    ):
        feed(frame, at)
        assert display.green_led(at) is True
        assert display.green_led_basis(at) == "display_reference"
    assert display.green_led_expires_at == 8


@pytest.mark.parametrize(
    "source_index", range(4), ids=("mode", "status", "valves", "rpm")
)
def test_comfort_led_off_requires_each_fresh_source(stream, source_index):
    display, feed = stream
    other_sources = b"".join(
        frame for index, frame in enumerate(COMFORT_STOPPED) if index != source_index
    )
    feed(other_sources, 0)
    assert display.green_led(0) is None
    feed(b"".join(COMFORT_STOPPED), 1)
    assert display.green_led(1) is False
    assert display.green_led_basis(1) == "display_reference"
    feed(other_sources, 8)
    assert display.green_led(9) is False
    assert display.green_led(9.001) is None


def test_comfort_led_off_needs_the_exact_pair_and_a_stopped_compressor(stream):
    display, feed = stream
    feed(b"".join(COMFORT_STOPPED), 0)
    assert display.green_led(0) is False
    for at, replacement, original in (
        (1, RPM, STOPPED),
        (2, VALVES, VALVES_25),
        (3, STATUS_1A930080, STATUS_1A100080),
    ):
        feed(replacement, at)
        assert display.green_led(at) is None
        feed(original, at + 0.1)
        assert display.green_led(at + 0.1) is False
    feed(ECO_SUMMER + STATUS_1A100080, 4)
    assert display.green_led(4) is None
    feed(COMFORT, 5)
    assert display.green_led(5) is None
    feed(STATUS_1A100080, 6)
    assert display.green_led(6) is False
    display.configure_p2_reference(False)
    feed(b"".join(COMFORT_STOPPED), 7)
    assert display.green_led(7) is None


@pytest.mark.parametrize(
    ("mode", "status", "valves"),
    (
        (COMFORT, STATUS_22100080, VALVES_25),
        (COMFORT, STATUS_1A100080, VALVES_65),
        (COMFORT, STATUS_1A100080, VALVES_45),
        (MODE, STATUS_1A100080, VALVES_25),
        (MODE, STATUS_12100080, VALVES_25),
        (MODE, STATUS_1A100080, VALVES_65),
        (MODE, STATUS_1A100080, VALVES_45),
    ),
)
def test_stopped_led_references_are_exact_and_p2_only(stream, mode, status, valves):
    display, feed = stream
    frame = mode + status + valves
    feed(frame, 0)
    assert display.green_led(0) is None
    feed(RPM, 1)
    assert display.green_led(1) is None
    feed(STOPPED, 2)
    assert display.green_led(2) is False
    assert display.green_led_basis(2) == "display_reference"
    assert display.green_led(8.001) is None
    feed(frame + STOPPED, 9)
    feed(synthetic_payload(RPM, struct.pack("<f", float("nan"))), 10)
    assert display.green_led(10) is None
    display.configure_p2_reference(False)
    feed(frame + STOPPED, 11)
    assert display.green_led(11) is None


@pytest.mark.parametrize(
    "frame",
    (
        MODE + STATUS_22100080 + VALVES_25,
        COMFORT + STATUS_12100080 + VALVES_25,
        MODE + STATUS_12100080 + VALVES_65,
        COMFORT + STATUS_22100080 + VALVES_45,
        COMFORT + STATUS_1A100080 + VALVES_67,
    ),
)
def test_stopped_led_does_not_generalize_to_other_combinations(stream, frame):
    display, feed = stream
    feed(frame + STOPPED, 0)
    assert display.green_led(0) is None


@pytest.mark.parametrize("first,second", [(COMFORT, MODE), (MODE, COMFORT)])
def test_stopped_led_uses_bounded_continuity_until_new_status(stream, first, second):
    display, feed = stream
    feed(first + STATUS_1A100080 + VALVES_25 + STOPPED, 0)
    feed(second, 4)
    feed(VALVES_65, 4.2)
    assert display.green_led(4.2) is False
    assert display.green_led_basis(4.2) == "inferred_continuity"
    assert display.green_led_expires_at == 7
    feed(STATUS_1A100080, 6.8)
    assert display.green_led_basis(6.8) == "display_reference"
    for i, valve in enumerate((VALVES_65, VALVES_45, VALVES_25)):
        at = 7 + 5 * i
        feed(second + STOPPED + valve + STATUS_1A100080, at)
        assert display.green_led(at) is False
        assert display.green_led_basis(at) == "display_reference"


def test_mode_handoff_cannot_extend_a_receipt_or_reuse_a_mode(stream):
    display, feed = stream
    feed(b"".join(COMFORT_STOPPED), 0)
    feed(MODE, 7)
    feed(MODE + VALVES_65 + STOPPED, 7.9)
    assert display.green_led_expires_at == 8
    assert display.green_led(8.001) is None
    feed(b"".join(COMFORT_STOPPED), 10)
    feed(MODE, 11)
    assert display.green_led(11) is False
    feed(COMFORT, 11.1)
    assert display.green_led(11.1) is None
    feed(STATUS_1A100080, 12)
    feed(MODE, 13)
    feed(VALVES_65 + MODE, 15.9)
    assert display.green_led(16.001) is None


@pytest.mark.parametrize("interrupt", [RPM, VALVES, STATUS_1A930080, ECO_SUMMER])
def test_mode_handoff_ends_on_contradiction(stream, interrupt):
    display, feed = stream
    feed(b"".join(COMFORT_STOPPED), 0)
    feed(MODE, 1)
    assert display.green_led(1) is False
    feed(interrupt, 1.1)
    assert display.green_led(1.1) is None


def test_valve_sequence_needs_new_status_to_become_a_reference(stream):
    display, feed = stream
    feed(b"".join(COMFORT_STOPPED), 0)
    feed(MODE + VALVES_65, 1)
    assert display.green_led_basis(1) == "inferred_continuity"
    feed(VALVES_45, 1.5)
    assert display.green_led(1.5) is None
    feed(STATUS_1A100080, 2)
    assert display.green_led_basis(2) == "display_reference"


def test_stopped_intensive_does_not_inherit_the_longer_comfort_window(stream):
    display, feed = stream
    feed(b"".join(COMFORT_STOPPED), 0)
    feed(b"".join(COMFORT_STOPPED), 5)
    intensive = COMFORT + STATUS_22100080 + VALVES_25 + STOPPED
    feed(intensive, 10)
    assert display.green_led(18.001) is None
    feed(intensive, 15)
    display.expire(23.001)
    assert display.green_led(23.326) is False
    assert display.green_led_basis(23.326) == "inferred_continuity"
    assert display.green_led(24.001) is None
    feed(STATUS_1A100080, 23.4)
    assert display.green_led(23.4) is None


def test_stable_off_has_a_fixed_deadline_during_partial_refresh(stream):
    display, feed = stream
    feed(b"".join(COMFORT_STOPPED), 0)
    feed(b"".join(COMFORT_STOPPED), 5)
    assert display.green_led_expires_at == 13
    assert display.green_led_basis(13) == "display_reference"
    assert display.expire(13.01)
    assert display.green_led_basis(13.01) == "inferred_continuity"
    assert display.green_led_expires_at == 18
    feed(STATUS_1A100080, 15)
    feed(COMFORT + VALVES_25, 17)
    assert display.green_led(18) is False
    assert display.green_led_expires_at == 18
    assert display.green_led(18.001) is None
    feed(COMFORT, 19)
    assert display.green_led(19) is None
    feed(STOPPED, 20)
    assert display.green_led_basis(20) == "display_reference"
    assert display.green_led(23.01) is None


@pytest.mark.parametrize("interrupt", [RPM, VALVES, STATUS_1A930080, MODE, None])
def test_stable_off_cannot_survive_a_change_or_reconnect(stream, interrupt):
    display, feed = stream
    feed(b"".join(COMFORT_STOPPED), 0)
    feed(b"".join(COMFORT_STOPPED), 5)
    assert display.green_led(14) is False
    if interrupt is None:
        display.reset()
    else:
        feed(interrupt, 14)
    assert display.green_led(14) is None
    assert display.green_led_basis(14) is None


def test_morning_valve_transition_and_long_fresh_phase_keep_the_led_on(stream):
    display, feed = stream
    feed(MODE + STATUS_12930092 + VALVES_A7 + RPM, 0)
    assert display.green_led(0) is True
    feed(VALVES, 1)
    assert display.green_led(1) is True
    # Synthetic 102-second valve phase: fresh receipts, not a grace period.
    for at in range(6, 102, 5):
        feed(b"".join(OBSERVED_CONTEXTS[3]), at)
        assert display.green_led(at) is True
        assert display.green_led_basis(at) == "display_reference"
        assert display.value(at) == ("heating" if at >= 16 else None)
        assert display.fan_level(at) == 2
    feed(VALVES_A7, 103)
    assert display.green_led(103) is True
    assert display.green_led_basis(103) == "display_reference"
    assert display.value(103) == "heating"
    assert display.fan_level(103) == 2
    assert display.value(108) == "heating"
    assert display.value(108.000001) is None
    assert display.fan_level(108) == 2
    assert display.fan_level(108.000001) is None
    assert display.green_led(109) is True
    assert display.green_led(109.000001) is None


def test_winter_to_comfort_requires_a_new_status_and_handles_observed_valve_changes(
    stream,
):
    display, feed = stream
    feed(MODE + STATUS_1A930082 + VALVES + RPM, 0)
    assert display.green_led(0) is True
    feed(COMFORT, 1)
    assert display.green_led(1) is None
    feed(VALVES_67, 1.1)
    assert display.green_led(1.1) is None
    feed(STATUS_1A930080, 1.2)
    assert display.green_led(1.2) is True
    assert display.green_led_basis(1.2) == "display_reference"
    # A fresh Eco Winter word in Comfort is still not a valid Comfort reference.
    feed(STATUS_1A930082, 1.3)
    assert display.green_led(1.3) is None
    feed(STATUS_1A930080 + VALVES, 1.4)
    assert display.green_led(1.4) is True
    feed(STATUS_1A930090, 2)
    for at, valves in ((2.1, VALVES_A7), (2.2, VALVES_C7), (2.3, VALVES_E7)):
        feed(valves, at)
        assert display.green_led(at) is True
        assert display.green_led_basis(at) == "display_reference"
    feed(VALVES, 3)
    assert display.green_led(3) is True
    feed(MODE, 4)
    assert display.green_led(4) is None
    feed(STATUS_12930090, 4.1)
    assert display.green_led(4.1) is True


def test_stove_requires_its_own_receipt_and_does_not_inherit_other_green_words(stream):
    display, feed = stream
    feed(COMFORT + STATUS_1A930080 + VALVES + RPM, 0)
    assert display.green_led(0) is True
    # An identical status value still needs a new receipt after the mode change.
    feed(STOVE, 1)
    assert display.green_led(1) is None
    feed(STATUS_1A930080, 1.1)
    assert display.green_led(1.1) is True
    assert display.green_led_basis(1.1) == "display_reference"
    assert display.value(1.1) is None
    # Both words retain bit 8; Comfort's extra reference is not a Stove proof.
    feed(STATUS_1A930090, 2)
    assert display.green_led(2) is None
    feed(STATUS_1A930080, 3)
    assert display.green_led(3) is True
    feed(VALVES_A7, 4)
    assert display.green_led(4) is None
    feed(VALVES, 5)
    assert display.green_led(5) is True


@pytest.mark.parametrize(
    "source_index", range(4), ids=("mode", "status", "valves", "rpm")
)
def test_each_source_is_required_and_keeps_its_own_deadline(
    stream, context, source_index
):
    display, feed = stream
    others = b"".join(
        frame for index, frame in enumerate(context) if index != source_index
    )
    feed(others, 0)
    assert display.green_led(0) is None
    feed(context[source_index], 1)
    assert display.green_led(1) is True
    assert display.green_led_expires_at == 8
    feed(others, 7)
    assert display.green_led(9) is True
    feed(others, 9.000001)
    expected = True if context in COMFORT_LED_GAP_CONTEXTS else None
    assert display.green_led(9.000001) is expected
    if expected:
        assert display.green_led_basis(9.000001) == "inferred_continuity"
    feed(context[source_index], 10)
    assert display.green_led(10) is True


@pytest.mark.parametrize("sources", COMFORT_LED_GAP_CONTEXTS)
def test_comfort_led_uses_bounded_continuity_for_identical_context_jitter(
    stream, sources
):
    display, feed = stream
    feed(b"".join(sources), 0)
    assert display.green_led_basis(8) == "display_reference"
    assert display.green_led_expires_at == 8
    assert display.expire(8.001)
    assert display.green_led(8.001) is True
    assert display.green_led_basis(8.001) == "inferred_continuity"
    assert display.green_led_expires_at == 12
    assert display.green_led(11.112) is True
    feed(b"".join(sources), 11.112)
    assert display.green_led_basis(11.112) == "display_reference"
    assert display.expire(23.113)
    assert display.green_led(23.113) is None
    assert display.green_led_basis(23.113) is None
    assert display.green_led_expires_at is None


@pytest.mark.parametrize(
    ("initial", "pulse", "returned"),
    (
        (VALVES, (VALVES_67, VALVES_67), VALVES),
        (VALVES_A7, (VALVES_E7, VALVES_C7), VALVES_A7),
        (VALVES, (VALVES_67, VALVES_47), VALVES),
    ),
)
def test_comfort_led_continues_across_the_observed_valve_pulses(
    stream, initial, pulse, returned
):
    display, feed = stream
    feed(COMFORT + STATUS_1A130090 + initial + RPM, 0)
    assert display.green_led_basis(0) == "display_reference"
    for at, valve in zip((4.9, 9.8), pulse, strict=True):
        feed(valve + STATUS_1A130090 + RPM + COMFORT, at)
        assert display.green_led(at) is True
        assert display.green_led_basis(at) == "inferred_continuity"
    feed(returned, 14.7)
    assert display.green_led(14.7) is True
    assert display.green_led_basis(14.7) == "display_reference"


def test_comfort_led_pulse_ends_without_valve_recovery_even_with_fresh_packets(stream):
    display, feed = stream
    feed(b"".join(COMFORT_RUNNING_BLANK), 0)
    for at, valves in ((5, VALVES_E7), (10, VALVES_C7), (15, VALVES_E7)):
        feed(COMFORT + STATUS_1A130090 + valves + RPM, at)
        assert display.green_led(at) is True
    assert display.green_led_expires_at == 16
    assert display.expire(16.001)
    assert display.green_led(16.001) is None
    feed(COMFORT + STATUS_1A130090 + VALVES_C7 + RPM, 17)
    assert display.green_led(17) is None


@pytest.mark.parametrize(
    "interruption",
    (
        STOPPED,
        synthetic_payload(RPM, struct.pack("<f", float("nan"))),
        STATUS_1A110090,
        VALVES_25,
        STOVE,
        None,
    ),
    ids=("stopped", "invalid-rpm", "status", "valve", "mode", "reconnect"),
)
def test_comfort_led_pulse_needs_the_same_uninterrupted_reference(stream, interruption):
    display, feed = stream
    feed(COMFORT + STATUS_1A130090 + VALVES_E7 + RPM, 0)
    assert display.green_led(0) is None
    feed(VALVES_A7, 1)
    feed(VALVES_E7, 2)
    assert display.green_led_basis(2) == "inferred_continuity"
    if interruption is None:
        display.reset()
    else:
        feed(interruption, 3)
    assert display.green_led(3) is None
    feed(COMFORT + STATUS_1A130090 + VALVES_C7 + RPM, 4)
    assert display.green_led(4) is None


def test_comfort_led_pulse_cannot_start_during_the_unchanged_source_grace(stream):
    display, feed = stream
    feed(b"".join(COMFORT_RUNNING_BLANK), 0)
    feed(COMFORT + STATUS_1A130090 + RPM, 7.8)
    assert display.green_led_basis(8.001) == "inferred_continuity"
    feed(VALVES_E7, 8.1)
    assert display.green_led(8.1) is None


@pytest.mark.parametrize("value", (0, -1, float("nan"), float("inf"), 10001))
def test_zero_or_invalid_rpm_removes_the_led_reference(stream, context, value):
    display, feed = stream
    feed(b"".join(context), 0)
    assert display.green_led(0) is True
    feed(synthetic_payload(RPM, struct.pack("<f", value)), 1)
    assert display.green_led(1) is None
    assert display.green_led_basis(1) is None
    feed(RPM, 2)
    assert display.green_led(2) is True


def test_neighboring_status_and_unobserved_valves_are_not_admitted(stream, context):
    display, feed = stream
    feed(b"".join(context), 0)
    assert display.green_led(0) is True
    word = int.from_bytes(context[1][8:-2], "little")
    feed(synthetic_payload(STATUS, (word ^ 1).to_bytes(4, "little")), 1)
    assert display.green_led(1) is None
    feed(context[1], 2)
    assert display.green_led(2) is True
    feed(VALVES_25, 3)
    assert display.green_led(3) is None
    feed(context[2], 4)
    assert display.green_led(4) is True


def test_off_mode_changes_and_reset_cannot_reuse_the_previous_reference(
    stream, context
):
    display, feed = stream
    feed(b"".join(context), 0)
    assert display.green_led(0) is True
    feed(MODE + DARK_STATUS, 1)
    assert display.green_led(1) is False
    assert display.green_led_basis(1) == "display_reference"
    feed(b"".join(context), 2)
    assert display.green_led(2) is True
    feed(ECO_SUMMER, 3)
    assert display.green_led(3) is None
    feed(context[0], 4)
    assert display.green_led(4) is None
    feed(context[1], 5)
    assert display.green_led(5) is True
    display.reset()
    assert display.green_led(5) is None
    feed(context[2] + RPM, 6)
    assert display.green_led(6) is None
    feed(context[0] + context[1], 7)
    assert display.green_led(7) is True


def test_p2_variant_changes_forget_the_old_source_snapshot(stream, context):
    display, feed = stream
    feed(b"".join(context), 0)
    assert display.green_led(0) is True
    display.configure_p2_reference(False)
    feed(b"".join(context), 1)
    assert display.green_led(1) is None
    display.configure_p2_reference(True)
    assert display.green_led(1) is None
    feed(b"".join(context), 2)
    assert display.green_led(2) is True


@pytest.mark.parametrize(
    "source_index", range(4), ids=("mode", "status", "valves", "rpm")
)
def test_nonmonotonic_receipt_cannot_refresh_a_reference(stream, context, source_index):
    display, feed = stream
    feed(b"".join(context), 10)
    assert display.green_led(10) is True
    feed(context[source_index], 9)
    assert display.green_led(9) is None
    assert display.green_led_basis(9) is None
    feed(b"".join(context), 11)
    assert display.green_led(11) is True


def test_led_heating_and_fan_have_independently_confirmed_contexts(stream, context):
    display, feed = stream
    morning = context[1] == STATUS_12930092 and context[2] == VALVES
    stage_two = morning or (context[1] == STATUS_12930080 and context[2] == VALVES)
    comfort_defrost = context[:3] in (
        (COMFORT, STATUS_1A930090, VALVES_A7),
        (COMFORT, STATUS_1A130090, VALVES_A7),
    )
    comfort_stage_three = comfort_defrost or context[:3] in (
        (COMFORT, STATUS_1A110080, VALVES),
        (COMFORT, STATUS_1A130090, VALVES),
    )
    fan = None
    if stage_two:
        fan = 2
    elif context[1] == STATUS_1A930082 or comfort_stage_three:
        fan = 3
    operating_field = "heating" if morning else None
    if context in (WINTER_RUNNING_BLANK, COMFORT_RUNNING_BLANK):
        operating_field = "blank"
    for at in (0, 5, 10, 15):
        feed(b"".join(context), at)
        assert display.green_led(at) is True
        assert display.value(at) == (operating_field if at == 15 else None)
        assert display.fan_level(at) == fan
    if morning:
        assert display.value(22) == "heating"
        assert display.value(22.000001) is None
    if stage_two or comfort_stage_three:
        assert display.fan_level(22) == fan
        assert display.fan_level(22.000001) is None
        assert display.green_led(23) is True
        expected = True if context in COMFORT_LED_GAP_CONTEXTS else None
        assert display.green_led(23.000001) is expected


async def test_ha_receiver_publishes_the_references_and_invalidates_on_disconnect(
    hass, frames
):
    loop = asyncio.get_running_loop()
    start = float(int(loop.time()))
    clock = SimpleNamespace(now=start)
    reader = asyncio.StreamReader()
    reader.feed_data(frames["0xe1"])

    @asynccontextmanager
    async def receiver(*args):
        yield reader

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="PROXON",
        unique_id="observed-led-gaps",
        data={"host": "gateway.test", "port": 4196, "profile": PROFILE},
        options={CONF_P2_REFERENCE_DISPLAY: True},
    )
    entry.add_to_hass(hass)
    registered = er.async_get(hass).async_get_or_create(
        "binary_sensor",
        DOMAIN,
        "observed-led-gaps_bde_green_led",
        config_entry=entry,
        disabled_by=None,
    )
    sensor_entities = {
        key: er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            f"observed-led-gaps_{key}",
            config_entry=entry,
            disabled_by=None,
        )
        for key in ("bde_operating_display", "controller_fan_level")
    }

    async def receive_at(elapsed: float, data: bytes, expected: str) -> None:
        clock.now = start + elapsed
        reader.feed_data(data)
        await hass.async_block_till_done()
        assert hass.states.is_state(registered.entity_id, expected)

    with (
        patch("custom_components.proxon_hesp.coordinator.open_receiver", receiver),
        patch(
            "custom_components.proxon_hesp.coordinator.time",
            SimpleNamespace(monotonic=lambda: clock.now),
        ),
        patch(
            "custom_components.proxon_hesp.binary_sensor.time",
            SimpleNamespace(monotonic=lambda: clock.now),
        ),
        patch.object(loop, "time", lambda: clock.now),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        for at, context in enumerate(OBSERVED_CONTEXTS[:4], start=1):
            await receive_at(at, b"".join(context), "on")
            state = hass.states.get(registered.entity_id)
            assert state.attributes["state_basis"] == "display_reference"
            assert not state.attributes.get("assumed_state", False)
        await receive_at(5, VALVES_25, "unavailable")
        await receive_at(6, b"".join(OBSERVED_CONTEXTS[0]), "on")
        fan_id = sensor_entities["controller_fan_level"].entity_id
        assert hass.states.is_state(fan_id, "2")
        assert hass.states.is_state(
            sensor_entities["bde_operating_display"].entity_id, "unmapped"
        )
        await receive_at(6.5, VALVES_A7, "unavailable")
        assert hass.states.is_state(fan_id, "unavailable")
        await receive_at(7, DARK_STATUS + VALVES, "off")
        await receive_at(8, STATUS_12930080, "on")
        await receive_at(9, MODE + STATUS_12930092 + VALVES_A7 + RPM, "on")
        await receive_at(10, VALVES, "on")
        for at in range(15, 111, 5):
            await receive_at(at, b"".join(OBSERVED_CONTEXTS[3]), "on")
            state = hass.states.get(registered.entity_id)
            assert state.attributes["state_basis"] == "display_reference"
            assert not state.attributes.get("assumed_state", False)
            assert hass.states.is_state(
                sensor_entities["controller_fan_level"].entity_id, "2"
            )
            assert hass.states.is_state(
                sensor_entities["bde_operating_display"].entity_id,
                "heating" if at >= 25 else "qualifying",
            )
        await receive_at(112, VALVES_A7, "on")
        assert hass.states.is_state(
            sensor_entities["bde_operating_display"].entity_id, "heating"
        )
        await receive_at(113, b"".join(OBSERVED_CONTEXTS[4]), "on")
        await receive_at(114, VALVES_A7, "on")
        assert hass.states.get(registered.entity_id).attributes["state_basis"] == (
            "display_reference"
        )
        assert hass.states.is_state(
            sensor_entities["bde_operating_display"].entity_id, "unmapped"
        )
        assert hass.states.is_state(
            sensor_entities["controller_fan_level"].entity_id, "unavailable"
        )
        for at, context in enumerate(OBSERVED_CONTEXTS[6:], start=115):
            await receive_at(at, b"".join(context), "on")
            state = hass.states.get(registered.entity_id)
            assert state.attributes["state_basis"] == "display_reference"
            assert not state.attributes.get("assumed_state", False)
            assert hass.states.is_state(
                sensor_entities["bde_operating_display"].entity_id,
                "qualifying"
                if context in (WINTER_RUNNING_BLANK, COMFORT_RUNNING_BLANK)
                else "unmapped",
            )
        for delta in (1, 6, 11, 16):
            await receive_at(at + delta, b"".join(WINTER_RUNNING_BLANK), "on")
            assert hass.states.is_state(
                sensor_entities["bde_operating_display"].entity_id,
                "blank" if delta == 16 else "qualifying",
            )
        await receive_at(at + 17, b"".join(COMFORT_STOPPED), "off")
        assert hass.states.get(registered.entity_id).attributes["state_basis"] == (
            "display_reference"
        )
        assert hass.states.is_state(
            sensor_entities["controller_fan_level"].entity_id, "3"
        )
        await receive_at(at + 18, STATUS_1A130080 + VALVES + RPM, "on")
        await receive_at(at + 19, STATUS_1A130090, "on")
        assert hass.states.is_state(fan_id, "3")
        await receive_at(at + 20, b"".join(COMFORT_RUNNING_BLANK), "on")
        assert hass.states.is_state(fan_id, "3")
        display_id = sensor_entities["bde_operating_display"].entity_id
        assert hass.states.is_state(display_id, "qualifying")
        for delta in (25, 30, 35):
            await receive_at(at + delta, b"".join(COMFORT_RUNNING_BLANK), "on")
            assert hass.states.is_state(
                display_id, "blank" if delta == 35 else "qualifying"
            )
        await receive_at(at + 36, VALVES, "on")
        assert hass.states.is_state(fan_id, "3")
        assert hass.states.is_state(display_id, "unmapped")
        await receive_at(at + 37, VALVES_C7, "on")
        state = hass.states.get(registered.entity_id)
        assert state.attributes["state_basis"] == "inferred_continuity"
        assert state.attributes["assumed_state"] is True
        await receive_at(at + 38, VALVES_A7, "on")
        assert hass.states.get(registered.entity_id).attributes["state_basis"] == (
            "display_reference"
        )
        runtime = entry.runtime_data
        assert runtime.bde_display.green_led_expires_at == start + at + 43
        clock.now = start + at + 43.01
        await asyncio.sleep(0)
        await hass.async_block_till_done()
        state = hass.states.get(registered.entity_id)
        assert state.state == "on"
        assert state.attributes["state_basis"] == "inferred_continuity"
        assert state.attributes["assumed_state"] is True
        assert runtime.bde_display.green_led_expires_at == start + at + 47
        await receive_at(
            at + 44, COMFORT + STATUS_22100080 + VALVES_25 + STOPPED, "off"
        )
        await receive_at(at + 45, b"".join(COMFORT_STOPPED), "off")
        await receive_at(at + 50, b"".join(COMFORT_STOPPED), "off")
        clock.now = start + at + 58.1
        await asyncio.sleep(0)
        await hass.async_block_till_done()
        state = hass.states.get(registered.entity_id)
        assert state.state == "off"
        assert state.attributes["state_basis"] == "inferred_continuity"
        assert state.attributes["assumed_state"] is True
        assert runtime.bde_display.green_led_expires_at == start + at + 63
        reader.feed_eof()
        await hass.async_block_till_done()
        assert not runtime.connected
        assert hass.states.is_state(registered.entity_id, "unavailable")
        assert all(
            hass.states.is_state(entity.entity_id, "unavailable")
            for entity in sensor_entities.values()
        )
        assert runtime.diagnostics()["application_bytes_sent"] == 0
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert runtime.timer is None
