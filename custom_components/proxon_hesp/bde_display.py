"""Bounded BDE indications from fresh validated source frames."""

import math

from .const import FAN_CURVE_TOLERANCE, STALE_SECONDS
from .hesp.decoder import (
    BDE_BOOST_KEY,
    BDE_DURATION_KEY,
    BDE_FAN_LEVELS,
    BDE_MODE_KEY,
    BDE_MODES,
    BDE_PRESET_MENU,
    BDE_TARGET_KEY,
    BDE_TARGETS,
    Reading,
    known_preset,
)
from .hesp.p2_fan_reference import (
    MAX_COMPLETE_FAN_SOURCE_AGE,
    MAX_SOURCE_AGE,
    P2_CONTEXT_CONTROLLER_FAN_LEVELS,
    P2_CONTROLLER_FAN_LEVELS,
)

SETTING_READBACKS = {
    BDE_DURATION_KEY: "minutes",
    BDE_MODE_KEY: "mode",
    BDE_TARGET_KEY: "temperature_c",
}

SOURCE_KEYS = {
    "operating_mode": "operating_mode",
    "controller_fan_level": "raw_0208",
    "raw_006c": "raw_006c",
    "raw_051c": "compressor_rpm",
}
# LED-only tolerance for observed unchanged source intervals below eight seconds.
MAX_LED_SOURCE_AGE = 8.0
MAX_COMFORT_LED_SOURCE_AGE = 12.0
MAX_COMFORT_LED_VALVE_PULSE = 11.0
MAX_STOPPED_LED_MODE_HANDOFF = 3.0
# Bounded tolerance for observed Eco Winter poll intervals above six seconds.
MAX_WINTER_SOURCE_AGE = 7.0
MAX_COMFORT_DEFROST_FAN_SOURCE_AGE = 8.0
POST_DEFROST_FAN_HOLD_SECONDS = 1.0
STABILITY_SECONDS = 15.0
DISPLAY_STATES = (
    "heating",
    "blank",
    "cooling",
    "unmapped",
    "waiting_for_sources",
    "stale_sources",
    "qualifying",
)
# Only complete, independently display-backed contexts belong here.
HEATING_CONTEXTS = frozenset(
    {
        ("eco_winter", 0x82001312, 0x27),
        ("eco_winter", 0x8200131A, 0x27),
        ("eco_winter", 0x82009312, 0x27),
    }
)
# Additional complete references are limited to the selected P2 display.
P2_HEATING_CONTEXTS = frozenset(
    {
        ("eco_winter", 0x8200931A, 0x27),
        ("eco_winter", 0x92009312, 0xA7),
        ("eco_winter", 0x92009312, 0x27),
    }
)

BLANK_CONTEXT = ("eco_winter", 0x8000100A, 0x25)
P2_RUNNING_BLANK_CONTEXT = ("eco_winter", 0x8000931A, 0x27)
P2_COMFORT_BLANK_CONTEXT = ("comfort", 0x9000131A, 0xA7)
COOLING_CONTEXT = ("comfort", 0x80001522, 0x0227)


UPPER_GREEN_LED_CONTEXTS = {
    ("eco_winter", "0a100080"): False,
    ("eco_winter", "12130082"): True,
    ("eco_winter", "1a130082"): True,
    ("comfort", "1a130080"): True,
}
# Only these complete P2 references were observed dark at exactly zero rpm.
# Separate limits for the observed 12.366 s and 8.326 s refresh intervals.
STOPPED_LED_SOURCE_LIMITS = {
    ("comfort", "1a100080", "25000000"): 13.0,
    ("comfort", "22100080", "25000000"): 9.0,
}
STOPPED_GREEN_LED_CONTEXTS = frozenset(
    {
        *STOPPED_LED_SOURCE_LIMITS,
        ("comfort", "1a100080", "65000000"),
        ("comfort", "1a100080", "45000000"),
        ("eco_winter", "1a100080", "25000000"),
        ("eco_winter", "12100080", "25000000"),
        ("eco_winter", "1a100080", "65000000"),
        ("eco_winter", "1a100080", "45000000"),
    }
)
# These additional optical references include valves and positive compressor
# speed. Keep their complete contexts instead of generalizing a status bit.
CONTEXT_GREEN_LED_CONTEXTS = frozenset(
    {
        ("eco_winter", "12930082", "27000000"),
        ("eco_winter", "12110082", "27000000"),
        ("eco_winter", "1a930082", "27000000"),
        ("eco_winter", "12930092", "a7000000"),
        # Exact green-LED observations during reported availability gaps.
        ("eco_winter", "12930080", "27000000"),
        ("eco_winter", "12930082", "67000000"),
        ("eco_winter", "12930082", "47000000"),
        ("eco_winter", "12930092", "27000000"),
        # Continuous on observations paired with complete receiver captures.
        ("eco_winter", "1a930092", "27000000"),
        ("eco_winter", "1a930092", "a7000000"),
        # Direct continuous green-LED observation, 25–27 November 2026.
        ("eco_winter", "12930090", "27000000"),
        ("eco_winter", "12930090", "a7000000"),
        ("eco_winter", "12930090", "c7000000"),
        ("eco_winter", "12930090", "e7000000"),
        ("eco_winter", "1a930080", "27000000"),
        ("eco_winter", "12930092", "c7000000"),
        ("eco_winter", "12930092", "e7000000"),
        ("eco_winter", "1a930082", "67000000"),
        ("eco_winter", "1a930092", "47000000"),
        ("eco_winter", "1a930092", "67000000"),
        ("eco_winter", "1a930092", "e7000000"),
        ("comfort", "1a930080", "27000000"),
        ("comfort", "1a930080", "47000000"),
        ("comfort", "1a930080", "67000000"),
        ("comfort", "1a930090", "27000000"),
        ("comfort", "1a930090", "a7000000"),
        ("comfort", "1a930090", "c7000000"),
        ("comfort", "1a930090", "e7000000"),
        ("comfort", "1a130090", "27000000"),
        ("comfort", "1a130090", "a7000000"),
        # Continuous P2 LED observation with complete paired receive frames.
        ("eco_winter", "1a930090", "27000000"),
        ("eco_winter", "1a930090", "a7000000"),
        ("comfort", "1a110080", "27000000"),
        ("comfort", "1a110090", "27000000"),
        ("comfort", "1a110090", "a7000000"),
        ("comfort", "1ad30080", "27010000"),
        ("comfort", "1ad30090", "27000000"),
        ("comfort", "1ad30090", "a7000000"),
        ("comfort", "22930080", "27000000"),
        # Two separate optical Stove references with PTC displayed On/Off.
        ("stove", "1a930080", "27000000"),
    }
)
# Explicit continuity assumption, not an independently observed LED mapping.
INFERRED_GREEN_LED_CONTEXTS = frozenset(
    {("eco_winter", "1a130092"), ("eco_winter", "12130092")}
)
COMFORT_GREEN_LED_SOURCE_GRACE_CONTEXTS = frozenset(
    {
        ("comfort", "1a930080", "27000000"),
        ("comfort", "1a130090", "a7000000"),
        ("comfort", "1a130080", "27000000"),
    }
)
COMFORT_GREEN_LED_PULSE_ANCHORS = frozenset(
    {("comfort", "1a130090", "27000000"), ("comfort", "1a130090", "a7000000")}
)
COMFORT_GREEN_LED_PULSE_CONTEXTS = frozenset(
    ("comfort", "1a130090", valve)
    for valve in ("47000000", "67000000", "c7000000", "e7000000")
)
COMFORT_GREEN_LED_CONTINUITY_CONTEXTS = (
    COMFORT_GREEN_LED_SOURCE_GRACE_CONTEXTS
    | COMFORT_GREEN_LED_PULSE_ANCHORS
    | COMFORT_GREEN_LED_PULSE_CONTEXTS
)
MODE_STATUS_SOURCE_KEYS = ("operating_mode", "raw_0208")
FAN_FEEDBACK_SIZES = {"fan_controls": 2, "fan_supply_curve": 4, "fan_extract_curve": 4}
# Preserve the existing generic-stage suppression outside the P2 option.
# New P2 contexts must never change this fallback for other installations.
LEGACY_WINTER_FAN_WORDS = frozenset({"1a130092", "1a930082", "12930080", "12930092"})
P2_CONTEXT_FAN_WORDS = frozenset(
    status for _, status, _, _ in P2_CONTEXT_CONTROLLER_FAN_LEVELS
)
P2_FAN_MODE_STATUS = frozenset(
    {("eco_winter", status) for status in P2_CONTROLLER_FAN_LEVELS}
    | {(mode, status) for mode, status, _, _ in P2_CONTEXT_CONTROLLER_FAN_LEVELS}
)
COMFORT_DEFROST_FAN_WORDS = frozenset({"1a930090", "1a130090"})
COMFORT_STOP_TRANSITION_WORDS = frozenset({"1a110080", "1a120080"})
COMFORT_BOOST_WORD = "22930080"


class BdeDisplay:
    """Report observed BDE indications from validated sources.

    Only the decoder's validated-frame observer advances this tracker. Entity
    property reads cannot turn an unchanged cached snapshot into an indication.
    """

    def __init__(
        self,
        *,
        supports_green_led: bool = False,
        p2_reference: bool = False,
    ) -> None:
        self._p2_reference = p2_reference
        self._sources_since_mode_change: set[str] = set()
        self._supports_green_led = supports_green_led
        self._sources: dict[str, tuple[Reading, float]] = {}
        self._source_expiry: float | None = None
        self._green_led: tuple[bool, float, float] | None = None
        self._green_led_basis: str | None = None
        self._green_led_reference_expiry: float | None = None
        self._stopped_led_since: float | None = None
        self._comfort_green_led_context: tuple[str, str, str] | None = None
        self._comfort_green_led_pulse_expiry: float | None = None
        self._led_on_continuity = False
        self._led_status_current = False
        self._fan_level_status_confirmed = False
        self._fan_feedback: dict[str, tuple[tuple[float, ...], float]] = {}
        self._boost: tuple[bool, float] | None = None
        self._boost_readback: tuple[bool, float] | None = None
        self._fan_readbacks: dict[str, tuple[int, float]] = {}
        self._preset_candidate: tuple[int, float] | None = None
        self._settings: dict[str, tuple[int | float | str, float]] = {}
        self._post_defrost_since: float | None = None
        self._post_defrost_fan_hold_until: float | None = None
        self.post_defrost_fan_expires_at: float | None = None
        self._comfort_fan: tuple[int, str, float] | None = None
        self._context: tuple[str, int, int] | None = None
        self._since: float | None = None
        self._qualified = False

    def configure_p2_reference(self, enabled: bool) -> bool:
        """Start a fresh observation when the selected BDE variant changes."""
        if enabled == self._p2_reference:
            return False
        self._p2_reference = enabled
        self.reset()
        return True

    def reset(self) -> None:
        """Forget both observations and stability across connection lifecycles."""
        self._sources.clear()
        self._source_expiry = None
        self._sources_since_mode_change.clear()
        self._reset_stability()
        self._green_led = None
        self._green_led_basis = None
        self._green_led_reference_expiry = None
        self._stopped_led_since = None
        self._comfort_green_led_context = None
        self._comfort_green_led_pulse_expiry = None
        self._led_on_continuity = False
        self._led_status_current = False
        self._fan_level_status_confirmed = False
        self._fan_feedback.clear()
        self._boost = None
        self._boost_readback = None
        self._fan_readbacks.clear()
        self._settings.clear()
        self._preset_candidate = None
        self._post_defrost_since = None
        self._post_defrost_fan_hold_until = None
        self.post_defrost_fan_expires_at = None
        self._comfort_fan = None

    def _reset_stability(self) -> None:
        self._context = None
        self._since = None
        self._qualified = False

    def boost_readback(self, now: float) -> dict[str, bool | int] | None:
        """A point-in-time panel reply, independent of the regular 01F8 flag."""
        if self._boost_readback is None:
            return None
        active, stamp = self._boost_readback
        age = now - stamp
        if not 0 <= age < STALE_SECONDS:
            return None
        return {"active": active, "age_seconds": int(age)}

    def fan_readback(self, key: str, now: float) -> dict[str, int] | None:
        """Return one independently timed observation, never a live fallback."""
        sample = self._fan_readbacks.get(key)
        if sample is None:
            return None
        level, stamp = sample
        age = now - stamp
        if not 0 <= age < STALE_SECONDS:
            return None
        return {"level": level, "age_seconds": int(age)}

    def setting_readback(self, key: str, now: float) -> dict | None:
        sample = self._settings.get(key)
        if sample is None:
            return None
        value, stamp = sample
        age = now - stamp
        if not 0 <= age < STALE_SECONDS:
            return None
        return {SETTING_READBACKS[key]: value, "age_seconds": int(age)}

    @property
    def preset_expires_at(self) -> float | None:
        sample = self._settings.get(BDE_DURATION_KEY) or self._preset_candidate
        return None if sample is None else sample[1] + STALE_SECONDS

    @property
    def target_expires_at(self) -> float | None:
        sample = self._settings.get(BDE_TARGET_KEY)
        return None if sample is None else sample[1] + STALE_SECONDS

    def preset_candidate(self, now: float) -> int | None:
        """A menu-shaped byte is not yet a qualified duration or a start."""
        if self._preset_candidate is not None:
            code, stamp = self._preset_candidate
            if 0 <= now - stamp < STALE_SECONDS:
                return code
        return None

    def observe(
        self,
        source: str,
        readings: list[Reading],
        now: float,
        *,
        preset_code: int | None = None,
    ) -> bool:
        """Accept one exact checksum-validated source frame in wire order."""
        if source in SETTING_READBACKS:
            value = next((r.value for r in readings if r.key == source), None)
            if source == BDE_DURATION_KEY:
                valid = type(value) is int and value in BDE_PRESET_MENU
                self._preset_candidate = (
                    (preset_code, now)
                    if self._p2_reference
                    and not valid
                    and type(preset_code) is int
                    and preset_code in BDE_PRESET_MENU
                    and not known_preset(preset_code)
                    else None
                )
            elif source == BDE_MODE_KEY:
                valid = type(value) is str and value in BDE_MODES.values()
            else:
                valid = type(value) is float and value in BDE_TARGETS
            if self._p2_reference and valid:
                self._settings[source] = (value, now)
            else:
                self._settings.pop(source, None)
            return False
        if source in BDE_FAN_LEVELS:
            # A rejected value clears only its own reply. Never refresh the
            # other two observations or affect regular 00E1 / 0208 evidence.
            value = next((r.value for r in readings if r.key == source), None)
            if (
                self._p2_reference
                and type(value) is int
                and value in BDE_FAN_LEVELS[source]
            ):
                self._fan_readbacks[source] = (value, now)
            else:
                self._fan_readbacks.pop(source, None)
            return False
        if source == BDE_BOOST_KEY:
            # A reserved payload invalidates the last observation immediately.
            # Never refresh _boost or influence the fan-level fallback here.
            value = next((r.value for r in readings if r.key == source), None)
            self._boost_readback = (
                (value, now) if self._p2_reference and type(value) is bool else None
            )
            return False
        if self._p2_reference and source == "intensive_ventilation":
            boost = next(
                (r.value for r in readings if r.key == "intensive_ventilation"), None
            )
            previous_boost = self._boost
            self._boost = (
                (boost, now)
                if type(boost) is bool
                and (previous_boost is None or now >= previous_boost[1])
                else None
            )
            if not self._boost_is(False, now):
                self._post_defrost_fan_hold_until = None
            recovery_changed = self._update_post_defrost_fan_level(now)
            comfort_changed = self._update_comfort_fan(now)
            return recovery_changed or comfort_changed
        if self._p2_reference and source in FAN_FEEDBACK_SIZES:
            previous_feedback = self._fan_feedback.pop(source, None)
            if len(readings) == FAN_FEEDBACK_SIZES[source]:
                self._fan_feedback[source] = (
                    tuple(item.value for item in readings),
                    now,
                )
            if source not in self._fan_feedback or (
                source == "fan_controls"
                and self._post_defrost_fan_hold_until is not None
                and not self._fan_feedback_matches(3, self._sources["raw_0208"][1], now)
            ):
                # Contradictory post-edge feedback revokes the short hold.
                self._post_defrost_fan_hold_until = None
            # Fully rejected feedback must withdraw the corroboration even
            # when the receive loop has no new typed readings to publish.
            changed = self._update_post_defrost_fan_level(now)
            comfort_changed = self._update_comfort_fan(now)
            return (
                changed
                or comfort_changed
                or (previous_feedback is not None and source not in self._fan_feedback)
            )
        key = SOURCE_KEYS.get(source)
        if key is None:
            return False
        was_qualified = self._qualified
        previous_context, previous_reason = self._evaluate_context(now)
        previous_display = self._operating_state(previous_context, previous_reason)
        previous_expiry = self._source_expiry
        previous_led = self._green_led[0] if self._green_led is not None else None
        previous_led_basis = self._green_led_basis
        previous_fan_level = self.fan_level(now)
        fan_deadline = self.fan_level_expires_at
        if fan_deadline is not None and now > fan_deadline:
            self._fan_level_status_confirmed = False
        if self.green_led(now) is None:
            self._led_on_continuity = False
        # Check the old snapshot before replacing anything: a new valid batch
        # must never bridge a period during which any source had expired.
        if previous_context is None:
            self._reset_stability()
        reading = next((item for item in readings if item.key == key), None)
        previous = self._sources.get(key)
        previous_from_current_mode = key in self._sources_since_mode_change
        if key == "operating_mode":
            mode_changed = (
                reading is None
                or previous is None
                or previous[0].value != reading.value
            )
            if mode_changed:
                self._sources_since_mode_change.clear()
            if mode_changed or not 0 <= now - previous[1] < STALE_SECONDS:
                self._fan_feedback.pop("fan_controls", None)
                self._clear_post_defrost_phase()
        if reading is None:
            # A valid frame with a rejected mode/RPM invalidates the old value.
            self._sources.pop(key, None)
            self._reset_stability()
        elif previous is not None and now < previous[1]:
            # Non-monotonic receipts cannot extend the proof window.
            self._reset_stability()
            reading = None
        else:
            self._sources[key] = (reading, now)
            if self._p2_reference and key != "operating_mode":
                self._sources_since_mode_change.add(key)
        if self._p2_reference and key == "raw_006c":
            self._update_post_defrost_phase(
                previous if previous_from_current_mode else None,
                reading,
                now,
                confirmed_stage_three=(
                    previous_fan_level == 3
                    and self._sources["raw_0208"][0].value == "1a930090"
                ),
            )
        if (
            key == "raw_0208"
            and self._post_defrost_since is not None
            and (reading is None or reading.value != "1a930090")
        ):
            self._clear_post_defrost_phase()
        if key == "compressor_rpm" and (reading is None or reading.value <= 0):
            self._post_defrost_fan_hold_until = None
        post_defrost_changed = self._update_post_defrost_fan_level(now)
        comfort_fan_changed = self._update_comfort_fan(now)
        context, reason = self._evaluate_context(now)
        if reading is not None:
            if context is None:
                self._reset_stability()
            elif context != self._context:
                same_qualified_heating = (
                    self._qualified
                    and self._is_heating_context(self._context)
                    and self._is_heating_context(context)
                )
                if not same_qualified_heating:
                    self._reset_stability()
                    self._since = now
                self._context = context
            elif self._since is not None and now - self._since >= STABILITY_SECONDS:
                self._qualified = True
        self._source_expiry = None
        if len(self._sources) == len(SOURCE_KEYS):
            deadline = (
                min(stamp for _, stamp in self._sources.values())
                + self._source_max_age()
            )
            if now <= deadline:
                self._source_expiry = deadline
        if self._p2_reference and key in MODE_STATUS_SOURCE_KEYS:
            self._update_fan_level_context(key, previous, reading, now)
        if (
            self._p2_reference
            and self._supports_green_led
            and key in (*MODE_STATUS_SOURCE_KEYS, "compressor_rpm", "raw_006c")
        ):
            self._update_green_led(key, previous, reading, now)
        return (
            self._qualified != was_qualified
            or self._operating_state(context, reason) != previous_display
            or (previous_expiry is not None and now > previous_expiry)
            or self.green_led(now) != previous_led
            or self._green_led_basis != previous_led_basis
            or self.fan_level(now) != previous_fan_level
            or post_defrost_changed
            or comfort_fan_changed
        )

    def _clear_post_defrost_phase(self) -> None:
        self._post_defrost_since = None
        self._post_defrost_fan_hold_until = None

    def _update_post_defrost_phase(
        self,
        previous: tuple[Reading, float] | None,
        reading: Reading | None,
        now: float,
        *,
        confirmed_stage_three: bool,
    ) -> None:
        if (
            reading is None
            or reading.value != "27000000"
            or previous is None
            or not 0 <= now - previous[1] <= MAX_COMPLETE_FAN_SOURCE_AGE
        ):
            self._clear_post_defrost_phase()
        elif previous[0].value == "a7000000":
            self._post_defrost_since = now
            # The valve reply can precede both responses needed to join the
            # new phase. Keep the just-confirmed stage while that batch arrives.
            self._post_defrost_fan_hold_until = (
                now + POST_DEFROST_FAN_HOLD_SECONDS
                if confirmed_stage_three and self._boost_is(False, now)
                else None
            )
        elif previous[0].value != "27000000":
            self._clear_post_defrost_phase()

    def _update_post_defrost_fan_level(self, now: float) -> bool:
        deadline = self.post_defrost_fan_expires_at
        self.post_defrost_fan_expires_at = self._post_defrost_fan_deadline(now)
        return (deadline is None) != (self.post_defrost_fan_expires_at is None)

    def _post_defrost_fan_deadline(self, now: float) -> float | None:
        since = self._post_defrost_since
        if (
            since is None
            or len(self._sources) != len(SOURCE_KEYS)
            or self._boost_is(True, now)
        ):
            return None
        mode, _ = self._sources["operating_mode"]
        status, status_at = self._sources["raw_0208"]
        valve, _ = self._sources["raw_006c"]
        rpm, _ = self._sources["compressor_rpm"]
        controls = self._fan_feedback.get("fan_controls")
        # An identical status and valve pair also occurs before defrost,
        # when the measured drives can split away from the stage-3 curves.
        if (
            (mode.value, status.value, valve.value)
            != ("comfort", "1a930090", "27000000")
            or not {"raw_0208", "compressor_rpm"} <= self._sources_since_mode_change
            or status_at < since
            or not 0 < rpm.value <= 10000
            or controls is None
            or controls[1] < since
            or not self._fan_feedback_matches(3, status_at, now)
        ):
            return None
        receipts = [stamp for _, stamp in self._sources.values()] + [controls[1]]
        control_deadline = self._comfort_defrost_fan_source_deadline(min(receipts))
        curve_deadline = (
            min(
                self._fan_feedback[key][1]
                for key in ("fan_supply_curve", "fan_extract_curve")
            )
            + STALE_SECONDS
        )
        deadline = min(control_deadline, curve_deadline)
        return deadline if max(receipts) <= now <= deadline else None

    def _boost_is(self, active: bool, now: float) -> bool:
        return (
            self._boost is not None
            and self._boost[0] is active
            and 0 <= now - self._boost[1] < STALE_SECONDS
        )

    def _comfort_defrost_fan_source_deadline(self, oldest: float) -> float:
        deadline = oldest + MAX_COMPLETE_FAN_SOURCE_AGE
        if self._boost is not None and not self._boost[0]:
            return max(
                deadline,
                min(
                    oldest + MAX_COMFORT_DEFROST_FAN_SOURCE_AGE,
                    self._boost[1] + STALE_SECONDS,
                ),
            )
        return deadline

    def _comfort_fan_candidate(self, now: float) -> tuple[int, str, float] | None:
        """Corroborate only the recorded Comfort words and the bounded exit."""
        if (
            not self._p2_reference
            or self._boost is None
            or not self._boost_is(self._boost[0], now)
            or len(self._sources) != len(SOURCE_KEYS)
            or not {"raw_0208", "raw_006c", "compressor_rpm"}
            <= self._sources_since_mode_change
        ):
            return None
        mode, _ = self._sources["operating_mode"]
        status, status_at = self._sources["raw_0208"]
        valve, _ = self._sources["raw_006c"]
        rpm, _ = self._sources["compressor_rpm"]
        if mode.value != "comfort" or valve.value != "27000000":
            return None
        receipts = [stamp for _, stamp in self._sources.values()]
        deadline = min(
            min(receipts) + MAX_COMPLETE_FAN_SOURCE_AGE, self._boost[1] + STALE_SECONDS
        )
        if not max(receipts) <= now <= deadline:
            return None
        if self._boost[0] and status.value == COMFORT_BOOST_WORD:
            level = 4
        elif (
            not self._boost[0]
            and status.value in COMFORT_STOP_TRANSITION_WORDS
            and rpm.value == 0
        ):
            level = 3
        elif (
            not self._boost[0]
            and status.value == "1a930090"
            and 0 < rpm.value <= 10000
            and self._post_defrost_fan_hold_until is not None
            and now <= self._post_defrost_fan_hold_until
        ):
            return (
                3,
                "inferred_continuity",
                min(deadline, self._post_defrost_fan_hold_until),
            )
        else:
            return None
        if not self._fan_feedback_matches(level, status_at, now):
            return None
        deadline = min(
            deadline,
            self._fan_feedback["fan_controls"][1] + MAX_COMPLETE_FAN_SOURCE_AGE,
            *(
                self._fan_feedback[key][1] + STALE_SECONDS
                for key in ("fan_supply_curve", "fan_extract_curve")
            ),
        )
        return (level, "derived_status_word", deadline) if now <= deadline else None

    def _update_comfort_fan(self, now: float) -> bool:
        previous = (
            self._comfort_fan[:2] if self._comfort_fan is not None else (None, None)
        )
        self._comfort_fan = self._comfort_fan_candidate(now)
        return self.comfort_fan_level(now) != previous

    @property
    def comfort_fan_expires_at(self) -> float | None:
        return self._comfort_fan[2] if self._comfort_fan is not None else None

    def comfort_fan_level(self, now: float) -> tuple[int | None, str | None]:
        """Return the additional P2 stage and how it was inferred while fresh."""
        if self._comfort_fan is not None:
            stage, basis, deadline = self._comfort_fan
            if now <= deadline:
                return stage, basis
        return None, None

    def post_defrost_fan_level(self, now: float) -> int | None:
        """Return the corroborated recovery stage during the fresh context."""
        if (
            self.post_defrost_fan_expires_at is not None
            and now <= self.post_defrost_fan_expires_at
        ):
            return 3
        return None

    def _update_fan_level_context(
        self,
        key: str,
        previous: tuple[Reading, float] | None,
        reading: Reading | None,
        now: float,
    ) -> None:
        if key == "raw_0208":
            mode = self._sources.get("operating_mode")
            self._fan_level_status_confirmed = (
                reading is not None
                and mode is not None
                and (mode[0].value, reading.value) in P2_FAN_MODE_STATUS
                and 0 <= now - mode[1] <= self._fan_level_source_max_age(now)
            )
        elif key == "operating_mode" and (
            reading is None
            or previous is None
            or reading.value != previous[0].value
            or not 0 <= now - previous[1] <= self._fan_level_source_max_age(now)
        ):
            self._fan_level_status_confirmed = False

    def _is_comfort_defrost_fan_context(self) -> bool:
        return (
            self._sources["operating_mode"][0].value == "comfort"
            and self._sources["raw_0208"][0].value in COMFORT_DEFROST_FAN_WORDS
            and (valve := self._sources.get("raw_006c")) is not None
            and valve[0].value == "a7000000"
        )

    def _fan_level_source_max_age(self, now: float) -> float:
        status = self._sources.get("raw_0208")
        if status is None or status[0].value not in P2_CONTEXT_FAN_WORDS:
            return MAX_SOURCE_AGE
        if self._boost_is(False, now) and self._is_comfort_defrost_fan_context():
            return MAX_COMFORT_DEFROST_FAN_SOURCE_AGE
        return MAX_COMPLETE_FAN_SOURCE_AGE

    def _is_heating_context(self, context: tuple[str, int, int] | None) -> bool:
        return context in HEATING_CONTEXTS or (
            self._p2_reference and context in P2_HEATING_CONTEXTS
        )

    def _source_max_age(self) -> float:
        mode = self._sources.get("operating_mode")
        return (
            MAX_WINTER_SOURCE_AGE
            if mode is not None and mode[0].value == "eco_winter"
            else MAX_SOURCE_AGE
        )

    def _valid_context(self, now: float) -> tuple[str, int, int] | None:
        return self._evaluate_context(now)[0]

    def _evaluate_context(
        self, now: float
    ) -> tuple[tuple[str, int, int] | None, str | None]:
        """Return the admitted context or the reason an indication is pending."""
        if len(self._sources) != len(SOURCE_KEYS):
            return None, "waiting_for_sources"
        stamps = [stamp for _, stamp in self._sources.values()]
        max_age = self._source_max_age()
        if any(not 0 <= now - stamp <= max_age for stamp in stamps):
            return None, "stale_sources"
        mode = self._sources["operating_mode"][0].value
        status = self._sources["raw_0208"][0].value
        valves = self._sources["raw_006c"][0].value
        rpm = self._sources["compressor_rpm"][0].value
        if not isinstance(mode, str) or type(rpm) not in (int, float):
            return None, "waiting_for_sources"
        if not 0 <= rpm <= 10000 or not math.isfinite(rpm):
            return None, "waiting_for_sources"
        if not isinstance(status, str) or not isinstance(valves, str):
            return None, "waiting_for_sources"
        if len(status) != 8 or len(valves) != 8:
            return None, "waiting_for_sources"
        try:
            context = (
                mode,
                int.from_bytes(bytes.fromhex(status), "little"),
                int.from_bytes(bytes.fromhex(valves), "little"),
            )
        except ValueError:
            return None, "waiting_for_sources"
        if self._is_heating_context(context) and rpm > 0:
            return context, None
        if self._p2_reference and context == P2_RUNNING_BLANK_CONTEXT and rpm > 0:
            return context, None
        if (
            self._p2_reference
            and context in (COOLING_CONTEXT, P2_COMFORT_BLANK_CONTEXT)
            and rpm > 0
        ):
            if len(self._sources_since_mode_change) == len(SOURCE_KEYS) - 1:
                return context, None
            return None, "waiting_for_sources"
        if context == BLANK_CONTEXT and rpm == 0:
            return context, None
        return None, "unmapped"

    @property
    def expires_at(self) -> float | None:
        """Next source deadline, including contexts without a display label."""
        return self._source_expiry

    def value(self, now: float) -> str | None:
        """Recheck availability between expiry callbacks without advancing state."""
        if (
            self._qualified
            and (context := self._valid_context(now)) is not None
            and context == self._context
        ):
            return self._label(context)
        return None

    def operating_state(self, now: float) -> str:
        """Expose a qualified label or explain why the display is unknown."""
        return self._operating_state(*self._evaluate_context(now))

    def _operating_state(
        self, context: tuple[str, int, int] | None, reason: str | None
    ) -> str:
        if context is None:
            return reason or "waiting_for_sources"
        if not self._qualified or context != self._context:
            return "qualifying"
        return self._label(context)

    @staticmethod
    def _label(context: tuple[str, int, int]) -> str:
        if context in (
            BLANK_CONTEXT,
            P2_RUNNING_BLANK_CONTEXT,
            P2_COMFORT_BLANK_CONTEXT,
        ):
            return "blank"
        if context == COOLING_CONTEXT:
            return "cooling"
        return "heating"

    def _update_green_led(
        self,
        key: str,
        previous: tuple[Reading, float] | None,
        reading: Reading | None,
        now: float,
    ) -> None:
        old_context = (
            self._comfort_green_led_context if self.green_led(now) is True else None
        )
        old_reference = self.green_led_basis(now) == "display_reference"
        old_pulse_expiry = self._comfort_green_led_pulse_expiry
        old_off = self._green_led if self.green_led(now) is False else None
        off_since = self._stopped_led_since
        if (
            old_off is None
            or previous is None
            or reading is None
            or previous[0].value != reading.value
        ):
            off_since = None
        old_deadline = self.green_led_expires_at
        self._stopped_led_since = None
        self._green_led_reference_expiry = None
        self._comfort_green_led_context = None
        self._comfort_green_led_pulse_expiry = None
        # A mode change must be followed by a new status receipt. In
        # particular, switching back cannot revive the old mode's LED state.
        if key == "raw_0208":
            self._led_status_current = reading is not None
        elif key == "operating_mode" and (
            reading is None
            or (previous is not None and previous[0].value != reading.value)
        ):
            self._led_status_current = False
            self._led_on_continuity = False
        self._green_led = None
        self._green_led_basis = None
        if not self._led_status_current:
            self._led_on_continuity = False
            if old_off is not None and old_deadline is not None and reading is not None:
                self._hold_stopped_led_on_mode_change(
                    key, previous, old_reference, old_deadline, now
                )
            return
        mode = self._sources.get("operating_mode")
        status = self._sources.get("raw_0208")
        if mode is None or status is None:
            self._led_on_continuity = False
            return
        context = mode[0].value, status[0].value
        state = UPPER_GREEN_LED_CONTEXTS.get(context)
        rpm = self._sources.get("compressor_rpm")
        fresh_rpm = (
            rpm is not None
            and isinstance(rpm[0].value, (int, float))
            and not isinstance(rpm[0].value, bool)
            and math.isfinite(rpm[0].value)
            and 0 <= rpm[0].value <= 10000
            and 0 <= now - rpm[1] <= MAX_LED_SOURCE_AGE
        )
        positive_rpm = fresh_rpm and rpm[0].value > 0
        latest = max(mode[1], status[1])
        deadline = min(mode[1], status[1]) + MAX_LED_SOURCE_AGE
        basis = "display_reference"
        valves = self._sources.get("raw_006c")
        if (
            state is None
            and fresh_rpm
            and valves is not None
            and 0 <= now - valves[1] <= MAX_LED_SOURCE_AGE
        ):
            complete_context = (*context, valves[0].value)
            if positive_rpm and complete_context in CONTEXT_GREEN_LED_CONTEXTS:
                state = True
            elif rpm[0].value == 0 and complete_context in STOPPED_GREEN_LED_CONTEXTS:
                state = False
            if state is not None:
                latest = max(latest, rpm[1], valves[1])
                deadline = min(
                    deadline,
                    rpm[1] + MAX_LED_SOURCE_AGE,
                    valves[1] + MAX_LED_SOURCE_AGE,
                )
        if state is None and context in INFERRED_GREEN_LED_CONTEXTS:
            if self._led_on_continuity and positive_rpm:
                latest = max(latest, rpm[1])
                deadline = min(deadline, rpm[1] + MAX_LED_SOURCE_AGE)
                state = True
                basis = "inferred_continuity"
        if state is not None and latest <= now <= deadline:
            self._green_led = state, latest, deadline
            self._green_led_basis = basis
            self._led_on_continuity = (
                state and mode[0].value == "eco_winter" and positive_rpm
            )
        else:
            self._led_on_continuity = False
        if context[0] == "comfort":
            self._continue_comfort_green_led(
                old_context, old_reference, old_pulse_expiry, now
            )

            if reading is not None and valves is not None and rpm is not None:
                limit = STOPPED_LED_SOURCE_LIMITS.get((*context, valves[0].value))
                if limit and type(rpm[0].value) in (int, float) and rpm[0].value == 0:
                    self._continue_stopped_led(off_since, old_off, limit)

    def _continue_stopped_led(
        self,
        since: float | None,
        old_off: tuple[bool, float, float] | None,
        limit: float,
    ) -> None:
        """Extend only an unchanged Comfort reference seen for two full cycles."""
        if self._green_led is not None:
            _, latest, deadline = self._green_led
            self._stopped_led_since = latest if since is None else since
            oldest = min(stamp for _, stamp in self._sources.values())
            if since is not None and oldest > since:
                self._green_led_reference_expiry = deadline
                self._green_led = False, latest, oldest + limit
        elif since is not None and old_off is not None:
            # Partial refreshes must never slide the last complete deadline.
            self._stopped_led_since = since
            self._green_led = old_off
            self._green_led_basis = "inferred_continuity"

    def _hold_stopped_led_on_mode_change(
        self,
        key: str,
        previous: tuple[Reading, float] | None,
        old_reference: bool,
        deadline: float,
        now: float,
    ) -> None:
        """Bridge just the staggered receipts of the observed level-3 handoff."""
        if len(self._sources) != len(SOURCE_KEYS):
            return
        mode = self._sources["operating_mode"][0].value
        valves = self._sources["raw_006c"][0].value
        rpm = self._sources["compressor_rpm"][0].value
        if (
            self._sources["raw_0208"][0].value != "1a100080"
            or type(rpm) not in (int, float)
            or rpm != 0
            or valves not in ("25000000", "65000000")
        ):
            return
        if (
            key == "operating_mode"
            and previous is not None
            and previous[0].value != mode
        ):
            if (
                not old_reference
                or {previous[0].value, mode} != {"comfort", "eco_winter"}
                or valves != "25000000"
            ):
                return
            deadline = min(deadline, now + MAX_STOPPED_LED_MODE_HANDOFF)
        elif old_reference:
            return
        self._green_led = False, now, deadline
        self._green_led_basis = "inferred_continuity"

    def _continue_comfort_green_led(
        self,
        old_context: tuple[str, str, str] | None,
        old_reference: bool,
        old_pulse_expiry: float | None,
        now: float,
    ) -> None:
        if len(self._sources) != len(SOURCE_KEYS):
            return
        mode, mode_at = self._sources["operating_mode"]
        status, status_at = self._sources["raw_0208"]
        valves, valves_at = self._sources["raw_006c"]
        rpm, rpm_at = self._sources["compressor_rpm"]
        if type(rpm.value) not in (int, float) or not 0 < rpm.value <= 10000:
            return
        context = (mode.value, status.value, valves.value)
        if context not in COMFORT_GREEN_LED_CONTINUITY_CONTEXTS:
            return
        latest = max(mode_at, status_at, valves_at, rpm_at)
        oldest = min(mode_at, status_at, valves_at, rpm_at)
        fresh = latest <= now <= oldest + MAX_LED_SOURCE_AGE
        if context in COMFORT_GREEN_LED_PULSE_CONTEXTS:
            # A different pulse word or a repeated receipt cannot restart the
            # grace period. A stopped compressor or lost source clears it.
            if old_context in COMFORT_GREEN_LED_PULSE_ANCHORS and old_reference:
                pulse_expiry = valves_at + MAX_COMFORT_LED_VALVE_PULSE
            elif old_context in COMFORT_GREEN_LED_PULSE_CONTEXTS:
                pulse_expiry = old_pulse_expiry
            else:
                return
            if not fresh or pulse_expiry is None or now > pulse_expiry:
                return
            self._comfort_green_led_pulse_expiry = pulse_expiry
            self._comfort_green_led_context = context
            deadline = min(oldest + MAX_LED_SOURCE_AGE, pulse_expiry)
            self._green_led = True, latest, deadline
            self._green_led_basis = "inferred_continuity"
            return

        if fresh and self._green_led is not None and self._green_led[0] is True:
            self._comfort_green_led_context = context
        if context not in COMFORT_GREEN_LED_SOURCE_GRACE_CONTEXTS:
            return
        grace_expiry = oldest + MAX_COMFORT_LED_SOURCE_AGE
        if not (latest <= now <= grace_expiry):
            return
        if self._comfort_green_led_context is None and old_context != context:
            return
        if self._green_led is not None:
            reference_expiry = self._green_led[2]
            if reference_expiry >= grace_expiry:
                return
            self._green_led_reference_expiry = reference_expiry
        else:
            self._green_led_basis = "inferred_continuity"
        self._comfort_green_led_context = context
        self._green_led = True, latest, grace_expiry

    @property
    def green_led_expires_at(self) -> float | None:
        if self._green_led_reference_expiry is not None:
            return self._green_led_reference_expiry
        return self._green_led[2] if self._green_led is not None else None

    def green_led(self, now: float) -> bool | None:
        """Report a display-backed or explicitly inferred LED while fresh."""
        if self._green_led is not None:
            state, latest, deadline = self._green_led
            if latest <= now <= deadline:
                return state
        return None

    def green_led_basis(self, now: float) -> str | None:
        """Keep continuity assumptions distinguishable from display references."""
        if self.green_led(now) is None:
            return None
        if (
            self._green_led_reference_expiry is not None
            and now > self._green_led_reference_expiry
        ):
            return "inferred_continuity"
        return self._green_led_basis

    @property
    def fan_level_expires_at(self) -> float | None:
        if not self._fan_level_status_confirmed:
            return None
        status = self._sources.get("raw_0208")
        if status is not None and status[0].value in P2_CONTEXT_FAN_WORDS:
            if len(self._sources) != len(SOURCE_KEYS):
                return None
            if self._complete_fan_level() is None:
                return None
            oldest = min(stamp for _, stamp in self._sources.values())
            if self._is_comfort_defrost_fan_context():
                return self._comfort_defrost_fan_source_deadline(oldest)
            return oldest + MAX_COMPLETE_FAN_SOURCE_AGE
        return (
            min(self._sources[key][1] for key in MODE_STATUS_SOURCE_KEYS)
            + MAX_SOURCE_AGE
        )

    def fan_level_confirmed(self, now: float) -> bool:
        """Require a status received in its fresh, uninterrupted reference mode."""
        deadline = self.fan_level_expires_at
        return (
            deadline is not None
            and max(
                self._sources[key][1]
                for key in (
                    tuple(SOURCE_KEYS.values())
                    if self._sources["raw_0208"][0].value in P2_CONTEXT_FAN_WORDS
                    else MODE_STATUS_SOURCE_KEYS
                )
            )
            <= now
            <= deadline
        )

    def uses_fan_level_context(self, status: str) -> bool:
        """Keep the established Eco Winter path and scope Comfort to P2."""
        return status in LEGACY_WINTER_FAN_WORDS or (
            self._p2_reference
            and (status in P2_CONTEXT_FAN_WORDS or status == COMFORT_BOOST_WORD)
        )

    def _complete_fan_level(self) -> int | None:
        rpm = self._sources["compressor_rpm"][0].value
        if (
            type(rpm) not in (int, float)
            or not math.isfinite(rpm)
            or not 0 <= rpm <= 10000
        ):
            return None
        return P2_CONTEXT_CONTROLLER_FAN_LEVELS.get(
            (
                self._sources["operating_mode"][0].value,
                self._sources["raw_0208"][0].value,
                self._sources["raw_006c"][0].value,
                rpm > 0,
            )
        )

    def fan_level(self, now: float) -> int | None:
        """Return only the P2 word or complete context whose sources are fresh."""
        if not self.fan_level_confirmed(now):
            return None
        status = self._sources["raw_0208"][0].value
        if status in P2_CONTEXT_FAN_WORDS:
            return self._complete_fan_level()
        return P2_CONTROLLER_FAN_LEVELS.get(status)

    def _fan_feedback_matches(self, level: int, status_at: float, now: float) -> bool:
        if len(self._fan_feedback) != len(FAN_FEEDBACK_SIZES) or not all(
            0 <= now - received_at < STALE_SECONDS
            for _, received_at in self._fan_feedback.values()
        ):
            return False
        drives, controls_at = self._fan_feedback["fan_controls"]
        if abs(controls_at - status_at) > MAX_COMPLETE_FAN_SOURCE_AGE:
            return False
        for direction, raw in zip(("supply", "extract"), drives, strict=True):
            curve, _ = self._fan_feedback[f"fan_{direction}_curve"]
            if raw <= 0 or [
                stage
                for stage, percent in enumerate(curve, 1)
                if math.isclose(
                    raw / 100, percent, rel_tol=0, abs_tol=FAN_CURVE_TOLERANCE
                )
            ] != [level]:
                return False
        return True

    def expire(self, now: float) -> bool:
        """Clear an expired candidate and report whether listeners need updating."""
        preset_deadline = self.preset_expires_at
        preset_expired = preset_deadline is not None and now >= preset_deadline
        if preset_expired:
            self._settings.pop(BDE_DURATION_KEY, None)
            self._preset_candidate = None
        target_deadline = self.target_expires_at
        target_expired = target_deadline is not None and now >= target_deadline
        if target_expired:
            del self._settings[BDE_TARGET_KEY]
        sources_expired = self._source_expiry is not None and now > self._source_expiry
        if sources_expired:
            self._source_expiry = None
        display_expired = self._since is not None and self._valid_context(now) is None
        if display_expired:
            self._reset_stability()
        led_expired = self._green_led is not None and self.green_led(now) is None
        led_reference_expired = (
            self._green_led_reference_expiry is not None
            and now > self._green_led_reference_expiry
        )
        if led_reference_expired:
            self._green_led_reference_expiry = None
            self._green_led_basis = "inferred_continuity"
        if led_expired:
            self._stopped_led_since = None
            self._green_led = None
            self._green_led_basis = None
            self._comfort_green_led_context = None
            self._comfort_green_led_pulse_expiry = None
            self._led_on_continuity = False
        fan_expired = self._fan_level_status_confirmed and not self.fan_level_confirmed(
            now
        )
        if fan_expired:
            self._fan_level_status_confirmed = False
        post_defrost_expired = (
            self.post_defrost_fan_expires_at is not None
            and now > self.post_defrost_fan_expires_at
        )
        if post_defrost_expired:
            self.post_defrost_fan_expires_at = None
        comfort_fan_expired = (
            self.comfort_fan_expires_at is not None
            and now > self.comfort_fan_expires_at
        )
        if comfort_fan_expired:
            self._comfort_fan = None
        return (
            preset_expired
            or target_expired
            or sources_expired
            or display_expired
            or led_expired
            or led_reference_expired
            or fan_expired
            or post_defrost_expired
            or comfort_fan_expired
        )
