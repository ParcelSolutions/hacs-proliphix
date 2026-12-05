"""Tests for removing old schedule temperature controls."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proliphix_plus import async_remove_schedule_number_entities
from custom_components.proliphix_plus.const import DOMAIN, PLATFORMS


async def test_number_platform_is_not_set_up() -> None:
    """Schedule temperatures are edited in settings, not as device controls."""
    assert Platform.NUMBER not in PLATFORMS


async def test_setup_removes_schedule_number_entities(hass: HomeAssistant) -> None:
    """Old number entities on this thermostat are removed. Other controls stay."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={"host": "10.0.0.2"}, unique_id="thermostat"
    )
    other = MockConfigEntry(domain=DOMAIN, data={"host": "10.0.0.3"}, unique_id="other")
    entry.add_to_hass(hass)
    other.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        Platform.NUMBER,
        DOMAIN,
        "away_day_heat",
        config_entry=entry,
        suggested_object_id="away_day_heat",
    )
    registry.async_get_or_create(
        Platform.SWITCH,
        DOMAIN,
        "hold_enabled",
        config_entry=entry,
        suggested_object_id="hold_enabled",
    )
    registry.async_get_or_create(
        Platform.NUMBER,
        DOMAIN,
        "other_away_day_heat",
        config_entry=other,
        suggested_object_id="other_away_day_heat",
    )

    async_remove_schedule_number_entities(hass, entry)

    assert (
        registry.async_get_entity_id(Platform.NUMBER, DOMAIN, "away_day_heat") is None
    )
    assert (
        registry.async_get_entity_id(Platform.SWITCH, DOMAIN, "hold_enabled")
        is not None
    )
    assert (
        registry.async_get_entity_id(Platform.NUMBER, DOMAIN, "other_away_day_heat")
        is not None
    )
