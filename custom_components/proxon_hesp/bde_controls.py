"""Non-polling P2 controls backed by the existing passive HESP readings."""

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity import DeviceInfo, Entity

from .const import (
    BDE_CONTROL_OPTIONS,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_PROFILE,
    DOMAIN,
    PROFILE,
)
from .endpoint import owns_endpoint
from .hesp.bde_feedback import room_in_range
from .p2_binding import binding_matches


def bde_permissions(entry) -> frozenset[str]:
    """The device selection alone never grants control."""
    if (
        entry.data.get(CONF_PROFILE) != PROFILE
        or entry.options.get(CONF_P2_REFERENCE_DISPLAY) is not True
        or not binding_matches(entry)
    ):
        return frozenset()
    return frozenset(
        key
        for key, option in BDE_CONTROL_OPTIONS.items()
        if entry.options.get(option) is True
    )


def bde_operating_conditions(runtime, key: str) -> bool:
    """All recorded changes used this full word with both valves off."""
    valves = runtime.validated_input("raw_006c")
    if valves is None or valves.value != "25000000":
        return False
    if key != "target":
        return True
    room = runtime.validated_input("room_temperature")
    return room is not None and room_in_range(room.value)


def bde_current_value(runtime, key: str) -> str | int | float | bool | None:
    """Return the passive baseline for preparing a guarded operation.

    The caller separately verifies the entry, permission and connection.
    runtime.get rejects expired readings and disconnected sessions.
    For Eco, demand only identifies a candidate transition. Displaying a
    stored choice or completing the transaction always requires 0196.
    """
    if type(key) is not str or key not in BDE_CONTROL_OPTIONS:
        return None

    def value(name: str):
        reading = runtime.validated_input(name)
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
        or mode not in ("comfort", "eco_winter")
        or type(level) is not int
        or type(boost) is not bool
        or type(rpm) is not float
        or rpm != 0.0
        or type(target) is not float
        or target not in (20.5, 21.0)
        or (key != "target" and target != 21.0)
    ):
        return None
    if key == "boost":
        if mode == "comfort" and level == (4 if boost else 3):
            return boost
        return None
    if boost:
        return None
    if key == "eco_level" and mode == "eco_winter":
        return level if level in (2, 3) else None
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
        pending = (factories.keys() & runtime.bde_permissions) - added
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
        self._attr_translation_key = BDE_CONTROL_OPTIONS[key]
        self._attr_unique_id = f"{entry.unique_id}_{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # HA can re-add the same instance after an entity ID change.
        self._retired = False
        self.async_on_remove(self._runtime.listen(self.async_write_ha_state))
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
        if (
            self._retired
            or not self.enabled
            or runtime._bde_session.blocked
            or runtime.clock.journal.blocked
            or self._key not in runtime.bde_permissions
            or self._key not in bde_permissions(self._entry)
            or getattr(self._entry, "runtime_data", None) is not runtime
            or not owns_endpoint(runtime.hass, self._entry)
            or (runtime.host, runtime.port)
            != (self._entry.data[CONF_HOST], self._entry.data[CONF_PORT])
        ):
            return None
        return bde_current_value(runtime, self._key)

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
        if current is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bde_control_unavailable"
            )
        if type(current) is not type(value):
            raise self._invalid_value()
        # Only the session knows whether a contrary command is still pending.
        await self._runtime.async_bde_control(self._key, value, context=self._context)
