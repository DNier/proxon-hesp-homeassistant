"""Non-polling P2 controls backed by the existing passive HESP readings."""

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo, Entity

from .const import (
    BDE_CONTROL_OPTIONS,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    DEFROST_VALVE_WORDS,
    DOMAIN,
    PROFILE,
)
from .endpoint import owns_endpoint
from .hesp.bde_feedback import room_in_range
from .hesp.bde_mode import PanelSettings
from .hesp.decoder import BDE_TARGET_KEY, BDE_TARGETS, ECO_LEVELS, ECO_MODES, MODES
from .p2_binding import binding_matches

# Shared prerequisites of bde_current_value. Access can also change without
# a matching reading (another entry can take the same gateway).
_COMMON_INPUTS = frozenset(
    {
        "raw_006c",
        "compressor_rpm",
        "target_temperature",
        "operating_mode",
        "intensive_ventilation",
        "fan_level",
    }
)
_EXTRA_INPUTS = {
    "target": {"room_temperature", BDE_TARGET_KEY},
    "eco_level": {"bde_eco_selection"},
    "ptc": {"bde_permissions"},
    "cooling": {"bde_permissions"},
}
BOOST_INPUTS = _COMMON_INPUTS | {"bde_boost_timer", BDE_CONTROL_OPTIONS["boost"]}


def control_group(key: str) -> str:
    """The switch and its duration share one integration setting."""
    return "boost" if key == "duration" else key


def control_entity_key(key: str) -> str:
    return "bde_control_duration" if key == "duration" else BDE_CONTROL_OPTIONS[key]


def _selected_controls(entry) -> frozenset[str]:
    if (
        entry.data.get(CONF_PROFILE) != PROFILE
        or entry.options.get(CONF_P2_REFERENCE_DISPLAY) is not True
    ):
        return frozenset()
    return frozenset(
        key
        for key, option in BDE_CONTROL_OPTIONS.items()
        if entry.options.get(option) is True
    )


def bde_permissions(entry) -> frozenset[str]:
    """The device selection alone never grants control."""
    selected = _selected_controls(entry)
    return selected if selected and binding_matches(entry) else frozenset()


def visible_controls(runtime, entry, *, for_display: bool = False) -> frozenset[str]:
    """Recheck the panel, grants and gateway before reporting HA controls."""
    if (
        entry is None
        or not runtime.bde_permissions
        or (
            not for_display
            and (runtime._bde_session.blocked or runtime.clock.journal.blocked)
        )
        or getattr(entry, "runtime_data", None) is not runtime
        or (runtime.host, runtime.port)
        != (entry.data.get(CONF_HOST), entry.data.get(CONF_PORT))
        or not owns_endpoint(runtime.hass, entry)
    ):
        return frozenset()
    # owns_endpoint already verifies the saved binding on a P2 entry.
    return runtime.bde_permissions & _selected_controls(entry)


def bde_operating_conditions(runtime, key: str) -> bool:
    """Require the qualified starting word even after a known mode transition."""
    valves = runtime.control_input("raw_006c")
    if valves is None or valves.value not in DEFROST_VALVE_WORDS:
        return False
    if key != "target":
        return True
    room = runtime.control_input("room_temperature")
    return room is not None and room_in_range(room.value)


def _boost_baseline(runtime) -> tuple[bool | None, str | None]:
    """Check the Comfort fan context before pinning target and compressor."""

    def value(name: str):
        reading = runtime.control_input(name)
        return reading.value if reading is not None else None

    active = value("intensive_ventilation")
    mode = value("operating_mode")
    level = value("fan_level")
    rpm = value("compressor_rpm")
    target = value("target_temperature")
    if (
        type(active) is not bool
        or type(mode) is not str
        or type(level) is not int
        or type(rpm) is not float
        or type(target) is not float
        or value("raw_006c") is None
    ):
        return None, "missing"
    if mode != "comfort":
        return None, "mode"
    if not runtime._bde_session.comfort_target_ready:
        return None, "missing"
    if not 0 <= rpm <= 10000:
        return None, "compressor"
    if not bde_operating_conditions(runtime, "boost"):
        return None, "valves"
    if not 15 <= target <= 30:
        return None, "target"
    if level != (4 if active else 3):
        return None, "level"
    return active, None


def _permission_mode(runtime) -> str | None:
    """Wait for a new Comfort target after a mode change or telemetry gap."""
    mode = bde_current_value(runtime, "mode")
    if mode == "comfort" and not runtime._bde_session.comfort_target_ready:
        return None
    return mode


def heat_ready(runtime) -> bool:
    """A joint read can inspect both choices even if one menu item is hidden."""
    return _permission_mode(runtime) not in (None, "off")


def permission_ready(runtime, key: str) -> bool:
    """Offer changes only for the choices actually shown in this mode."""
    mode = _permission_mode(runtime)
    return mode is not None and key in PanelSettings(mode).menu_choices()


def boost_feedback(runtime, active: bool | None, *, passive: bool = False) -> dict:
    """Display independently observed levels and time, never an action receipt."""
    if active is None or not runtime._bde_session.reference:
        return {}
    flag = runtime.control_input("intensive_ventilation")
    if flag is None or flag.value is not active:
        return {}
    attrs = {}
    if passive:
        _, limit = _boost_baseline(runtime)
        if limit:
            attrs["operating_limit"] = limit
    if comparison := runtime.fan_comparison():
        attrs["requested_level"] = comparison["requested_level"]
        attrs["controller_level"] = comparison["controller_level"]
    timer = runtime.boost_status()
    if timer and (timer["status"] == "off") == (not active):
        attrs["time_status"] = timer["status"]
        attrs.update(
            (key, value)
            for key, value in timer.items()
            if key != "status" and value is not None
        )
    return attrs


def _reported_value(runtime, key: str) -> str | int | float | bool | None:
    """Project fresh observations only. Never use this as a command baseline."""

    def value(name: str):
        reading = runtime.control_input(name)
        return reading.value if reading is not None else None

    mode = value("operating_mode")
    if mode not in MODES.values():
        return None
    if key == "mode":
        return runtime._bde_session.active_mode_readback() or mode
    if mode == "off":
        return None
    if key == "target":
        # A target received before the return to Comfort may belong to Eco.
        if mode == "comfort" and not runtime._bde_session.comfort_target_ready:
            return None
        target = value("target_temperature")
        return target if type(target) is float and target in BDE_TARGETS else None
    if key == "eco_level" and mode in ECO_MODES:
        # This select reports demand, never a stored program or regulator level.
        level = value("fan_level")
        if (
            value("intensive_ventilation") is False
            and type(level) is int
            and level in ECO_LEVELS
        ):
            return level
    if key in ("boost", "duration") and mode == "comfort":
        active = value("intensive_ventilation")
        if key == "boost":
            return active if type(active) is bool else None
        status = runtime.boost_status() or {}
        if "unconfirmed_preset_code" in status:
            return None
        return status.get(
            "preset_readback_minutes"
        ) or runtime._bde_session.display_setting("duration", mode)
    if key in ("ptc", "cooling") and key in PanelSettings(mode).menu_choices():
        session = runtime._bde_session
        if key == "cooling":
            return session.displayed_cooling(mode)
        heat = session.heat_readback()
        return heat if heat is not None else session.display_setting("ptc", mode)
    return None


def bde_current_value(runtime, key: str) -> str | int | float | bool | None:
    """Return the passive baseline for preparing a guarded operation.

    The caller separately verifies the entry, permission and connection.
    runtime.get rejects expired readings and disconnected sessions.
    For Eco, demand only identifies a candidate transition. Displaying a
    stored choice or completing the transaction always requires 0196.
    """
    if type(key) is not str or control_group(key) not in BDE_CONTROL_OPTIONS:
        return None
    if key in ("ptc", "cooling"):
        if not permission_ready(runtime, key):
            return None
        session = runtime._bde_session
        return session.heat_readback() if key == "ptc" else session.cooling_readback()
    if key in ("boost", "duration"):
        active, _ = _boost_baseline(runtime)
        if key == "boost" or active is None:
            return active
        # A run's starting duration cannot substitute for a fresh preset.
        return (runtime.boost_status() or {}).get("preset_readback_minutes")

    def value(name: str):
        reading = runtime.control_input(name)
        return reading.value if reading is not None else None

    if not bde_operating_conditions(runtime, key):
        return None
    mode = value("operating_mode")
    boost = value("intensive_ventilation")
    level = value("fan_level")
    rpm = value("compressor_rpm")
    target = value("target_temperature")
    if (
        type(mode) is not str
        or mode not in MODES.values()
        or boost is not False
        or type(level) is not int
        or type(rpm) is not float
        or not 0 <= rpm <= 10000
    ):
        return None
    if mode == "off":
        # The panel drops demand to zero in Off. No active setpoint is needed
        # to leave Off. No other control is applicable here.
        return mode if key == "mode" and level == 0 else None
    if (
        type(target) is not float
        or not 15 <= target <= 30
        or level not in ECO_LEVELS
        or (mode == "comfort" and level != 3)
    ):
        return None
    if key == "mode":
        return mode
    if key == "eco_level":
        return level if mode in ECO_MODES else None
    if key == "target" and target in BDE_TARGETS:
        if mode == "comfort" and not runtime._bde_session.comfort_target_ready:
            return None
        return target
    return None


@callback
def setup_bde_controls(entry, add_entities, factories) -> None:
    """Add newly granted entities in place and preserve identities on revocation."""
    runtime = entry.runtime_data
    added = set()

    @callback
    def add_granted() -> None:
        pending = {
            key
            for key in factories.keys() - added
            if control_group(key) in runtime.bde_permissions
        }
        if pending:
            added.update(pending)
            add_entities([factories[key](entry, key) for key in sorted(pending)])

    add_granted()
    entry.async_on_unload(runtime.listen_diagnostics(add_granted))


class BdeControl(Entity):
    """Common availability and permission guard, including stale service calls."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry, key: str) -> None:
        self._entry = entry
        self._runtime = entry.runtime_data
        self._key = key
        self._retired = False
        self._attr_translation_key = control_entity_key(key)
        self._attr_unique_id = f"{entry.unique_id}_{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # HA can re-add the same instance after an entity ID change.
        self._retired = False
        inputs = _COMMON_INPUTS | {self._attr_translation_key}
        if control_group(self._key) == "boost":
            inputs = BOOST_INPUTS
        elif extra := _EXTRA_INPUTS.get(self._key):
            inputs = inputs | extra
        self.async_on_remove(
            self._runtime.listen(self.async_write_ha_state, source=inputs)
        )
        self.async_on_remove(self._retire_control)

    @callback
    def _retire_control(self) -> None:
        """Disabling a single entity need not unload the receiver."""
        self._retired = True
        self._runtime._bde_session.abort(self._key)

    @property
    def available(self) -> bool:
        return self._current_value() is not None

    @property
    def extra_state_attributes(self):
        if self._key == "mode" and self._runtime._bde_session.active_mode_readback():
            return {"write_blocked": True, "source": "bde_readback"}
        if self.available and self._command_type() is None:
            return {"write_blocked": True}
        return {}

    def _current_value(self) -> str | int | float | bool | None:
        if not self._granted(for_display=True):
            return None
        return _reported_value(self._runtime, self._key)

    def _command_type(self) -> type | None:
        """Check command prerequisites independently of the displayed value."""
        if not self._granted():
            return None
        # The panel allows explicit Yes/No for heat elements without a
        # current readback. A displayed value alone never authorizes a SET.
        if self._key == "ptc":
            return bool if permission_ready(self._runtime, self._key) else None
        baseline = bde_current_value(self._runtime, self._key)
        if (
            self._key == "duration"
            and baseline is None
            and _boost_baseline(self._runtime)[0] is not None
        ):
            # The cached value only permits asking for a fresh comparison.
            if type(self._current_value()) is int:
                return int
        return type(baseline) if baseline is not None else None

    def _granted(self, *, for_display: bool = False) -> bool:
        runtime = self._runtime
        return not (
            self._retired
            or not self.enabled
            or control_group(self._key)
            not in visible_controls(runtime, self._entry, for_display=for_display)
        )

    @staticmethod
    def _invalid_value() -> ServiceValidationError:
        return ServiceValidationError(
            translation_domain=DOMAIN, translation_key="bde_control_invalid"
        )

    async def _async_command(self, value: str | int | float | bool) -> None:
        if self._runtime._bde_session.blocked:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bde_control_blocked"
            )
        expected = self._command_type()
        # A queued call can still hold the previous entity instance before
        # HA delivers the registry events for a disable and a re-enable.
        if (
            expected is None
            or self.registry_entry is None
            or er.async_get(self._runtime.hass).async_get(self.entity_id)
            is not self.registry_entry
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bde_control_unavailable"
            )
        if type(value) is not expected:
            raise self._invalid_value()
        # Only the session knows whether a contrary command is still pending.
        await self._runtime.async_bde_control(self._key, value, context=self._context)
