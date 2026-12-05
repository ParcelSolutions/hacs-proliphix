"""Tests for Proliphix coordinator."""

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.proliphix_plus.api import ProliphixConnectionError
from custom_components.proliphix_plus.const import (
    CONF_ENFORCE_WEEKLY_SCHEDULE,
    schedule_heat_oid,
)
from custom_components.proliphix_plus.coordinator import ProliphixDataUpdateCoordinator
from custom_components.proliphix_plus.models import ProliphixData, oid_key
from tests.test_schedule import schedule_data, schedule_options


@pytest.fixture
def mock_entry(hass: HomeAssistant) -> ConfigEntry:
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
    client.get_state = AsyncMock(
        return_value=ProliphixData.from_raw({"OID1_2": "Thermostat"})
    )
    client.clock_value = MagicMock(return_value=1000000)
    return client


async def test_coordinator_update_success(
    hass: HomeAssistant, mock_entry: ConfigEntry, mock_client: MagicMock
) -> None:
    """Test successful coordinator update."""
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    data = await coordinator._async_update_data()
    assert data.dev_name == "Thermostat"
    assert coordinator.last_successful_sync is not None
    assert coordinator.last_error is None


async def test_coordinator_update_connection_error(
    hass: HomeAssistant, mock_entry: ConfigEntry, mock_client: MagicMock
) -> None:
    """Test coordinator update with connection error."""
    mock_client.get_state = AsyncMock(side_effect=ProliphixConnectionError("fail"))
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    assert coordinator.last_error is not None


async def test_schedule_check_skipped_when_disabled(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Enforcement off does not write, even when the thermostat differs."""
    mock_entry.options = schedule_options(enforce=False, day_class="home")
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    coordinator.async_set_updated_data(schedule_data(day_class=3))

    with caplog.at_level(logging.INFO):
        await coordinator._async_enforce_weekly_schedule(None)

    mock_client.write_oids.assert_not_called()
    assert "Weekly schedule check" not in caplog.text


async def test_schedule_check_leaves_the_week_class_alone(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A class chosen on the thermostat card is not written back."""
    mock_entry.options = schedule_options(day_class="home")
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    coordinator.async_set_updated_data(schedule_data(day_class=3))

    with caplog.at_level(logging.INFO):
        await coordinator._async_enforce_weekly_schedule(None)
        await hass.async_block_till_done()

    try:
        mock_client.write_oids.assert_not_called()
        assert "Weekly schedule check: times and setpoints match" in caplog.text
    finally:
        await coordinator.async_shutdown()


async def test_schedule_check_logs_match_without_writing(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A matching thermostat is logged and not written."""
    mock_entry.options = schedule_options()
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    coordinator.async_set_updated_data(schedule_data())

    with caplog.at_level(logging.INFO):
        await coordinator._async_enforce_weekly_schedule(None)

    mock_client.write_oids.assert_not_called()
    assert "Weekly schedule check: times and setpoints match" in caplog.text


async def test_schedule_check_logs_failed_write(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failed correction is logged and does not raise."""
    mock_entry.options = schedule_options()
    mock_client.write_oids = AsyncMock(side_effect=ProliphixConnectionError("down"))
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    coordinator.async_set_updated_data(
        schedule_data(overrides={oid_key(schedule_heat_oid(1, 1)): "600"})
    )

    with caplog.at_level(logging.WARNING):
        await coordinator._async_enforce_weekly_schedule(None)

    assert "Weekly schedule check failed: down" in caplog.text


async def test_schedule_check_starts_when_enforced(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
) -> None:
    """Startup runs the check immediately and the listener can be cancelled."""
    mock_entry.options = schedule_options()
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    coordinator.async_set_updated_data(
        schedule_data(overrides={oid_key(schedule_heat_oid(1, 1)): "600"})
    )

    await coordinator.async_setup_weekly_schedule_check()
    await hass.async_block_till_done()
    try:
        mock_client.write_oids.assert_awaited_once()
        assert coordinator._unsub_schedule_check is not None
    finally:
        await coordinator.async_shutdown()
    assert coordinator._unsub_schedule_check is None


async def test_schedule_check_not_started_when_disabled(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
) -> None:
    """Enforcement off does not install the 15-minute listener."""
    mock_entry.options = {CONF_ENFORCE_WEEKLY_SCHEDULE: False}
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)

    await coordinator.async_setup_weekly_schedule_check()
    mock_client.write_oids.assert_not_called()
    assert coordinator._unsub_schedule_check is None
