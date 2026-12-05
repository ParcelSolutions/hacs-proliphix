"""Tests for weekly schedule comparison."""

from custom_components.proliphix_plus.const import (
    CONF_ENFORCE_WEEKLY_SCHEDULE,
    CONF_HEAT_ONLY,
    CONF_WEEKLY_SCHEDULE_CLASS,
    DEFAULT_PERIOD_START_MINUTES,
    SCHEDULE_CLASS_ORDER,
    SCHEDULE_PERIODS,
    WEEKLY_SCHEDULE_OIDS,
    schedule_cool_oid,
    schedule_heat_oid,
    schedule_period_start_key,
    schedule_period_start_oid,
    schedule_setpoint_key,
)
from custom_components.proliphix_plus.models import (
    ProliphixData,
    fahrenheit_to_decidegrees,
    oid_key,
)
from custom_components.proliphix_plus.schedule import (
    build_schedule_correction,
    format_period_start,
)


def schedule_options(
    *,
    day_class: str = "home",
    heat: float = 68.0,
    cool: float = 74.0,
    enforce: bool = True,
    heat_only: bool = False,
) -> dict:
    """Build options for one week class, period times, and typical-day setpoints."""
    options: dict = {
        CONF_ENFORCE_WEEKLY_SCHEDULE: enforce,
        CONF_WEEKLY_SCHEDULE_CLASS: day_class,
        CONF_HEAT_ONLY: heat_only,
    }
    for preset in SCHEDULE_CLASS_ORDER:
        for period in SCHEDULE_PERIODS:
            options[schedule_period_start_key(preset, period)] = format_period_start(
                DEFAULT_PERIOD_START_MINUTES[period]
            )
            options[schedule_setpoint_key(preset, period, heat=True)] = heat
            options[schedule_setpoint_key(preset, period, heat=False)] = cool
    return options


def schedule_data(
    *,
    day_class: int = 1,
    heat: float = 68.0,
    cool: float = 74.0,
    overrides: dict[str, str] | None = None,
) -> ProliphixData:
    """Build thermostat state with a uniform week, period times, and temperatures."""
    raw: dict[str, str] = {}
    for oid in WEEKLY_SCHEDULE_OIDS:
        raw[oid_key(oid)] = str(day_class)
    for preset_index in (1, 2, 3):
        for period_index, period in enumerate(SCHEDULE_PERIODS, start=1):
            raw[oid_key(schedule_period_start_oid(preset_index, period_index))] = str(
                DEFAULT_PERIOD_START_MINUTES[period]
            )
            raw[oid_key(schedule_heat_oid(preset_index, period_index))] = str(
                fahrenheit_to_decidegrees(heat)
            )
            raw[oid_key(schedule_cool_oid(preset_index, period_index))] = str(
                fahrenheit_to_decidegrees(cool)
            )
    if overrides:
        raw.update(overrides)
    return ProliphixData.from_raw(raw)


def test_matching_schedule_has_no_payload() -> None:
    """A thermostat that already matches is left alone."""
    correction = build_schedule_correction(
        schedule_data(),
        schedule_options(),
        heat_only=False,
    )
    assert correction is None


def test_tenth_degree_difference_matches() -> None:
    """Values within 0.1 F are treated as equal."""
    data = schedule_data(
        overrides={oid_key(schedule_heat_oid(1, 1)): "681"},
    )
    correction = build_schedule_correction(
        data,
        schedule_options(),
        heat_only=False,
    )
    assert correction is None


def test_matching_status_adds_no_class_oids() -> None:
    """A thermostat already on the saved status is left alone."""
    data = schedule_data(overrides={oid_key("4.1.11"): "1"})
    correction = build_schedule_correction(
        data,
        schedule_options(day_class="home"),
        heat_only=False,
    )
    assert correction is None


def test_wrong_weekday_restores_saved_status() -> None:
    """A weekday that differs from Home Assistant is written back."""
    data = schedule_data(
        overrides={oid_key(WEEKLY_SCHEDULE_OIDS[1]): "3"},
    )
    correction = build_schedule_correction(
        data,
        schedule_options(day_class="home"),
        heat_only=False,
    )
    assert correction is not None
    assert correction.payload[WEEKLY_SCHEDULE_OIDS[1]] == "1"
    assert WEEKLY_SCHEDULE_OIDS[0] not in correction.payload
    assert "4.1.11" not in correction.payload
    assert correction.payload["4.1.9"] == "1"
    assert "2.5.1" not in correction.payload
    assert "status Away -> In" in correction.summary


def test_current_class_restores_saved_status() -> None:
    """CurrentClass is written when it differs and the week already matches."""
    data = schedule_data(overrides={oid_key("4.1.11"): "3"})
    correction = build_schedule_correction(
        data,
        schedule_options(day_class="home"),
        heat_only=False,
    )
    assert correction is not None
    assert set(correction.payload) == {"4.1.11", "4.1.9"}
    assert correction.payload["4.1.11"] == 1
    assert "status Away -> In" in correction.summary


def test_mixed_status_names_both_classes() -> None:
    """Weekdays that disagree are described as mixed."""
    data = schedule_data(
        overrides={
            oid_key(WEEKLY_SCHEDULE_OIDS[0]): "2",
            oid_key(WEEKLY_SCHEDULE_OIDS[1]): "3",
        },
    )
    correction = build_schedule_correction(
        data,
        schedule_options(day_class="home"),
        heat_only=False,
    )
    assert correction is not None
    assert correction.payload[WEEKLY_SCHEDULE_OIDS[0]] == "1"
    assert correction.payload[WEEKLY_SCHEDULE_OIDS[1]] == "1"
    assert "status mixed -> In" in correction.summary


def test_missing_saved_class_skips_status() -> None:
    """Without a Home Assistant status, a differing weekday is not written."""
    options = schedule_options(day_class="home")
    del options[CONF_WEEKLY_SCHEDULE_CLASS]
    data = schedule_data(
        overrides={
            oid_key(WEEKLY_SCHEDULE_OIDS[1]): "3",
            oid_key("4.1.11"): "3",
        },
    )
    correction = build_schedule_correction(
        data,
        options,
        heat_only=False,
    )
    assert correction is None


def test_one_wrong_period_includes_only_that_oid() -> None:
    """A single setpoint change writes that period only."""
    data = schedule_data(
        overrides={oid_key(schedule_heat_oid(1, 1)): "600"},
    )
    correction = build_schedule_correction(
        data,
        schedule_options(heat=68.0),
        heat_only=False,
    )
    assert correction is not None
    assert set(correction.payload) == {schedule_heat_oid(1, 1), "4.1.9"}
    assert correction.payload[schedule_heat_oid(1, 1)] == 680
    assert correction.payload["4.1.9"] == "1"
    assert "In morning heat 60 -> 68" in correction.summary


def test_one_wrong_start_includes_only_that_oid() -> None:
    """A single period start change does not rewrite the other times."""
    options = schedule_options()
    options[schedule_period_start_key("home", "morn")] = "07:00:00"
    correction = build_schedule_correction(
        schedule_data(),
        options,
        heat_only=False,
    )
    assert correction is not None
    assert set(correction.payload) == {schedule_period_start_oid(1, 1), "4.1.9"}
    assert correction.payload[schedule_period_start_oid(1, 1)] == 7 * 60
    assert correction.payload["4.1.9"] == "1"
    assert "In morning 06:00 -> 07:00" in correction.summary
    assert "2.5.1" not in correction.payload


def test_heat_only_ignores_cool() -> None:
    """Cool setpoints are not compared or written for a heat-only install."""
    data = schedule_data(
        overrides={oid_key(schedule_cool_oid(1, 1)): "800"},
    )
    assert (
        build_schedule_correction(
            data,
            schedule_options(),
            heat_only=True,
        )
        is None
    )

    data = schedule_data(
        overrides={
            oid_key(schedule_heat_oid(2, 2)): "600",
            oid_key(schedule_cool_oid(2, 2)): "800",
        },
    )
    correction = build_schedule_correction(
        data,
        schedule_options(),
        heat_only=True,
    )
    assert correction is not None
    assert schedule_cool_oid(2, 2) not in correction.payload
    assert correction.payload[schedule_heat_oid(2, 2)] == 680
