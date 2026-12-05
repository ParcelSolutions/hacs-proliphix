"""Schedule helpers for Proliphix Plus.

Home Assistant stores the start time of each period, the period setpoints for
each typical day, and the In, Away, or Out status last chosen on the thermostat
card. The coordinator compares that stored schedule with the thermostat and
writes only the values that differ.

Upload and download of a full schedule file are still unimplemented.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError

from .const import (
    CLASS_TO_PRESET,
    CONF_WEEKLY_SCHEDULE_CLASS,
    DEFAULT_PERIOD_START_MINUTES,
    DEFAULT_SCHEDULE_COOL_F,
    DEFAULT_SCHEDULE_HEAT_F,
    PERIOD_START_MAX_MINUTE,
    PRESET_TO_SCHEDULE_CLASS,
    SCHEDULE_CLASS_ORDER,
    SCHEDULE_PERIODS,
    SETPOINT_MATCH_TOLERANCE_F,
    WEEKLY_SCHEDULE_OIDS,
    schedule_cool_oid,
    schedule_heat_oid,
    schedule_period_start_key,
    schedule_period_start_oid,
    schedule_setpoint_key,
)
from .models import ProliphixData, fahrenheit_to_decidegrees, int_or_none

if TYPE_CHECKING:
    from .coordinator import ProliphixDataUpdateCoordinator

# Log and form labels. Keys stay home/away/out to match the climate presets.
SCHEDULE_PRESET_LABELS: dict[str, str] = {
    "home": "In",
    "away": "Away",
    "out": "Out",
}
SCHEDULE_PERIOD_LABELS: dict[str, str] = {
    "morn": "morning",
    "day": "day",
    "eve": "evening",
    "night": "night",
}


@dataclass(frozen=True)
class ScheduleCorrection:
    """OID write that restores period times, setpoints, and occupancy status."""

    payload: dict[str, Any]
    summary: str


def iter_schedule_setpoints(*, heat_only: bool) -> Iterator[tuple[str, int, str, bool]]:
    """Yield preset, period index, period key, and whether the value is heat.

    Cool periods are omitted when the install has no cooling.
    """
    for preset in SCHEDULE_CLASS_ORDER:
        for period_index, period_key in enumerate(SCHEDULE_PERIODS, start=1):
            yield preset, period_index, period_key, True
            if not heat_only:
                yield preset, period_index, period_key, False


def suggested_setpoint(
    options: Mapping[str, Any],
    data: ProliphixData | None,
    preset: str,
    period: int,
    *,
    heat: bool,
) -> float:
    """Return a saved, device, or default temperature for the options form."""
    period_key = SCHEDULE_PERIODS[period - 1]
    key = schedule_setpoint_key(preset, period_key, heat=heat)
    saved = _float_or_none(options.get(key))
    if saved is not None:
        return saved
    if data is not None:
        current = data.get_schedule_temp(preset, period, heat=heat)
        if current is not None:
            return current
    if heat:
        return DEFAULT_SCHEDULE_HEAT_F
    return DEFAULT_SCHEDULE_COOL_F


def suggested_period_start(
    options: Mapping[str, Any],
    data: ProliphixData | None,
    preset: str,
    period: int,
) -> str:
    """Return a saved, device, or default start time for the options form."""
    period_key = SCHEDULE_PERIODS[period - 1]
    saved = minutes_from_time(
        options.get(schedule_period_start_key(preset, period_key))
    )
    if saved is not None:
        return format_period_start(saved)
    if data is not None:
        current = data.get_period_start(preset, period)
        if current is not None:
            return format_period_start(current)
    return format_period_start(DEFAULT_PERIOD_START_MINUTES[period_key])


def period_starts_in_order(times: Mapping[str, Any], preset: str) -> bool:
    """Return True when morning, day, evening, and night start later in order."""
    minutes: list[int] = []
    for period_key in SCHEDULE_PERIODS:
        parsed = minutes_from_time(
            times.get(schedule_period_start_key(preset, period_key))
        )
        if parsed is None:
            return False
        minutes.append(parsed)
    return all(later > earlier for earlier, later in itertools.pairwise(minutes))


def format_period_start(minutes: int) -> str:
    """Format minutes from midnight as the HH:MM:SS value a time field stores."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


def minutes_from_time(raw: Any) -> int | None:
    """Parse HH:MM, HH:MM:SS, or minutes from midnight. Rejects other values."""
    if isinstance(raw, bool) or raw is None or raw == "":
        return None
    if isinstance(raw, int):
        return raw if 0 <= raw <= PERIOD_START_MAX_MINUTE else None
    if isinstance(raw, float) and raw == int(raw):
        value = int(raw)
        return value if 0 <= value <= PERIOD_START_MAX_MINUTE else None
    if not isinstance(raw, str):
        return None
    parts = raw.strip().split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        if len(parts) == 3:
            second = int(parts[2])
        else:
            second = 0
    except ValueError:
        return None
    if hour < 0 or hour > 23 or minute < 0 or minute > 59 or second < 0 or second > 59:
        return None
    return hour * 60 + minute


def build_schedule_correction(
    data: ProliphixData,
    options: Mapping[str, Any],
    *,
    heat_only: bool,
) -> ScheduleCorrection | None:
    """Build one write when the status, period times, or setpoints differ.

    Returns None when the thermostat already matches. The payload includes a
    weekday or CurrentClass only when it differs from the status saved by Home
    Assistant. It never includes the clock, HVAC mode, fan, hold, or vacation.
    Time, setpoint, and status changes include only the values that differ.
    """
    payload: dict[str, Any] = {}
    parts: list[str] = []
    _append_status_correction(data, options, payload, parts)

    for preset, period_index, period_key, heat in iter_schedule_setpoints(
        heat_only=heat_only
    ):
        key = schedule_setpoint_key(preset, period_key, heat=heat)
        wanted = _float_or_none(options.get(key))
        if wanted is None:
            continue
        current = data.get_schedule_temp(preset, period_index, heat=heat)
        if current is not None and abs(current - wanted) <= SETPOINT_MATCH_TOLERANCE_F:
            continue
        class_index = PRESET_TO_SCHEDULE_CLASS[preset]
        oid = (
            schedule_heat_oid(class_index, period_index)
            if heat
            else schedule_cool_oid(class_index, period_index)
        )
        payload[oid] = fahrenheit_to_decidegrees(wanted)
        kind = "heat" if heat else "cool"
        parts.append(
            f"{SCHEDULE_PRESET_LABELS[preset]} {SCHEDULE_PERIOD_LABELS[period_key]} "
            f"{kind} {_format_temp(current)} -> {_format_temp(wanted)}"
        )

    for preset in SCHEDULE_CLASS_ORDER:
        for period_index, period_key in enumerate(SCHEDULE_PERIODS, start=1):
            wanted_minutes = minutes_from_time(
                options.get(schedule_period_start_key(preset, period_key))
            )
            if wanted_minutes is None:
                continue
            current_minutes = data.get_period_start(preset, period_index)
            if current_minutes == wanted_minutes:
                continue
            oid = schedule_period_start_oid(
                PRESET_TO_SCHEDULE_CLASS[preset], period_index
            )
            payload[oid] = wanted_minutes
            parts.append(
                f"{SCHEDULE_PRESET_LABELS[preset]} {SCHEDULE_PERIOD_LABELS[period_key]} "
                f"{_format_clock(current_minutes)} -> {_format_clock(wanted_minutes)}"
            )

    if not payload:
        return None
    # Commit once, whether the status, the times, the setpoints, or any of them changed.
    payload["4.1.9"] = "1"
    return ScheduleCorrection(payload=payload, summary="; ".join(parts))


def _append_status_correction(
    data: ProliphixData,
    options: Mapping[str, Any],
    payload: dict[str, Any],
    parts: list[str],
) -> None:
    """Add weekday and CurrentClass writes when they differ from Home Assistant.

    A missing reading is left alone. The check writes a value only when the
    thermostat reports a different In, Away, or Out status.
    """
    preset = options.get(CONF_WEEKLY_SCHEDULE_CLASS)
    if preset not in PRESET_TO_SCHEDULE_CLASS:
        return
    wanted = PRESET_TO_SCHEDULE_CLASS[preset]
    observed: list[int] = []
    for oid in WEEKLY_SCHEDULE_OIDS:
        current = int_or_none(data.get_oid_value(oid))
        if current is None or current == wanted:
            continue
        payload[oid] = str(wanted)
        observed.append(current)
    current_class = data.current_class
    if current_class is not None and current_class != wanted:
        # Same type set_preset writes for CurrentClass.
        payload["4.1.11"] = wanted
        observed.append(current_class)
    if not observed:
        return
    unique = set(observed)
    if len(unique) == 1:
        current_label = _class_label(unique.pop())
    else:
        current_label = "mixed"
    parts.append(f"status {current_label} -> {_class_label(wanted)}")


def _class_label(class_value: int) -> str:
    """Return the card label for a day class, or unset when it is unknown."""
    preset = CLASS_TO_PRESET.get(class_value)
    if preset is None:
        return "unset"
    return SCHEDULE_PRESET_LABELS[preset]


def _format_clock(minutes: int | None) -> str:
    """Format minutes from midnight for the check log."""
    if minutes is None:
        return "unset"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _format_temp(value: float | None) -> str:
    """Format a Fahrenheit value for the check log."""
    if value is None:
        return "unset"
    rounded = round(value, 1)
    if rounded == int(rounded):
        return str(int(rounded))
    return str(rounded)


def _float_or_none(raw: Any) -> float | None:
    """Parse an option temperature, ignoring blanks and booleans."""
    if isinstance(raw, bool) or raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


async def async_upload_schedule(
    coordinator: ProliphixDataUpdateCoordinator,
    schedule_data: str | None,
) -> None:
    """Upload a schedule to the thermostat.

    Planned for v1.1 — raises until full schedule editor is implemented.
    """
    raise HomeAssistantError(
        "Schedule upload is not yet implemented (planned for v1.1)"
    )


async def async_download_schedule(
    coordinator: ProliphixDataUpdateCoordinator,
) -> dict[str, Any]:
    """Download the current schedule from the thermostat.

    Planned for v1.1 — raises until full schedule parser is implemented.
    """
    raise HomeAssistantError(
        "Schedule download is not yet implemented (planned for v1.1)"
    )
