"""Tests for climate temperature units."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PRECISION_HALVES, PRECISION_TENTHS, UnitOfTemperature
from homeassistant.core import HomeAssistant

from custom_components.proliphix_plus.climate import ProliphixClimateEntity
from custom_components.proliphix_plus.const import (
    CONF_TEMPERATURE_UNIT,
    TEMP_UNIT_CELSIUS,
)
from custom_components.proliphix_plus.coordinator import ProliphixDataUpdateCoordinator
from custom_components.proliphix_plus.models import ProliphixData


@pytest.fixture
def mock_entry() -> ConfigEntry:
    """Create a mock config entry."""
    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = "test_entry"
    entry.options = {}
    entry.data = {}
    return entry


@pytest.fixture
def mock_client() -> MagicMock:
    """Create a mock API client."""
    client = MagicMock()
    client.get_state = AsyncMock(return_value=ProliphixData.from_raw({}))
    client.clock_value = MagicMock(return_value=1000000)
    return client


def _coordinator(
    hass: HomeAssistant,
    entry: ConfigEntry,
    client: MagicMock,
    raw: dict[str, str],
) -> ProliphixDataUpdateCoordinator:
    """Return a coordinator holding one thermostat reading."""
    coordinator = ProliphixDataUpdateCoordinator(hass, client, entry)
    coordinator.async_set_updated_data(ProliphixData.from_raw(raw))
    return coordinator


async def test_climate_celsius_converts_and_snaps_target(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
) -> None:
    """Celsius shows converted temperatures and writes the nearest 0.5 F setpoint."""
    mock_entry.options = {CONF_TEMPERATURE_UNIT: TEMP_UNIT_CELSIUS}
    mock_client.set_temperature = AsyncMock()
    coordinator = _coordinator(
        hass,
        mock_entry,
        mock_client,
        {
            "OID4_1_13": "689",
            "OID4_1_1": "2",
            "OID4_1_5": "680",
        },
    )
    entity = ProliphixClimateEntity(coordinator)

    try:
        assert entity.native_temperature_unit == UnitOfTemperature.CELSIUS
        assert entity.precision == PRECISION_HALVES
        assert entity.target_temperature_step == PRECISION_HALVES
        assert entity.native_current_temperature == 20.5
        assert entity.native_target_temperature == 20.0
        await entity.async_set_temperature(temperature=20.5)
        mock_client.set_temperature.assert_awaited_once_with(69.0, None)
    finally:
        await coordinator.async_shutdown()


async def test_climate_fahrenheit_is_unchanged(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
) -> None:
    """Without a Celsius option the card keeps the device Fahrenheit values."""
    coordinator = _coordinator(
        hass,
        mock_entry,
        mock_client,
        {"OID4_1_13": "689", "OID4_1_5": "680"},
    )
    entity = ProliphixClimateEntity(coordinator)

    try:
        assert entity.native_temperature_unit == UnitOfTemperature.FAHRENHEIT
        assert entity.precision == PRECISION_TENTHS
        assert entity.native_current_temperature == 68.9
        assert entity.native_target_temperature == 68.0
    finally:
        await coordinator.async_shutdown()
