"""Read-only reported panel and controller switching states."""

import time
from datetime import UTC, datetime, timedelta

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ProxonConfigEntry
from .bde_controls import BOOST_INPUTS, boost_feedback
from .const import (
    CONF_PROFILE,
    DEFROST_VALVE_BIT,
    DEFROST_VALVE_WORDS,
    DOMAIN,
    PROFILE,
    PROFILE_T300,
)
from .rooms import async_setup_rooms

DESCRIPTIONS = (
    BinarySensorEntityDescription(
        key="intensive_ventilation",
        translation_key="intensive_ventilation",
        icon="mdi:fan-plus",
    ),
    BinarySensorEntityDescription(
        key="bypass_status",
        translation_key="bypass_status",
        icon="mdi:swap-horizontal",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ProxonConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        from .t300_entities import async_setup_t300_binary_sensors

        await async_setup_t300_binary_sensors(hass, entry, async_add_entities)
        return
    from .outdoor_monitor import OutdoorDeviation

    await async_setup_rooms(hass, entry, async_add_entities, "binary_sensor")
    p2_entities = (
        [ProxonBdeGreenLed(entry), OutdoorDeviation(entry)]
        if entry.runtime_data.profile == PROFILE
        else []
    )
    async_add_entities(
        [
            *(ProxonBinarySensor(entry, desc) for desc in DESCRIPTIONS),
            *(ProxonRawStatusBit(entry, bit) for bit in (8, 9, 28)),
            ProxonHeatCoolValve(entry),
            ProxonDefrostValve(entry),
            *p2_entities,
            ProxonCompressorSensor(
                entry,
                BinarySensorEntityDescription(
                    key="compressor_running",
                    translation_key="compressor_running",
                    icon="mdi:engine",
                ),
            ),
            ProxonConnectionSensor(
                entry,
                BinarySensorEntityDescription(
                    key="connection",
                    translation_key="connection",
                    device_class=BinarySensorDeviceClass.CONNECTIVITY,
                    entity_category=EntityCategory.DIAGNOSTIC,
                    entity_registry_enabled_default=False,
                ),
            ),
        ]
    )


class ProxonBinarySensor(BinarySensorEntity):
    """Report observed states with independent freshness for each data point."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, entry: ProxonConfigEntry, description: BinarySensorEntityDescription
    ) -> None:
        self.entity_description = description
        self.runtime = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})

    async def async_added_to_hass(self) -> None:
        key = self.entity_description.key
        source = {
            "intensive_ventilation": BOOST_INPUTS,
            "compressor_running": "compressor_rpm",
            "defrost_valve": "raw_006c",
            "heat_cool_valve": "raw_006c",
        }.get(key, key)
        self.async_on_remove(
            self.runtime.listen(self.async_write_ha_state, source=source)
        )

    @property
    def available(self) -> bool:
        return self.runtime.get(self.entity_description.key) is not None

    @property
    def is_on(self) -> bool | None:
        reading = self.runtime.get(self.entity_description.key)
        return reading.value if reading is not None else None

    @property
    def extra_state_attributes(self):
        if self.entity_description.key == "intensive_ventilation":
            return boost_feedback(self.runtime, self.is_on, passive=True)
        return None


class ProxonCompressorSensor(ProxonBinarySensor):
    """Derive rotation from fresh validated RPM, not thermal operating mode."""

    @property
    def available(self) -> bool:
        return self.runtime.get("compressor_rpm") is not None

    @property
    def is_on(self) -> bool | None:
        reading = self.runtime.get("compressor_rpm")
        return reading.value > 0 if reading is not None else None


class ProxonBdeGreenLed(ProxonBinarySensor):
    """Expose the BDE LED with its display-reference or inferred basis."""

    def __init__(self, entry: ProxonConfigEntry) -> None:
        super().__init__(
            entry,
            BinarySensorEntityDescription(
                key="bde_green_led",
                translation_key="bde_green_led",
                icon="mdi:led-on",
                entity_category=EntityCategory.DIAGNOSTIC,
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def available(self) -> bool:
        return self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return self.runtime.get_bde_green_led()

    @property
    def assumed_state(self) -> bool:
        return (
            self.is_on is not None
            and self.runtime.bde_display.green_led_basis(time.monotonic())
            == "inferred_continuity"
        )

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        basis = (
            self.runtime.bde_display.green_led_basis(time.monotonic())
            if self.is_on is not None
            else None
        )
        return {"state_basis": basis or "unavailable"}


class ProxonConnectionSensor(ProxonBinarySensor):
    """TCP connection only; this does not assert fresh or supported telemetry."""

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.runtime.listen_diagnostics(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.runtime.connected


class ProxonRawStatusBit(ProxonBinarySensor):
    """Expose an observed bit without assigning an actuator meaning."""

    def __init__(self, entry, bit):
        super().__init__(
            entry,
            BinarySensorEntityDescription(
                # Preserve the registry identities from 0.12.0b5.
                key=f"experimental_0208_bit_{bit}",
                translation_key=f"experimental_0208_bit_{bit}",
                entity_category=EntityCategory.DIAGNOSTIC,
                entity_registry_enabled_default=False,
                icon="mdi:code-tags",
            ),
        )
        self.bit = bit
        self._sample_stamp = None
        self._received_at = None

    async def async_added_to_hass(self):
        self.async_on_remove(
            self.runtime.listen(self._update_sample, source="experimental_status_0208")
        )
        self._update_sample()

    def _update_sample(self):
        sample = self.runtime.values.get("experimental_status_0208")
        if sample is not None and sample[1] != self._sample_stamp:
            self._sample_stamp = sample[1]
            self._received_at = (
                datetime.now(UTC)
                - timedelta(seconds=max(0, time.monotonic() - sample[1]))
            ).isoformat()
        self.async_write_ha_state()

    @property
    def available(self):
        return self.runtime.get("experimental_status_0208") is not None

    @property
    def is_on(self):
        reading = self.runtime.get("experimental_status_0208")
        if reading is None:
            return None
        return bool(
            int.from_bytes(bytes.fromhex(reading.value), "little") & (1 << self.bit)
        )

    @property
    def extra_state_attributes(self):
        reading = self.runtime.get("experimental_status_0208")
        return {
            "data_point": "0x0208",
            "telegram_identity": "224000",
            "bit": self.bit,
            "bit_numbering": "LSB 0, little-endian uint32",
            "payload_hex": reading.value if reading else None,
            "status_word_hex": (
                f"{int.from_bytes(bytes.fromhex(reading.value), 'little'):08X}"
                if reading
                else None
            ),
            "last_valid_update": self._received_at,
            "interpretation": "unconfirmed",
        }


class ProxonBdeValve(ProxonBinarySensor):
    """Mirror a display-backed valve indication, never thermal activity."""

    # Each valve retains its own complete payloads with display references.
    # Unknown words remain available as raw diagnostics, not as a guessed state.
    _observed_payloads: frozenset[str]
    _key: str
    _bit: int

    def __init__(self, entry: ProxonConfigEntry) -> None:
        super().__init__(
            entry,
            BinarySensorEntityDescription(
                key=self._key,
                translation_key=self._key,
                icon="mdi:valve",
                entity_category=EntityCategory.DIAGNOSTIC,
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def available(self) -> bool:
        return self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        reading = self.runtime.get("raw_006c")
        if reading is None or reading.value not in self._observed_payloads:
            return None
        return bool(
            int.from_bytes(bytes.fromhex(reading.value), "little") & (1 << self._bit)
        )

    @property
    def extra_state_attributes(self):
        reading = self.runtime.get("raw_006c")
        return {
            "data_point": "0x006C",
            "telegram_identity": "224000",
            "bit": self._bit,
            "bit_numbering": "LSB 0, little-endian uint32",
            "payload_hex": reading.value if reading else None,
            "interpretation": "bde_valve_indication",
            "validation_scope": "observed_installation",
        }


class ProxonHeatCoolValve(ProxonBdeValve):
    """Reported heating/cooling valve, including its post-compressor hold."""

    _key = "heat_cool_valve"
    _bit = 9
    _observed_payloads = frozenset(
        (
            "25000000",
            "27000000",
            "a7000000",
            "25020000",
            "27020000",
            "a7020000",
            "27010000",
        )
    )


class ProxonDefrostValve(ProxonBdeValve):
    """Reported MV-Abtau valve; does not identify an active defrost process."""

    _key = "defrost_valve"
    _bit = DEFROST_VALVE_BIT
    # Display-only extension; preserve the separate heat-recovery qualification.
    _observed_payloads = DEFROST_VALVE_WORDS | {"27010000"}
