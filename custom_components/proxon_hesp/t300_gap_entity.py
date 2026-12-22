"""Optional T300 diagnostic using already published block readings only."""

from datetime import datetime
from hashlib import sha256

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import CONF_HOST, CONF_PORT, EntityCategory
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from .const import CONF_UNIT_ID, DEFAULT_T300_UNIT_ID
from .t300 import POLL_INTERVAL
from .t300_entities import T300ConfigEntry, T300Entity
from .t300_gap import SettingsGap


class _GapHistory(ExtraStoredData):
    def __init__(self, binding: str, model: SettingsGap) -> None:
        self._data = {"v": 1, "binding": binding, **model.dump()}

    def as_dict(self) -> dict:
        return self._data


class T300SettingsChangedAfterGap(T300Entity, BinarySensorEntity, RestoreEntity):
    """Report differences, never restore settings to the tank."""

    def __init__(self, entry: T300ConfigEntry) -> None:
        super().__init__(
            entry,
            BinarySensorEntityDescription(
                key="settings_changed_after_gap",
                translation_key="t300_settings_changed_after_gap",
                device_class=BinarySensorDeviceClass.PROBLEM,
                entity_category=EntityCategory.DIAGNOSTIC,
                entity_registry_enabled_default=False,
            ),
        )
        identity = (
            entry.entry_id,
            entry.unique_id,
            entry.data.get(CONF_HOST),
            entry.data.get(CONF_PORT),
            entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID),
        )
        self._binding = sha256(repr(identity).encode()).hexdigest()
        self._model = SettingsGap()
        self._last_poll_id: int | None = None
        self._expiry: CALLBACK_TYPE | None = None
        self._attr_is_on = None

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self._attr_is_on is not None

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        return _GapHistory(self._binding, self._model)

    async def async_added_to_hass(self) -> None:
        if stored := await self.async_get_last_extra_data():
            history = stored.as_dict()
            if history.get("binding") == self._binding and history.get("v") == 1:
                self._model.restore(history)
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_expiry)
        self._consume_poll()

    async def async_update(self) -> None:
        """Manual entity refreshes must not query or advance the coordinator."""

    @callback
    def _handle_coordinator_update(self) -> None:
        self._consume_poll()
        self.async_write_ha_state()

    def _cancel_expiry(self) -> None:
        if self._expiry is not None:
            self._expiry()
            self._expiry = None

    def _unavailable(self) -> None:
        self._cancel_expiry()
        self._attr_is_on = None
        self._attr_extra_state_attributes = None

    @callback
    def _expired(self, _: datetime) -> None:
        self._expiry = None
        self._unavailable()
        self.async_write_ha_state()

    def _consume_poll(self) -> None:
        owner = self.coordinator
        poll = owner.published_poll
        if (
            not owner.last_update_success
            or poll.get("success") is not True
            or owner.reference_stopped
            or owner.closing
        ):
            self._unavailable()
            return
        data = owner.reported_values or {}
        if self._last_poll_id == poll["poll_id"]:
            if not self._model.matches(data):
                self._model.invalidate()
                self._unavailable()
            return
        self._last_poll_id = poll["poll_id"]
        self._unavailable()
        finished = datetime.fromisoformat(poll["finished_at_utc"])
        interval = owner.update_interval or POLL_INTERVAL
        deadline = finished + 3 * interval
        if not finished <= dt_util.utcnow() < deadline:
            return
        self._attr_is_on = self._model.observe(finished, data, interval)
        if self._attr_is_on is not None:
            self._attr_extra_state_attributes = self._model.attributes
            self._expiry = async_track_point_in_utc_time(
                self.hass, self._expired, deadline
            )
