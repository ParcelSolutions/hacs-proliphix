"""Tests for Proliphix models."""

from custom_components.proliphix_plus.models import (
    ProliphixData,
    celsius_setpoint_to_fahrenheit,
    decidegrees_to_celsius,
    decidegrees_to_fahrenheit,
    display_celsius_setpoint,
    fahrenheit_to_decidegrees,
    flatten_response,
    int_or_none,
    oid_key,
    setback_to_fahrenheit,
)


def test_oid_key() -> None:
    """Test OID key conversion."""
    assert oid_key("4.1.13") == "OID4_1_13"


def test_flatten_response() -> None:
    """Test response flattening."""
    parsed = {"OID4.1.13": ["720"], "OID4.1.5": ["700", "680"]}
    flat = flatten_response(parsed)
    assert flat["OID4_1_13"] == "720"
    assert flat["OID4_1_5"] == "680"


def test_decidegrees_to_fahrenheit() -> None:
    """Test temperature conversion from decidegrees."""
    # 720 decidegrees = 72.0 F
    assert decidegrees_to_fahrenheit("720") == 72.0


def test_setback_to_fahrenheit_rejects_invalid() -> None:
    """Invalid setback readings (e.g. class index mistaken for temp) are None."""
    assert setback_to_fahrenheit("2") is None
    assert setback_to_fahrenheit("500") == 50.0


def test_get_schedule_temp() -> None:
    """Schedule period temps use PDP period OIDs."""
    raw = {
        "OID4_4_1_4_3_1": "500",
        "OID4_4_1_5_3_1": "842",
        "OID4_4_1_4_2_1": "608",
        "OID4_4_3_2_1": "1",
        "OID4_4_3_2_2": "1",
        "OID4_4_3_2_3": "1",
        "OID4_4_3_2_4": "1",
        "OID4_4_3_2_5": "1",
        "OID4_4_3_2_6": "1",
        "OID4_4_3_2_7": "1",
    }
    data = ProliphixData.from_raw(raw)
    assert data.get_schedule_temp("away", 1, heat=True) == 50.0
    assert data.get_schedule_temp("away", 1, heat=False) == 84.2
    assert data.get_preset_temp("away", heat=True) == 50.0
    assert data.get_preset_temp("vacation", heat=True) == 50.0
    assert data.get_schedule_temp("out", 1, heat=True) == 60.8
    assert data.get_schedule_temp("sleep", 1, heat=True) == 60.8
    assert data.weekly_schedule_class == 1


def test_get_period_start() -> None:
    """Period start times are minutes from midnight, and out-of-range values are ignored."""
    raw = {
        "OID4_4_1_3_3_1": "300",
        "OID4_4_1_3_2_1": "1500",
    }
    data = ProliphixData.from_raw(raw)
    assert data.get_period_start("away", 1) == 300
    assert data.get_period_start("vacation", 1) == 300
    assert data.get_period_start("out", 1) is None
    assert data.get_period_start("sleep", 1) is None


def test_decidegrees_to_celsius() -> None:
    """Test temperature conversion to Celsius."""
    # 720 decidegrees = 72F = 22.2C
    assert decidegrees_to_celsius("720") == 22.2


def test_celsius_setpoint_snaps_to_nearest_fahrenheit() -> None:
    """A 0.5 C setpoint stores the nearest 0.5 F setpoint."""
    assert display_celsius_setpoint(68.0) == 20.0
    assert display_celsius_setpoint(74.0) == 23.5
    assert celsius_setpoint_to_fahrenheit(20.0) == 68.0
    assert celsius_setpoint_to_fahrenheit(20.5) == 69.0
    assert celsius_setpoint_to_fahrenheit(7.0) == 45.0
    assert celsius_setpoint_to_fahrenheit(35.0) == 95.0


def test_fahrenheit_to_decidegrees() -> None:
    """Test Fahrenheit to decidegrees."""
    assert fahrenheit_to_decidegrees(72.0) == 720


def test_int_or_none() -> None:
    """Test int parsing."""
    assert int_or_none("3") == 3
    assert int_or_none("") is None
    assert int_or_none(None) is None


def test_proliphix_data_properties() -> None:
    """Test ProliphixData property accessors."""
    raw = {
        "OID1_2": "Living Room",
        "OID1_10_9": "Home",
        "OID2_7_1": "NT10e",
        "OID4_1_13": "720",
        "OID4_1_5": "700",
        "OID4_1_11": "1",
        "OID4_1_1": "2",
        "OID4_1_2": "3",
    }
    data = ProliphixData.from_raw(raw)
    assert data.name == "Home:Living Room"
    assert data.average_temp == 72.0
    assert data.setback_heat == 70.0
    assert data.current_class == 1
    assert data.hvac_mode == 2
    assert data.hvac_state == 3
