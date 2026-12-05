"""Load the integration once against a mocked thermostat."""

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proliphix_plus import services
from custom_components.proliphix_plus.climate import ProliphixClimateEntity
from custom_components.proliphix_plus.const import (
    CLASS_AWAY,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_TEMPERATURE_UNIT,
    CONF_USERNAME,
    CONF_WEEKLY_SCHEDULE_CLASS,
    DOMAIN,
    TEMP_UNIT_CELSIUS,
    WEEKLY_SCHEDULE_OIDS,
)
from custom_components.proliphix_plus.models import ProliphixData, oid_key

_PRESET_LABELS = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "proliphix_plus"
        / "translations"
        / "en.json"
    ).read_text(encoding="utf-8")
)["entity"]["climate"]["thermostat"]["state_attributes"]["preset_mode"]["state"]


@pytest.fixture(autouse=True)
def _reset_service_registration() -> Iterator[None]:
    """Each Home Assistant instance needs the services registered again."""
    services.SERVICES_REGISTERED = False
    yield
    services.SERVICES_REGISTERED = False


def _client(data: ProliphixData) -> MagicMock:
    """A thermostat client that returns one poll and records writes."""
    client = MagicMock()
    client.get_state = AsyncMock(return_value=data)
    client.set_preset = AsyncMock()
    client.set_temperature = AsyncMock()
    client.write_oids = AsyncMock()
    client.clock_value = MagicMock(return_value=0)
    return client


def _entry(**options: object) -> MockConfigEntry:
    """One thermostat config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOST: "192.168.1.10",
            CONF_USERNAME: "admin",
            CONF_PASSWORD: "secret",
        },
        options=options,
        unique_id="hall",
    )


def _thermostat_data(*, heat: str | None = None) -> ProliphixData:
    """One poll: In for the whole week, heating, 68.9 F indoors."""
    raw = {oid_key(oid): "1" for oid in WEEKLY_SCHEDULE_OIDS}
    raw[oid_key("1.2")] = "Hall"
    raw[oid_key("4.1.13")] = "689"
    raw[oid_key("4.1.1")] = "2"
    raw[oid_key("4.1.11")] = "1"
    if heat is not None:
        raw[oid_key("4.1.5")] = heat
    return ProliphixData.from_raw(raw)


async def _async_setup(
    hass: HomeAssistant, entry: ConfigEntry, client: MagicMock
) -> None:
    """Set up the entry with the mocked client."""
    with patch(
        "custom_components.proliphix_plus.ProliphixClient",
        return_value=client,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


def _entity_id(hass: HomeAssistant, domain: Platform, unique_id: str) -> str:
    """Return the entity id registered for this thermostat."""
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


async def test_setup_exposes_presets_sensor_and_set_away(
    hass: HomeAssistant,
) -> None:
    """A loaded thermostat offers In, Away, and Out, and set_away remembers Away."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry = _entry()
    entry.add_to_hass(hass)
    client = _client(_thermostat_data())
    await _async_setup(hass, entry, client)

    climate_id = _entity_id(hass, Platform.CLIMATE, f"{entry.entry_id}_climate")
    sensor_id = _entity_id(hass, Platform.SENSOR, f"{entry.entry_id}_temperature")

    climate = hass.states.get(climate_id)
    assert climate is not None
    assert climate.attributes["preset_mode"] == "home"
    assert [_PRESET_LABELS[mode] for mode in climate.attributes["preset_modes"]] == [
        "In",
        "Out",
        "Away",
    ]

    sensor = hass.states.get(sensor_id)
    assert sensor is not None
    assert sensor.state == "68.9"
    assert sensor.attributes["unit_of_measurement"] == UnitOfTemperature.FAHRENHEIT

    await hass.services.async_call(DOMAIN, "set_away", blocking=True)
    await hass.async_block_till_done()

    client.set_preset.assert_awaited_once_with(CLASS_AWAY)
    assert entry.options[CONF_WEEKLY_SCHEDULE_CLASS] == "away"

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_celsius_card_writes_fahrenheit_once(hass: HomeAssistant) -> None:
    """The card shows the snapped Celsius target and the service writes Fahrenheit once."""
    hass.config.units = METRIC_SYSTEM
    entry = _entry(**{CONF_TEMPERATURE_UNIT: TEMP_UNIT_CELSIUS})
    entry.add_to_hass(hass)
    client = _client(_thermostat_data(heat="680"))
    await _async_setup(hass, entry, client)

    assert "temperature_unit" not in ProliphixClimateEntity.__dict__
    assert "current_temperature" not in ProliphixClimateEntity.__dict__
    assert "target_temperature" not in ProliphixClimateEntity.__dict__

    climate_id = _entity_id(hass, Platform.CLIMATE, f"{entry.entry_id}_climate")
    climate = hass.states.get(climate_id)
    assert climate is not None
    assert climate.attributes["temperature"] == 20.0

    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": climate_id, "temperature": 20.5},
        blocking=True,
    )
    await hass.async_block_till_done()

    client.set_temperature.assert_awaited_once_with(69.0, None)

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
