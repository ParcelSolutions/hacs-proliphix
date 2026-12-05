"""Tests for Proliphix config flow."""

from typing import Any
from unittest.mock import patch

import voluptuous as vol
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proliphix_plus.const import (
    CONF_AUTO_TIME_SYNC,
    CONF_ENFORCE_WEEKLY_SCHEDULE,
    CONF_HEAT_ONLY,
    CONF_SCAN_INTERVAL,
    CONF_TEMPERATURE_UNIT,
    CONF_WEEKLY_SCHEDULE_CLASS,
    DEFAULT_PERIOD_START_MINUTES,
    DOMAIN,
    SCHEDULE_PERIODS,
    TEMP_UNIT_CELSIUS,
    TEMP_UNIT_FAHRENHEIT,
    schedule_period_start_key,
    schedule_setpoint_key,
)
from custom_components.proliphix_plus.models import ProliphixData, oid_key
from custom_components.proliphix_plus.schedule import format_period_start


def _suggested_value(schema: vol.Schema, key: str) -> Any:
    """Return the suggested value for a config flow field."""
    for schema_key in schema.schema:
        if schema_key == key:
            description = getattr(schema_key, "description", None) or {}
            return description.get("suggested_value")
    return None


async def test_user_form(hass: HomeAssistant) -> None:
    """Test config flow shows user form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"


async def test_user_form_invalid_auth(hass: HomeAssistant) -> None:
    """Test config flow with invalid auth."""
    from custom_components.proliphix_plus.config_flow import InvalidAuth

    with patch(
        "custom_components.proliphix_plus.config_flow.validate_input",
        side_effect=InvalidAuth,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "user"},
            data={
                CONF_HOST: "192.168.1.10",
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "wrong",
            },
        )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_auth"


async def test_user_form_success(hass: HomeAssistant) -> None:
    """Test successful config flow."""
    with (
        patch(
            "custom_components.proliphix_plus.config_flow.validate_input",
            return_value={"title": "Home:Thermostat"},
        ),
        patch(
            "custom_components.proliphix_plus.async_setup_entry",
            return_value=True,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "user"},
            data={
                CONF_HOST: "192.168.1.10",
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "secret",
            },
        )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Home:Thermostat"
    assert result["data"][CONF_HOST] == "192.168.1.10"


def _entry(
    *,
    host: str = "192.168.1.10",
    title: str = "Living Room",
) -> MockConfigEntry:
    """Create a thermostat config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=title,
        data={
            CONF_HOST: host,
            CONF_USERNAME: "admin",
            CONF_PASSWORD: "secret",
        },
    )


async def test_reconfigure_form(hass: HomeAssistant) -> None:
    """Test reconfigure form suggests the current host."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "reconfigure", "entry_id": entry.entry_id},
    )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert _suggested_value(result["data_schema"], CONF_HOST) == "192.168.1.10"


async def test_reconfigure_updates_host_only(hass: HomeAssistant) -> None:
    """Test a new host is saved and the device entry stays the same."""
    entry = _entry()
    other = _entry(host="192.168.1.20", title="Hallway")
    entry.add_to_hass(hass)
    other.add_to_hass(hass)
    entry_id = entry.entry_id

    with (
        patch(
            "custom_components.proliphix_plus.config_flow.validate_input",
            return_value={"title": "Different Name"},
        ),
        patch(
            "custom_components.proliphix_plus.async_setup_entry",
            return_value=True,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "reconfigure", "entry_id": entry.entry_id},
            data={
                CONF_HOST: "10.0.0.5",
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "secret",
            },
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.entry_id == entry_id
    assert entry.title == "Living Room"
    assert entry.unique_id is None
    assert entry.data[CONF_HOST] == "10.0.0.5"
    assert entry.data[CONF_USERNAME] == "admin"
    assert entry.data[CONF_PASSWORD] == "secret"
    assert other.data[CONF_HOST] == "192.168.1.20"
    assert other.title == "Hallway"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_reconfigure_cannot_connect(hass: HomeAssistant) -> None:
    """Test a failed connection leaves the stored host unchanged."""
    from custom_components.proliphix_plus.config_flow import CannotConnect

    entry = _entry()
    entry.add_to_hass(hass)

    with patch(
        "custom_components.proliphix_plus.config_flow.validate_input",
        side_effect=CannotConnect,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "reconfigure", "entry_id": entry.entry_id},
            data={
                CONF_HOST: "10.0.0.5",
                CONF_USERNAME: "admin",
                CONF_PASSWORD: "secret",
            },
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"]["base"] == "cannot_connect"
    assert entry.data[CONF_HOST] == "192.168.1.10"
    assert entry.title == "Living Room"


def _options_input(
    *,
    enforce: bool,
    heat_only: bool = False,
    temperature_unit: str = TEMP_UNIT_FAHRENHEIT,
) -> dict:
    """Return the first options step."""
    return {
        CONF_SCAN_INTERVAL: 60,
        CONF_AUTO_TIME_SYNC: False,
        CONF_HEAT_ONLY: heat_only,
        CONF_TEMPERATURE_UNIT: temperature_unit,
        CONF_ENFORCE_WEEKLY_SCHEDULE: enforce,
    }


def _setpoint_input(preset: str, *, heat_only: bool = False) -> dict:
    """Return period start times and temperatures for one typical day."""
    data = {}
    for period in SCHEDULE_PERIODS:
        data[schedule_period_start_key(preset, period)] = format_period_start(
            DEFAULT_PERIOD_START_MINUTES[period]
        )
        data[schedule_setpoint_key(preset, period, heat=True)] = 68
        if not heat_only:
            data[schedule_setpoint_key(preset, period, heat=False)] = 74
    return data


async def test_options_form_shows_schedule_fields(hass: HomeAssistant) -> None:
    """The options form offers enforcement and leaves In and Out on the card."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "init"
    assert CONF_ENFORCE_WEEKLY_SCHEDULE in result["data_schema"].schema
    assert CONF_TEMPERATURE_UNIT in result["data_schema"].schema
    assert "weekly_schedule_class" not in result["data_schema"].schema
    assert (
        _suggested_value(result["data_schema"], CONF_TEMPERATURE_UNIT)
        == TEMP_UNIT_FAHRENHEIT
    )
    assert (
        _suggested_value(result["data_schema"], CONF_ENFORCE_WEEKLY_SCHEDULE) is False
    )


async def test_options_setpoint_steps_when_enforced(hass: HomeAssistant) -> None:
    """Enforcement walks In, Away, and Out setpoint steps before saving."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _options_input(enforce=True),
    )
    assert result["step_id"] == "setpoints_home"
    assert "home_morn_start" in result["data_schema"].schema
    assert "home_day_start" in result["data_schema"].schema
    assert "home_eve_start" in result["data_schema"].schema
    assert "home_night_start" in result["data_schema"].schema
    assert "home_morn_heat" in result["data_schema"].schema
    assert "home_morn_cool" in result["data_schema"].schema
    assert _suggested_value(result["data_schema"], "home_morn_start") == "06:00:00"
    assert _suggested_value(result["data_schema"], "home_morn_heat") == 68.0
    assert _suggested_value(result["data_schema"], "home_morn_cool") == 74.0

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _setpoint_input("home"),
    )
    assert result["step_id"] == "setpoints_away"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _setpoint_input("away"),
    )
    assert result["step_id"] == "setpoints_out"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _setpoint_input("out"),
    )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert "weekly_schedule_class" not in result["data"]
    assert result["data"][CONF_ENFORCE_WEEKLY_SCHEDULE] is True
    assert result["data"]["home_morn_heat"] == 68
    assert result["data"]["home_morn_start"] == "06:00:00"
    assert result["data"]["out_night_cool"] == 74


async def test_options_heat_only_skips_cool_setpoints(hass: HomeAssistant) -> None:
    """Heat-only setpoint steps ask for heat temperatures only."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _options_input(enforce=True, heat_only=True),
    )

    assert result["step_id"] == "setpoints_home"
    assert "home_morn_start" in result["data_schema"].schema
    assert "home_morn_heat" in result["data_schema"].schema
    assert "home_morn_cool" not in result["data_schema"].schema


async def test_options_disabled_keeps_saved_setpoints(hass: HomeAssistant) -> None:
    """Turning enforcement off does not drop setpoints saved earlier."""
    entry = _entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            "home_morn_heat": 70,
            "home_morn_start": "07:30:00",
            "away_night_cool": 76,
        },
    )

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _options_input(enforce=False),
    )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ENFORCE_WEEKLY_SCHEDULE] is False
    assert "weekly_schedule_class" not in result["data"]
    assert result["data"]["home_morn_heat"] == 70
    assert result["data"]["home_morn_start"] == "07:30:00"
    assert result["data"]["away_night_cool"] == 76


async def test_options_keep_saved_status(hass: HomeAssistant) -> None:
    """Saving options keeps the In, Away, or Out status chosen on the card."""
    entry = _entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_WEEKLY_SCHEDULE_CLASS: "away",
            "home_morn_heat": 70,
        },
    )

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _options_input(enforce=False),
    )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_WEEKLY_SCHEDULE_CLASS] == "away"
    assert result["data"]["home_morn_heat"] == 70


async def test_options_prefill_from_thermostat(hass: HomeAssistant) -> None:
    """An unset schedule is prefilled from the thermostat's current values."""
    entry = _entry()
    entry.add_to_hass(hass)
    raw = {oid_key(f"4.4.3.2.{day}"): "3" for day in range(1, 8)}
    raw[oid_key("4.4.1.4.3.1")] = "500"
    raw[oid_key("4.4.1.3.3.1")] = "300"
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = type(
        "Coordinator",
        (),
        {"data": ProliphixData.from_raw(raw)},
    )()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "weekly_schedule_class" not in result["data_schema"].schema

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _options_input(enforce=True),
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _setpoint_input("home"),
    )
    assert result["step_id"] == "setpoints_away"
    assert _suggested_value(result["data_schema"], "away_morn_heat") == 50.0
    assert _suggested_value(result["data_schema"], "away_morn_start") == "05:00:00"


async def test_options_rejects_period_times_out_of_order(hass: HomeAssistant) -> None:
    """A typical day stays on its step when a later period starts earlier."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _options_input(enforce=True),
    )
    submitted = _setpoint_input("home")
    submitted["home_day_start"] = "05:00:00"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        submitted,
    )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "setpoints_home"
    assert result["errors"]["base"] == "period_order"
    assert _suggested_value(result["data_schema"], "home_day_start") == "05:00:00"


def _celsius_setpoint_input(preset: str) -> dict:
    """Return one typical day with 0.5 C setpoints."""
    data = _setpoint_input(preset)
    for period in SCHEDULE_PERIODS:
        data[schedule_setpoint_key(preset, period, heat=True)] = 20.5
        data[schedule_setpoint_key(preset, period, heat=False)] = 23.5
    return data


async def test_options_celsius_setpoints_store_fahrenheit(hass: HomeAssistant) -> None:
    """Celsius schedule fields use 0.5 steps and save the nearest 0.5 F setpoint."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _options_input(enforce=True, temperature_unit=TEMP_UNIT_CELSIUS),
    )

    assert result["step_id"] == "setpoints_home"
    assert _suggested_value(result["data_schema"], "home_morn_heat") == 20.0
    assert _suggested_value(result["data_schema"], "home_morn_cool") == 23.5

    for preset in ("home", "away", "out"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            _celsius_setpoint_input(preset),
        )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TEMPERATURE_UNIT] == TEMP_UNIT_CELSIUS
    assert result["data"]["home_morn_heat"] == 69.0
    assert result["data"]["out_night_cool"] == 74.5
