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
    DOMAIN,
    PROFILE,
)
from .endpoint import owns_endpoint
from .hesp.bde_feedback import NORMAL_VALVES, room_in_range
from .hesp.decoder import BDE_TARGET_KEY, ECO_LEVELS, ECO_MODES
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


def visible_controls(runtime, entry) -> frozenset[str]:
    """Recheck the panel, grants and gateway before reporting HA controls."""
    if (
        entry is None
        or not runtime.bde_permissions
        or runtime._bde_session.blocked
        or runtime.clock.journal.blocked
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
    if valves is None or valves.value != NORMAL_VALVES.hex():
        return False
    if key != "target":
        return True
    room = runtime.control_input("room_temperature")
    return room is not None and room_in_range(room.value)


def _boost_baseline(runtime) -> tuple[bool | None, str | None]:
    """Keep the qualified write envelope separate from passive P2 feedback.

    The target and compressor state describe the recorded 019A exchange.
    They cannot invalidate an observed run or identify its heating mode.
    """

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
    if rpm != 0.0:
        return None, "compressor"
    if not bde_operating_conditions(runtime, "boost"):
        return None, "valves"
    if target != 21.0:
        return None, "target"
    if level != (4 if active else 3):
        return None, "level"
    return active, None


def heat_ready(runtime) -> bool:
    """A missing readback permits a guarded enquiry, never an assumed No."""
    active, _ = _boost_baseline(runtime)
    return active is False and runtime._bde_session.cooling_report_enabled()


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


def bde_current_value(runtime, key: str) -> str | int | float | bool | None:
    """Return the passive baseline for preparing a guarded operation.

    The caller separately verifies the entry, permission and connection.
    runtime.get rejects expired readings and disconnected sessions.
    For Eco, demand only identifies a candidate transition. Displaying a
    stored choice or completing the transaction always requires 0196.
    """
    if type(key) is not str or control_group(key) not in BDE_CONTROL_OPTIONS:
        return None
    if key == "ptc":
        return runtime._bde_session.heat_readback() if heat_ready(runtime) else None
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
        or mode not in (ECO_MODES if key == "eco_level" else ("comfort", "eco_winter"))
        or type(level) is not int
        or type(boost) is not bool
        or type(rpm) is not float
        or rpm != 0.0
        or type(target) is not float
        or target not in (20.5, 21.0)
        or (key != "target" and target != 21.0)
    ):
        return None
    if key == "target" and not runtime._bde_session.comfort_target_ready:
        return None
    if boost:
        return None
    if key == "eco_level":
        return level if level in ECO_LEVELS else None
    if level != 3:
        return None
    if key == "mode":
        return mode
    if key == "target" and mode == "comfort":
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

    def _current_value(self) -> str | int | float | bool | None:
        runtime = self._runtime
        if not self._granted():
            return None
        return bde_current_value(runtime, self._key)

    def _granted(self) -> bool:
        runtime = self._runtime
        return not (
            self._retired
            or not self.enabled
            or control_group(self._key) not in visible_controls(runtime, self._entry)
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
        current = self._current_value()
        # A queued call can still hold the previous entity instance before
        # HA delivers the registry events for a disable and a re-enable.
        if (
            (current is None and not (self._key == "ptc" and self.available))
            or self.registry_entry is None
            or er.async_get(self._runtime.hass).async_get(self.entity_id)
            is not self.registry_entry
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bde_control_unavailable"
            )
        if type(value) is not (bool if self._key == "ptc" else type(current)):
            raise self._invalid_value()
        # Only the session knows whether a contrary command is still pending.
        await self._runtime.async_bde_control(self._key, value, context=self._context)
