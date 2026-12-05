"""Config flow for Proliphix Plus."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TimeSelector,
)

from .api import ProliphixAuthError, ProliphixClient, ProliphixConnectionError
from .const import (
    CONF_AUTO_TIME_SYNC,
    CONF_ENFORCE_WEEKLY_SCHEDULE,
    CONF_HEAT_ONLY,
    CONF_SCAN_INTERVAL,
    CONF_TEMPERATURE_UNIT,
    CONF_WEEKLY_SCHEDULE_CLASS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TEMPERATURE_UNIT,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    SCHEDULE_CLASS_ORDER,
    SCHEDULE_PERIODS,
    SCHEDULE_TEMP_MAX_C,
    SCHEDULE_TEMP_MAX_F,
    SCHEDULE_TEMP_MIN_C,
    SCHEDULE_TEMP_MIN_F,
    SCHEDULE_TEMP_STEP_C,
    SCHEDULE_TEMP_STEP_F,
    TEMP_UNIT_CELSIUS,
    TEMPERATURE_UNITS,
    schedule_period_start_key,
    schedule_setpoint_key,
)
from .models import (
    ProliphixData,
    celsius_setpoint_to_fahrenheit,
    display_celsius_setpoint,
)
from .schedule import (
    iter_schedule_setpoints,
    period_starts_in_order,
    suggested_period_start,
    suggested_setpoint,
    suggested_week_class,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(
            CONF_SCAN_INTERVAL,
            default=DEFAULT_SCAN_INTERVAL,
        ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=600)),
        vol.Required(CONF_AUTO_TIME_SYNC, default=False): bool,
    }
)


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, str]:
    """Validate credentials by connecting to the thermostat."""
    session = async_get_clientsession(hass)
    client = ProliphixClient(
        data[CONF_HOST],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        session,
    )
    try:
        state = await client.get_state()
    except ProliphixAuthError as err:
        raise InvalidAuth from err
    except (ProliphixConnectionError, aiohttp.ClientError) as err:
        raise CannotConnect from err

    return {"title": state.name}


class CannotConnect(Exception):
    """Unable to connect to thermostat."""


class InvalidAuth(Exception):
    """Invalid authentication."""


class ProliphixPlusConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Proliphix Plus."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._async_abort_entries_match(
                {
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_USERNAME: user_input[CONF_USERNAME],
                }
            )
            try:
                info = await validate_input(self.hass, user_input)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(title=info["title"], data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Update host and credentials without changing the device."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            # Skip this entry; another thermostat on the same host still aborts.
            self._async_abort_entries_match(
                {
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_USERNAME: user_input[CONF_USERNAME],
                }
            )
            try:
                # Confirm the new address answers. Do not apply its name:
                # the entry title and device stay as they are.
                await validate_input(self.hass, user_input)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_HOST: user_input[CONF_HOST],
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA,
                {
                    CONF_HOST: entry.data.get(CONF_HOST),
                    CONF_USERNAME: entry.data.get(CONF_USERNAME),
                    CONF_PASSWORD: entry.data.get(CONF_PASSWORD),
                },
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> ProliphixPlusOptionsFlow:
        """Get the options flow."""
        return ProliphixPlusOptionsFlow()


_PERIOD_START_SELECTOR = TimeSelector()


def _setpoint_selector(celsius: bool) -> NumberSelector:
    """Return the temperature box for the unit selected on the first step."""
    if celsius:
        return NumberSelector(
            NumberSelectorConfig(
                min=SCHEDULE_TEMP_MIN_C,
                max=SCHEDULE_TEMP_MAX_C,
                step=SCHEDULE_TEMP_STEP_C,
                unit_of_measurement=UnitOfTemperature.CELSIUS,
                mode=NumberSelectorMode.BOX,
            )
        )
    return NumberSelector(
        NumberSelectorConfig(
            min=SCHEDULE_TEMP_MIN_F,
            max=SCHEDULE_TEMP_MAX_F,
            step=SCHEDULE_TEMP_STEP_F,
            unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
            mode=NumberSelectorMode.BOX,
        )
    )


_TEMPERATURE_UNIT_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=list(TEMPERATURE_UNITS),
        translation_key="temperature_unit",
        mode=SelectSelectorMode.DROPDOWN,
    )
)

_WEEK_CLASS_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=list(SCHEDULE_CLASS_ORDER),
        translation_key="day_class",
        mode=SelectSelectorMode.DROPDOWN,
    )
)


class ProliphixPlusOptionsFlow(OptionsFlow):
    """Handle options flow."""

    def __init__(self) -> None:
        """Initialize the collected options."""
        super().__init__()
        self._options: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage options."""
        if user_input is not None:
            self._options = dict(user_input)
            # Keep times and setpoints from the previous save. Later steps replace
            # the ones the user can still edit, including cool when heat-only is off.
            self._keep_saved_setpoints()
            if not user_input[CONF_ENFORCE_WEEKLY_SCHEDULE]:
                return self.async_create_entry(title="", data=self._options)
            return await self.async_step_setpoints_home()

        options = self.config_entry.options
        data = self._thermostat_data()
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_SCAN_INTERVAL): vol.All(
                            vol.Coerce(int),
                            vol.Range(min=MIN_SCAN_INTERVAL, max=600),
                        ),
                        vol.Required(CONF_AUTO_TIME_SYNC): bool,
                        vol.Required(CONF_HEAT_ONLY): bool,
                        vol.Required(CONF_TEMPERATURE_UNIT): _TEMPERATURE_UNIT_SELECTOR,
                        vol.Required(CONF_ENFORCE_WEEKLY_SCHEDULE): bool,
                        vol.Required(CONF_WEEKLY_SCHEDULE_CLASS): _WEEK_CLASS_SELECTOR,
                    }
                ),
                {
                    CONF_SCAN_INTERVAL: options.get(
                        CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                    ),
                    CONF_AUTO_TIME_SYNC: options.get(CONF_AUTO_TIME_SYNC, False),
                    CONF_HEAT_ONLY: options.get(CONF_HEAT_ONLY, False),
                    CONF_TEMPERATURE_UNIT: options.get(
                        CONF_TEMPERATURE_UNIT, DEFAULT_TEMPERATURE_UNIT
                    ),
                    CONF_ENFORCE_WEEKLY_SCHEDULE: options.get(
                        CONF_ENFORCE_WEEKLY_SCHEDULE, False
                    ),
                    CONF_WEEKLY_SCHEDULE_CLASS: suggested_week_class(options, data),
                },
            ),
        )

    async def async_step_setpoints_home(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Collect In typical-day setpoints."""
        return await self._async_setpoint_step("home", user_input)

    async def async_step_setpoints_away(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Collect Away typical-day setpoints."""
        return await self._async_setpoint_step("away", user_input)

    async def async_step_setpoints_out(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Collect Out typical-day setpoints."""
        return await self._async_setpoint_step("out", user_input)

    async def _async_setpoint_step(
        self, preset: str, user_input: dict[str, Any] | None
    ) -> FlowResult:
        """Show one typical day, then advance to the next."""
        if user_input is not None:
            # Each period has to start later in the day than the one before it.
            # Stay on this step until the four times are in that order.
            if not period_starts_in_order(user_input, preset):
                return self.async_show_form(
                    step_id=f"setpoints_{preset}",
                    data_schema=self._setpoint_schema(preset, user_input),
                    errors={"base": "period_order"},
                )
            self._options.update(self._stored_setpoints(preset, user_input))
            if preset == "home":
                return await self.async_step_setpoints_away()
            if preset == "away":
                return await self.async_step_setpoints_out()
            return self.async_create_entry(title="", data=self._options)

        return self.async_show_form(
            step_id=f"setpoints_{preset}",
            data_schema=self._setpoint_schema(preset),
        )

    def _setpoint_schema(
        self, preset: str, submitted: dict[str, Any] | None = None
    ) -> vol.Schema:
        """Build start time and temperature fields for one typical day."""
        options = self.config_entry.options
        data = self._thermostat_data()
        heat_only = bool(self._options.get(CONF_HEAT_ONLY))
        celsius = self._options.get(CONF_TEMPERATURE_UNIT) == TEMP_UNIT_CELSIUS
        setpoint_selector = _setpoint_selector(celsius)
        entered = submitted or {}
        fields: dict[Any, Any] = {}
        suggested: dict[str, Any] = {}
        for period_index, period_key in enumerate(SCHEDULE_PERIODS, start=1):
            start_key = schedule_period_start_key(preset, period_key)
            fields[vol.Required(start_key)] = _PERIOD_START_SELECTOR
            suggested[start_key] = entered.get(start_key) or suggested_period_start(
                options, data, preset, period_index
            )
            heat_key = schedule_setpoint_key(preset, period_key, heat=True)
            fields[vol.Required(heat_key)] = setpoint_selector
            suggested[heat_key] = entered.get(
                heat_key,
                self._display_setpoint(
                    suggested_setpoint(options, data, preset, period_index, heat=True)
                ),
            )
            if heat_only:
                continue
            cool_key = schedule_setpoint_key(preset, period_key, heat=False)
            fields[vol.Required(cool_key)] = setpoint_selector
            suggested[cool_key] = entered.get(
                cool_key,
                self._display_setpoint(
                    suggested_setpoint(options, data, preset, period_index, heat=False)
                ),
            )
        return self.add_suggested_values_to_schema(vol.Schema(fields), suggested)

    def _display_setpoint(self, fahrenheit: float) -> float:
        """Return a stored Fahrenheit setpoint in the unit the form is using."""
        if self._options.get(CONF_TEMPERATURE_UNIT) == TEMP_UNIT_CELSIUS:
            return display_celsius_setpoint(fahrenheit)
        return fahrenheit

    def _stored_setpoints(
        self, preset: str, user_input: dict[str, Any]
    ) -> dict[str, Any]:
        """Store temperatures as Fahrenheit. Celsius snaps to the nearest 0.5 F."""
        stored = dict(user_input)
        if self._options.get(CONF_TEMPERATURE_UNIT) != TEMP_UNIT_CELSIUS:
            return stored
        for period_key in SCHEDULE_PERIODS:
            for heat in (True, False):
                key = schedule_setpoint_key(preset, period_key, heat=heat)
                raw = stored.get(key)
                if isinstance(raw, bool) or raw is None or raw == "":
                    continue
                try:
                    stored[key] = celsius_setpoint_to_fahrenheit(float(raw))
                except (TypeError, ValueError):
                    continue
        return stored

    def _keep_saved_setpoints(self) -> None:
        """Copy previously saved period times and temperatures into the new options."""
        saved = self.config_entry.options
        for preset in SCHEDULE_CLASS_ORDER:
            for period_key in SCHEDULE_PERIODS:
                start_key = schedule_period_start_key(preset, period_key)
                if start_key in saved and start_key not in self._options:
                    self._options[start_key] = saved[start_key]
        for preset, _period_index, period_key, heat in iter_schedule_setpoints(
            heat_only=False
        ):
            key = schedule_setpoint_key(preset, period_key, heat=heat)
            if key in saved and key not in self._options:
                self._options[key] = saved[key]

    def _thermostat_data(self) -> ProliphixData | None:
        """Return the latest poll, if the thermostat is already set up."""
        domain_data = self.hass.data.get(DOMAIN)
        if not isinstance(domain_data, dict):
            return None
        coordinator = domain_data.get(self.config_entry.entry_id)
        if coordinator is None:
            return None
        data = getattr(coordinator, "data", None)
        if isinstance(data, ProliphixData):
            return data
        return None
