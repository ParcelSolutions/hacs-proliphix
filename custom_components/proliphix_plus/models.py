"""Data models for Proliphix Plus."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


def oid_key(oid: str) -> str:
    """Convert OID short id to response key (dots to underscores)."""
    return f"OID{oid.replace('.', '_')}"


def oid_form_key(oid: str) -> str:
    """Convert OID short id to form POST key."""
    return f"OID{oid}"


def flatten_response(parsed: dict[str, list[str]]) -> dict[str, str]:
    """Flatten parse_qs result; dots in keys become underscores."""
    return {
        key.replace(".", "_"): values[-1] if values else ""
        for key, values in parsed.items()
    }


def _schedule_class_index(preset: str) -> int | None:
    """Map a preset name, including legacy aliases, to a day-class index."""
    from .const import PRESET_TO_SCHEDULE_CLASS

    if preset == "sleep":
        preset = "out"
    if preset == "vacation":
        preset = "away"
    return PRESET_TO_SCHEDULE_CLASS.get(preset)


def int_or_none(raw: Any) -> int | None:
    """Parse int or return None."""
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def float_or_none(raw: Any) -> float | None:
    """Parse float or return None."""
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def decidegrees_to_fahrenheit(raw: Any) -> float | None:
    """Convert Proliphix decidegrees Fahrenheit to float Fahrenheit."""
    value = float_or_none(raw)
    if value is None:
        return None
    return round(value / 10, 1)


def setback_to_fahrenheit(raw: Any) -> float | None:
    """Convert a schedule/setback decidegree value, ignoring invalid readings."""
    value = decidegrees_to_fahrenheit(raw)
    # PDP API documents schedule setbacks as 45.0–95.0 F (450–950 decidegrees).
    if value is None or value < 45.0 or value > 95.0:
        return None
    return value


def fahrenheit_to_decidegrees(value: float) -> int:
    """Convert Fahrenheit float to Proliphix decidegrees."""
    return round(value * 10)


def decidegrees_to_celsius(raw: Any) -> float | None:
    """Convert Proliphix decidegrees Fahrenheit to Celsius."""
    fahrenheit = decidegrees_to_fahrenheit(raw)
    if fahrenheit is None:
        return None
    return round(fahrenheit_to_celsius(fahrenheit), 1)


def fahrenheit_to_celsius(fahrenheit: float) -> float:
    """Convert a Fahrenheit temperature to Celsius."""
    return (fahrenheit - 32) * 5 / 9


def celsius_to_fahrenheit(celsius: float) -> float:
    """Convert a Celsius temperature to Fahrenheit."""
    return celsius * 9 / 5 + 32


def _snap_half_step(value: float, step: float, low: float, high: float) -> float:
    """Round onto a half-step grid and keep the result inside the device limits."""
    snapped = math.floor(value / step + 0.5) * step
    snapped = min(high, max(low, snapped))
    return round(snapped, 1)


def snap_fahrenheit_setpoint(fahrenheit: float) -> float:
    """Round to the nearest 0.5 F setpoint from 45 to 95."""
    from .const import SCHEDULE_TEMP_MAX_F, SCHEDULE_TEMP_MIN_F, SCHEDULE_TEMP_STEP_F

    return _snap_half_step(
        fahrenheit, SCHEDULE_TEMP_STEP_F, SCHEDULE_TEMP_MIN_F, SCHEDULE_TEMP_MAX_F
    )


def display_celsius_setpoint(fahrenheit: float) -> float:
    """Show a Fahrenheit setpoint on the 0.5 C grid."""
    from .const import SCHEDULE_TEMP_MAX_C, SCHEDULE_TEMP_MIN_C, SCHEDULE_TEMP_STEP_C

    return _snap_half_step(
        fahrenheit_to_celsius(fahrenheit),
        SCHEDULE_TEMP_STEP_C,
        SCHEDULE_TEMP_MIN_C,
        SCHEDULE_TEMP_MAX_C,
    )


def celsius_setpoint_to_fahrenheit(celsius: float) -> float:
    """Convert a 0.5 C setpoint to the nearest 0.5 F setpoint."""
    return snap_fahrenheit_setpoint(celsius_to_fahrenheit(celsius))


@dataclass
class ProliphixData:
    """Typed thermostat state from OID poll."""

    raw: dict[str, str] = field(default_factory=dict)

    @property
    def dev_name(self) -> str | None:
        return self.raw.get(oid_key("1.2")) or None

    @property
    def site_name(self) -> str | None:
        return self.raw.get(oid_key("1.10.9")) or None

    @property
    def model_name(self) -> str | None:
        return self.raw.get(oid_key("2.7.1")) or None

    @property
    def dev_rev(self) -> str | None:
        return self.raw.get(oid_key("1.3")) or None

    @property
    def dev_app(self) -> str | None:
        return self.raw.get(oid_key("1.7")) or None

    @property
    def name(self) -> str:
        """Device display name."""
        site = self.site_name or ""
        dev = self.dev_name or "Thermostat"
        if site:
            return f"{site}:{dev}"
        return dev

    @property
    def average_temp(self) -> float | None:
        return decidegrees_to_fahrenheit(self.raw.get(oid_key("4.1.13")))

    @property
    def outdoor_temp(self) -> float | None:
        return decidegrees_to_fahrenheit(self.raw.get(oid_key("4.3.2.1")))

    @property
    def setback_heat(self) -> float | None:
        return decidegrees_to_fahrenheit(self.raw.get(oid_key("4.1.5")))

    @property
    def setback_cool(self) -> float | None:
        return decidegrees_to_fahrenheit(self.raw.get(oid_key("4.1.6")))

    @property
    def humidity(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.1.14")))

    @property
    def hvac_mode(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.1.1")))

    @property
    def hvac_state(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.1.2")))

    @property
    def fan_state(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.1.4")))

    @property
    def current_class(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.1.11")))

    @property
    def hold_state(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.1.7")))

    @property
    def vacation_state(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.1.10")))

    @property
    def heat_usage(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.5.1")))

    @property
    def cool_usage(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.5.3")))

    @property
    def fan_usage(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.5.5")))

    @property
    def uptime(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("2.1.1")))

    @property
    def thermostat_time(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("2.5.1")))

    @property
    def active_period(self) -> int | None:
        """Return active schedule period (1–4), or None if hold/unknown."""
        period = int_or_none(self.raw.get(oid_key("4.1.12")))
        if period is None or period < 1 or period > 4:
            return None
        return period

    @property
    def setback_status(self) -> int | None:
        """Return setback status (1=normal/schedule, 2=hold, 3=override)."""
        return int_or_none(self.raw.get(oid_key("4.1.9")))

    @property
    def active_schedule(self) -> str | None:
        """No schedule-name OID exists in the PDP API; kept for diagnostics compat."""
        return None

    @property
    def weekly_day_classes(self) -> list[int | None]:
        """Return Sunday–Saturday day-class assignments."""
        from .const import WEEKLY_SCHEDULE_OIDS

        return [int_or_none(self.raw.get(oid_key(oid))) for oid in WEEKLY_SCHEDULE_OIDS]

    @property
    def weekly_schedule_class(self) -> int | None:
        """Return class when all weekdays share one day class, else None."""
        classes = [value for value in self.weekly_day_classes if value is not None]
        if len(classes) != 7:
            return None
        first = classes[0]
        if all(value == first for value in classes):
            return first
        return None

    @property
    def filter_hours(self) -> int | None:
        return int_or_none(self.raw.get(oid_key("4.6.1")))

    @property
    def vacation_start(self) -> int | None:
        return None

    @property
    def vacation_end(self) -> int | None:
        return None

    def get_oid_value(self, oid: str) -> str | None:
        """Get raw OID value by short id."""
        return self.raw.get(oid_key(oid))

    def get_schedule_temp(
        self, preset: str, period: int, *, heat: bool = True
    ) -> float | None:
        """Get day-class period heat/cool setback in Fahrenheit."""
        from .const import schedule_cool_oid, schedule_heat_oid

        class_index = _schedule_class_index(preset)
        if class_index is None or period < 1 or period > 4:
            return None
        oid = (
            schedule_heat_oid(class_index, period)
            if heat
            else schedule_cool_oid(class_index, period)
        )
        return setback_to_fahrenheit(self.raw.get(oid_key(oid)))

    def get_period_start(self, preset: str, period: int) -> int | None:
        """Return a typical-day period start as minutes from midnight.

        Readings outside 00:00–23:59 are ignored so a bad value is not treated
        as a real start time.
        """
        from .const import PERIOD_START_MAX_MINUTE, schedule_period_start_oid

        class_index = _schedule_class_index(preset)
        if class_index is None or period < 1 or period > 4:
            return None
        minutes = int_or_none(
            self.raw.get(oid_key(schedule_period_start_oid(class_index, period)))
        )
        if minutes is None or minutes < 0 or minutes > PERIOD_START_MAX_MINUTE:
            return None
        return minutes

    def get_preset_temp(self, preset: str, heat: bool = True) -> float | None:
        """Get period-1 setback for a day class."""
        return self.get_schedule_temp(preset, period=1, heat=heat)

    @classmethod
    def from_raw(cls, raw: dict[str, str]) -> ProliphixData:
        """Build ProliphixData from flat response dict."""
        return cls(raw=raw)
