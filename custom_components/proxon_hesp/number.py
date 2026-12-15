"""Expose T300 setpoints and standby delay in the selected control profile."""

from .const import CONF_PROFILE, PROFILE_T300


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get(CONF_PROFILE) == PROFILE_T300:
        from .t300_controls import async_setup_t300_numbers

        await async_setup_t300_numbers(hass, entry, async_add_entities)
