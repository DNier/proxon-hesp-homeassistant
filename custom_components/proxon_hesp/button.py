"""Device-scoped capture controls and an explicit calendar correction."""

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.helpers.entity import DeviceInfo, EntityCategory

from .const import DOMAIN

DESCRIPTIONS = tuple(
    ButtonEntityDescription(
        key=key,
        translation_key=key,
        icon=icon,
        entity_category=EntityCategory.DIAGNOSTIC,
    )
    for key, icon in (
        ("capture_start", "mdi:record-rec"),
        ("capture_stop", "mdi:stop"),
        ("capture_clear", "mdi:delete-outline"),
        ("event_capture_clear", "mdi:delete-clock-outline"),
    )
)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [
            *(CaptureButton(entry, description) for description in DESCRIPTIONS),
            ClockSyncButton(
                entry,
                ButtonEntityDescription(
                    key="clock_sync",
                    translation_key="clock_sync",
                    icon="mdi:clock-check-outline",
                    entity_category=EntityCategory.CONFIG,
                    entity_registry_enabled_default=False,
                ),
            ),
        ]
    )


class CaptureButton(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, entry, description):
        self.entity_description = description
        self.runtime = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.unique_id)})

    async def async_press(self):
        if self.entity_description.key == "event_capture_clear":
            self.runtime.event_capture.clear()
            return
        action = self.entity_description.key.removeprefix("capture_")
        getattr(self.runtime.capture, action)()


class ClockSyncButton(CaptureButton):
    """Direct user action or guarded DST automation via the same HA button."""

    async def async_added_to_hass(self):
        self.async_on_remove(self.runtime.listen(self.async_write_ha_state))
        self.async_on_remove(self.runtime.listen_diagnostics(self.async_write_ha_state))

    @property
    def available(self):
        return (
            not self.runtime._bde_session.blocked
            and self.runtime.clock.control_available
            and self.runtime._bde_session.pending is None
            and self.runtime._clock_pending is None
            and self.runtime.clock.current_difference is not None
            and self.runtime.clock.last_observation["status"] != "minute_boundary"
            and not self.runtime.clock.journal.blocked
            and self.runtime.get("device_datetime") is not None
            and self.runtime.capture.reason != "recording"
            and self.runtime.event_capture.status != "recording"
            and self.runtime.writer is not None
        )

    @property
    def extra_state_attributes(self):
        return {
            "status": self.runtime.clock_sync_status,
            "target_local_time": self.runtime.clock_sync_target,
            "last_clock_check": self.runtime.clock.last_check,
            "blueprint_ready": self.runtime.clock.blueprint_ready,
            "automatic_paused": self.runtime.clock.journal.automatic_paused,
        }

    async def async_press(self):
        # A previously imported blueprint still calls button.press without
        # checking blueprint_ready. Never trust a lost or inherited user context
        # as consent to bypass the automatic clock checks.
        context = self._context
        direct = context and context.user_id and context.parent_id is None
        source = "manual_button" if direct else "scheduled_button"
        self.runtime.clock.require_trigger(source, self)
        await self.runtime.sync_clock(source=source)
