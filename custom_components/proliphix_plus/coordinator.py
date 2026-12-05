"""Data update coordinator for Proliphix Plus."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ProliphixAuthError,
    ProliphixClient,
    ProliphixConnectionError,
)
from .const import (
    CLASS_TO_PRESET,
    CONF_AUTO_TIME_SYNC,
    CONF_ENFORCE_WEEKLY_SCHEDULE,
    CONF_WEEKLY_SCHEDULE_CLASS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    WEEKLY_SCHEDULE_CHECK_MINUTES,
    WEEKLY_SCHEDULE_OIDS,
)
from .helpers import get_entry_options, is_heat_only
from .models import ProliphixData, oid_key
from .schedule import SCHEDULE_PRESET_LABELS, build_schedule_correction

_LOGGER = logging.getLogger(__name__)


class ProliphixDataUpdateCoordinator(DataUpdateCoordinator[ProliphixData]):
    """Coordinator for Proliphix thermostat polling."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        client: ProliphixClient,
        entry: ConfigEntry,
    ) -> None:
        """Initialize coordinator."""
        self.client = client
        options = getattr(entry, "options", None) or {}
        scan_interval = options.get("scan_interval", DEFAULT_SCAN_INTERVAL)
        self.last_successful_sync: datetime | None = None
        self.last_error: str | None = None
        self._unsub_schedule_check: Any = None

        # Pass the entry explicitly. The coordinator otherwise reads a context
        # variable that is empty in tests and outside the setup task.
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )

    async def _async_update_data(self) -> ProliphixData:
        """Fetch data from thermostat."""
        try:
            data = await self.client.get_state()
        except ProliphixAuthError as err:
            self.last_error = str(err)
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except ProliphixConnectionError as err:
            self.last_error = str(err)
            raise UpdateFailed(f"Connection failed: {err}") from err
        except Exception as err:
            self.last_error = str(err)
            raise UpdateFailed(f"Unexpected error: {err}") from err

        # A timestamp sensor rejects a naive clock. This is Home Assistant's time.
        self.last_successful_sync = dt_util.now()
        self.last_error = None

        # Optional auto time sync if drift > 60 seconds
        options = get_entry_options(self.config_entry)
        if options.get(CONF_AUTO_TIME_SYNC):
            await self._maybe_sync_time(data)

        return data

    async def async_setup_weekly_schedule_check(self) -> None:
        """Start the 15-minute check, and run it once immediately."""
        self._cancel_weekly_schedule_check()
        options = get_entry_options(self.config_entry)
        if not options.get(CONF_ENFORCE_WEEKLY_SCHEDULE):
            return
        self._unsub_schedule_check = async_track_time_interval(
            self.hass,
            self._async_enforce_weekly_schedule,
            timedelta(minutes=WEEKLY_SCHEDULE_CHECK_MINUTES),
        )
        await self._async_enforce_weekly_schedule(None)

    def _cancel_weekly_schedule_check(self) -> None:
        """Stop the schedule check listener."""
        if self._unsub_schedule_check is not None:
            self._unsub_schedule_check()
            self._unsub_schedule_check = None

    async def async_shutdown(self) -> None:
        """Cancel the schedule check and stop polling."""
        self._cancel_weekly_schedule_check()
        await super().async_shutdown()

    async def _async_save_schedule_class(self, preset: str) -> None:
        """Remember the In, Away, or Out status chosen in Home Assistant."""
        if preset not in SCHEDULE_PRESET_LABELS:
            return
        options = dict(get_entry_options(self.config_entry))
        if options.get(CONF_WEEKLY_SCHEDULE_CLASS) == preset:
            return
        options[CONF_WEEKLY_SCHEDULE_CLASS] = preset
        self.hass.config_entries.async_update_entry(self.config_entry, options=options)

    async def _async_seed_schedule_class(self, data: ProliphixData) -> None:
        """Store the thermostat status once, when Home Assistant has not chosen one.

        A uniform week is the status. A mixed week uses CurrentClass. This check
        does not write that value back; later checks do.
        """
        class_value = data.weekly_schedule_class
        if class_value is None:
            class_value = data.current_class
        if class_value is None:
            return
        preset = CLASS_TO_PRESET.get(class_value)
        if preset is None:
            return
        await self._async_save_schedule_class(preset)
        _LOGGER.info(
            "Weekly schedule check: remembered status %s",
            SCHEDULE_PRESET_LABELS[preset],
        )

    async def _async_enforce_weekly_schedule(self, _now: datetime | None) -> None:
        """Rewrite period times, setpoints, and occupancy status when they differ.

        A match leaves the thermostat alone so it can keep running its schedule.
        The status is the one last chosen in Home Assistant. The first check
        remembers the thermostat status when Home Assistant has not chosen one,
        and does not write it back. HVAC mode, fan, hold, vacation, and the
        clock are not written here.
        """
        options = get_entry_options(self.config_entry)
        if not options.get(CONF_ENFORCE_WEEKLY_SCHEDULE):
            return
        data = self.data
        if data is None:
            _LOGGER.warning("Weekly schedule check skipped: no thermostat data")
            return
        try:
            correction = build_schedule_correction(
                data,
                options,
                heat_only=is_heat_only(self.config_entry),
            )
        except Exception:
            _LOGGER.exception("Weekly schedule check failed")
            return
        # Remember before any write so this pass does not push a status that
        # Home Assistant has not chosen yet.
        had_saved_status = (
            options.get(CONF_WEEKLY_SCHEDULE_CLASS) in SCHEDULE_PRESET_LABELS
        )
        if not had_saved_status:
            await self._async_seed_schedule_class(data)
        if correction is None:
            if had_saved_status:
                _LOGGER.info(
                    "Weekly schedule check: times, setpoints, and status match"
                )
            else:
                _LOGGER.info("Weekly schedule check: times and setpoints match")
            return
        _LOGGER.info("Weekly schedule check: correcting %s", correction.summary)
        try:
            await self.client.write_oids(correction.payload)
        except (ProliphixAuthError, ProliphixConnectionError) as err:
            _LOGGER.warning("Weekly schedule check failed: %s", err)
            return
        except Exception:
            _LOGGER.exception("Weekly schedule check failed")
            return
        await self.async_request_refresh()

    async def _maybe_sync_time(self, data: ProliphixData) -> None:
        """Sync clock if drift exceeds 60 seconds."""
        device_time = data.thermostat_time
        if device_time is None:
            return
        expected = self.client.clock_value()
        drift = abs(expected - device_time)
        if drift > 60:
            _LOGGER.info("Thermostat clock drifted by %d seconds, syncing", drift)
            try:
                await self.client.sync_time()
            except (ProliphixAuthError, ProliphixConnectionError) as err:
                _LOGGER.warning("Auto time sync failed: %s", err)

    def _apply_preset_locally(self, class_value: int) -> ProliphixData:
        """Update cached OID state so climate target updates without a full poll."""
        if self.data is None:
            return ProliphixData()
        raw = dict(self.data.raw)
        for oid in WEEKLY_SCHEDULE_OIDS:
            raw[oid_key(oid)] = str(class_value)
        raw[oid_key("4.1.11")] = str(class_value)
        # Resume schedule (not override) so target uses class period setpoints.
        raw[oid_key("4.1.9")] = "1"
        period_raw = raw.get(oid_key("4.1.12"), "0") or "0"
        try:
            period = int(period_raw)
        except ValueError:
            period = 0
        if period < 1 or period > 4:
            raw[oid_key("4.1.12")] = "1"
        return ProliphixData.from_raw(raw)

    async def async_set_preset(self, class_value: int) -> None:
        """Set day-class preset, update UI immediately, refresh in background."""
        await self.client.set_preset(class_value)
        self.async_set_updated_data(self._apply_preset_locally(class_value))
        preset = CLASS_TO_PRESET.get(class_value)
        if preset is not None:
            await self._async_save_schedule_class(preset)
        self.hass.async_create_task(self.async_request_refresh())

    async def async_sync_time(self) -> None:
        """Sync thermostat time."""
        await self.client.sync_time()
        await self.async_request_refresh()

    async def async_write_oids(self, oids: dict[str, Any]) -> None:
        """Write OIDs and refresh."""
        await self.client.write_oids(oids)
        await self.async_request_refresh()

    async def async_read_oid(self, oid: str) -> str | None:
        """Read a single OID."""
        return await self.client.read_oid(oid)

    async def async_write_oid(self, oid: str, value: Any) -> None:
        """Write a single OID and refresh."""
        await self.client.write_oid(oid, value)
        await self.async_request_refresh()
