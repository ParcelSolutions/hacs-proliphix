"""Tests for Proliphix coordinator."""

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proliphix_plus.api import ProliphixConnectionError
from custom_components.proliphix_plus.const import (
    CLASS_AWAY,
    CONF_ENFORCE_WEEKLY_SCHEDULE,
    CONF_WEEKLY_SCHEDULE_CLASS,
    DOMAIN,
    WEEKLY_SCHEDULE_OIDS,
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


async def test_schedule_check_restores_saved_status(
    hass: HomeAssistant,
    mock_entry: ConfigEntry,
    mock_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A status chosen in Home Assistant is written back when the week differs."""
    mock_entry.options = schedule_options(day_class="home")
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, mock_entry)
    coordinator.async_set_updated_data(schedule_data(day_class=3))

    with caplog.at_level(logging.INFO):
        await coordinator._async_enforce_weekly_schedule(None)
        await hass.async_block_till_done()

    try:
        mock_client.write_oids.assert_awaited_once()
        payload = mock_client.write_oids.await_args.args[0]
        assert payload["4.1.9"] == "1"
        for oid in WEEKLY_SCHEDULE_OIDS:
            assert payload[oid] == "1"
        assert "4.1.11" not in payload
        assert "status Away -> In" in caplog.text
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
    assert "Weekly schedule check: times, setpoints, and status match" in caplog.text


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


async def test_schedule_check_seeds_missing_status_without_writing(
    hass: HomeAssistant,
    mock_client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The first check remembers a uniform week and does not write it back."""
    options = schedule_options(day_class="home")
    del options[CONF_WEEKLY_SCHEDULE_CLASS]
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options)
    entry.add_to_hass(hass)
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, entry)
    coordinator.async_set_updated_data(schedule_data(day_class=3))

    with caplog.at_level(logging.INFO):
        await coordinator._async_enforce_weekly_schedule(None)

    mock_client.write_oids.assert_not_called()
    assert entry.options[CONF_WEEKLY_SCHEDULE_CLASS] == "away"
    assert "Weekly schedule check: remembered status Away" in caplog.text
    assert "Weekly schedule check: times and setpoints match" in caplog.text


async def test_schedule_check_seeds_mixed_week_then_corrects(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """A mixed week is remembered from CurrentClass, then later checks correct it."""
    options = schedule_options()
    del options[CONF_WEEKLY_SCHEDULE_CLASS]
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options)
    entry.add_to_hass(hass)
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, entry)
    coordinator.async_set_updated_data(
        schedule_data(
            day_class=1,
            overrides={
                oid_key(WEEKLY_SCHEDULE_OIDS[1]): "3",
                oid_key("4.1.11"): "3",
            },
        )
    )

    try:
        await coordinator._async_enforce_weekly_schedule(None)
        mock_client.write_oids.assert_not_called()
        assert entry.options[CONF_WEEKLY_SCHEDULE_CLASS] == "away"

        await coordinator._async_enforce_weekly_schedule(None)
        mock_client.write_oids.assert_awaited_once()
        payload = mock_client.write_oids.await_args.args[0]
        for index, oid in enumerate(WEEKLY_SCHEDULE_OIDS):
            if index == 1:
                assert oid not in payload
            else:
                assert payload[oid] == "3"
        assert "4.1.11" not in payload
        assert payload["4.1.9"] == "1"
    finally:
        await coordinator.async_shutdown()


async def test_set_preset_stores_status(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Choosing Away on the card remembers that status for later checks."""
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={})
    entry.add_to_hass(hass)
    mock_client.set_preset = AsyncMock()
    mock_client.write_oids = AsyncMock()
    coordinator = ProliphixDataUpdateCoordinator(hass, mock_client, entry)
    coordinator.async_set_updated_data(schedule_data())

    try:
        await coordinator.async_set_preset(CLASS_AWAY)
        await hass.async_block_till_done()

        mock_client.set_preset.assert_awaited_once_with(CLASS_AWAY)
        assert entry.options[CONF_WEEKLY_SCHEDULE_CLASS] == "away"
    finally:
        await coordinator.async_shutdown()
