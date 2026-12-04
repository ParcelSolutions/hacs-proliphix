"""Tests for Proliphix config flow."""

from typing import Any
from unittest.mock import patch

import voluptuous as vol
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proliphix_plus.const import DOMAIN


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
