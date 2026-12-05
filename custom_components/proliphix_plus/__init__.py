"""The Proliphix Plus integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ProliphixClient
from .const import DOMAIN, PLATFORMS
from .coordinator import ProliphixDataUpdateCoordinator
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)


def async_remove_schedule_number_entities(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Remove schedule temperature numbers left from older versions.

    Those temperatures are edited in the integration settings. Leaving the
    number entities on the device shows the same values as controls, and the
    Fahrenheit step rejects them once Home Assistant displays Celsius.
    """
    registry = er.async_get(hass)
    # Copy the list. async_remove changes the registry while we walk it.
    entries = list(er.async_entries_for_config_entry(registry, entry.entry_id))
    removed = 0
    for entity in entries:
        if entity.domain != Platform.NUMBER:
            continue
        registry.async_remove(entity.entity_id)
        removed += 1
    if removed:
        _LOGGER.info(
            "Removed %s schedule temperature controls; change them in settings",
            removed,
        )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Proliphix Plus from a config entry."""
    async_remove_schedule_number_entities(hass, entry)
    session = async_get_clientsession(hass)
    client = ProliphixClient(
        entry.data[CONF_HOST],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        session,
    )

    coordinator = ProliphixDataUpdateCoordinator(hass, client, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_setup_services(hass)
    # Push the saved status, period times, and setpoints now, then keep checking.
    await coordinator.async_setup_weekly_schedule_check()

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        if coordinator is not None:
            await coordinator.async_shutdown()
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload integration when options change (e.g. heat-only toggle)."""
    await hass.config_entries.async_reload(entry.entry_id)
