"""Async Proliphix API client."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

import aiohttp
from homeassistant.util import dt as dt_util

from .const import (
    CLASS_AWAY,
    CLASS_HOME,
    CLASS_OUT,
    HOLD_OFF,
    MAX_ATTEMPTS,
    POLL_OIDS,
    RETRY_DELAY,
    TIMEOUT,
    WEEKLY_SCHEDULE_OIDS,
)
from .models import (
    ProliphixData,
    fahrenheit_to_decidegrees,
    flatten_response,
    oid_form_key,
)

_LOGGER = logging.getLogger(__name__)

# Temporary crash instrumentation. PDP R1.11 section 8 limits sustained traffic,
# and several writes below target objects the spec marks read-only or undocumented.
_DEBUG_LOG_PATH = Path(
    r"c:\Users\janca\Documents\code\hacs-proliphix\debug-c53688.log"
)
_debug_guard = threading.Lock()
_debug_inflight = 0
_debug_last_mono = 0.0
_debug_last_uptime: int | None = None
_UNDOCUMENTED_GETS = {"2.2.1", "4.1.7", "4.1.8", "4.6.1"}
_RISKY_WRITES = {
    "2.2.1": "undocumented-reboot",
    "4.1.4": "fan-state-readonly",
    "4.1.7": "undocumented-hold",
    "4.1.8": "undocumented",
    "4.1.11": "current-class-readonly",
    "4.1.12": "active-period-do-not-set",
    "4.6.1": "undocumented-filter",
}


def _debug_short_oid(key: Any) -> str:
    """Return the numeric OID from a form key or a short id."""
    text = str(key)
    if text.lower() == "submit":
        return ""
    if text.upper().startswith("OID"):
        return text[3:]
    return text


def _debug_risky(endpoint: str, oids: dict[str, Any]) -> list[dict[str, Any]]:
    """Flag OIDs the PDP R1.11 spec says not to get or set this way."""
    found: list[dict[str, Any]] = []
    for key, value in oids.items():
        short = _debug_short_oid(key)
        if not short:
            continue
        reason = None
        if endpoint == "get" and short in _UNDOCUMENTED_GETS:
            reason = "undocumented-get"
        elif endpoint == "pdp":
            reason = _RISKY_WRITES.get(short)
            if short == "4.1.10" and str(value) == "0":
                reason = "current-period-zero"
            elif short == "4.1.9":
                reason = "setback-status"
            elif short == "4.1.10":
                reason = "current-period"
        if reason is not None:
            found.append({"oid": short, "value": value, "reason": reason})
    return found


def _debug_write(hypothesis_id: str, message: str, data: dict[str, Any]) -> None:
    """Append one NDJSON debug line. Never include credentials."""
    record = {
        "sessionId": "c53688",
        "hypothesisId": hypothesis_id,
        "location": "api.py:communicate",
        "message": message,
        "data": data,
        "timestamp": int(time.time() * 1000),
    }
    try:
        line = json.dumps(record, default=str) + "\n"
        with _debug_guard:
            with _DEBUG_LOG_PATH.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except Exception:
        return


def _debug_response_facts(text: str) -> dict[str, Any]:
    """Pull failure markers and uptime out of a thermostat body."""
    global _debug_last_uptime
    uptime: int | None = None
    for token in ("OID2.1.1=", "OID2_1_1="):
        index = text.find(token)
        if index < 0:
            continue
        raw = text[index + len(token) :].split("&", 1)[0].strip()
        if raw.isdigit():
            uptime = int(raw)
        break
    dropped = (
        _debug_last_uptime is not None
        and uptime is not None
        and uptime + 5 < _debug_last_uptime
    )
    if uptime is not None:
        _debug_last_uptime = uptime
    return {
        "failed5": text.count("FAILED5"),
        "failed6": text.count("FAILED6"),
        "failed8": text.count("FAILED8"),
        "please_try_again": "please try again" in text.lower(),
        "uptime": uptime,
        "uptime_dropped": dropped,
        "response_len": len(text),
    }


def _debug_note_request(
    endpoint: str, oids: dict[str, Any], body: str
) -> dict[str, Any]:
    """Record request size, spacing, and spec-risky OIDs before the POST."""
    global _debug_inflight, _debug_last_mono
    now = time.monotonic()
    with _debug_guard:
        gap_ms = (
            None
            if _debug_last_mono == 0
            else int((now - _debug_last_mono) * 1000)
        )
        _debug_last_mono = now
        _debug_inflight += 1
        inflight = _debug_inflight
    short_ids = [short for key in oids if (short := _debug_short_oid(key))]
    info = {
        "endpoint": endpoint,
        "oid_count": len(short_ids),
        "body_len": len(body.encode("utf-8")),
        "gap_ms": gap_ms,
        "inflight": inflight,
        "trailing_amp": body.endswith("&"),
        "started": now,
        "risky": _debug_risky(endpoint, oids),
    }
    # #region agent log
    _debug_write("A", "request", info)
    # #endregion
    return info


class ProliphixAuthError(Exception):
    """Authentication failed."""


class ProliphixConnectionError(Exception):
    """Connection to thermostat failed."""


class ProliphixClient:
    """Async HTTP client for Proliphix OID API."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        session: aiohttp.ClientSession,
    ) -> None:
        """Initialize client."""
        self._host = host.rstrip("/")
        if not self._host.startswith("http"):
            self._host = f"http://{self._host}"
        self._username = username
        self._password = password
        self._session = session
        self._auth = aiohttp.BasicAuth(username, password)

    @property
    def host(self) -> str:
        """Return configured host."""
        return self._host

    async def communicate(
        self,
        endpoint: str,
        oids: dict[str, Any],
    ) -> tuple[int, dict[str, str]]:
        """POST form data to /get or /pdp. Returns (http_code, parsed response)."""
        url = f"{self._host}/{endpoint}"
        body = urlencode(oids)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        last_code = 0
        response_text = ""
        response_meta: dict[str, Any] = {}
        # #region agent log
        debug_request = _debug_note_request(endpoint, oids, body)
        # #endregion

        try:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                if attempt > 1:
                    await asyncio.sleep(RETRY_DELAY)
                try:
                    timeout = aiohttp.ClientTimeout(total=TIMEOUT)
                    async with self._session.post(
                        url,
                        data=body,
                        headers=headers,
                        auth=self._auth,
                        timeout=timeout,
                    ) as response:
                        last_code = response.status
                        response_text = await response.text()
                        response_meta = {
                            "server": response.headers.get("Server"),
                            "connection": response.headers.get("Connection"),
                            "error": None,
                        }
                except (TimeoutError, aiohttp.ClientError) as err:
                    _LOGGER.debug("Attempt %d failed: %s", attempt, err)
                    last_code = 0
                    response_text = ""
                    response_meta = {
                        "server": None,
                        "connection": None,
                        "error": type(err).__name__,
                    }

                # #region agent log
                facts = _debug_response_facts(response_text)
                _debug_write(
                    "D",
                    "response",
                    {
                        "endpoint": endpoint,
                        "attempt": attempt,
                        "oid_count": debug_request["oid_count"],
                        "gap_ms": debug_request["gap_ms"],
                        "inflight": debug_request["inflight"],
                        "http_code": last_code,
                        "elapsed_ms": int(
                            (time.monotonic() - debug_request["started"]) * 1000
                        ),
                        **response_meta,
                        **facts,
                    },
                )
                # #endregion

                if last_code == 200:
                    break
        finally:
            global _debug_inflight
            with _debug_guard:
                _debug_inflight = max(0, _debug_inflight - 1)

        if last_code == 401:
            raise ProliphixAuthError("Invalid username or password")
        if last_code == 0:
            raise ProliphixConnectionError("Could not connect to thermostat")

        parsed = parse_qs(response_text, keep_blank_values=True)
        flat = flatten_response(parsed)
        return last_code, flat

    async def read_oids(self, oids: list[str]) -> dict[str, str]:
        """Read one or more OIDs."""
        payload = {oid_form_key(oid): "" for oid in oids}
        payload["submit"] = "Submit"
        _code, raw = await self.communicate("get", payload)
        return raw

    async def write_oids(self, oids: dict[str, Any]) -> dict[str, str]:
        """Write one or more OIDs."""
        payload = {oid_form_key(k): v for k, v in oids.items()}
        payload["submit"] = "Submit"
        _code, raw = await self.communicate("pdp", payload)
        return raw

    async def get_state(self) -> ProliphixData:
        """Poll all standard OIDs and return typed state."""
        raw = await self.read_oids(POLL_OIDS)
        return ProliphixData.from_raw(raw)

    def clock_value(self) -> int:
        """Compute OID 2.5.1 clock value for current HA timezone."""
        now = dt_util.now()
        offset = now.utcoffset()
        if offset is None:
            return int(now.timestamp())
        # Proliphix stores local time as UTC epoch + UTC offset
        return int(now.timestamp()) + int(offset.total_seconds())

    async def sync_time(self) -> None:
        """Sync thermostat clock with Home Assistant."""
        await self.write_oids({"2.5.1": self.clock_value()})

    async def set_time(self, timestamp: int) -> None:
        """Set thermostat clock to a specific epoch timestamp."""
        await self.write_oids({"2.5.1": timestamp})

    async def set_preset(self, class_value: int) -> None:
        """Set every weekday to a day class (In/Out/Away) and resume schedule.

        Only updates weekly class assignment and CurrentClass. Period heat/cool
        setpoints already stored on the thermostat are left unchanged.
        """
        if class_value not in (CLASS_HOME, CLASS_OUT, CLASS_AWAY):
            raise ValueError(f"Invalid day class: {class_value}")

        payload: dict[str, Any] = {
            oid: str(class_value) for oid in WEEKLY_SCHEDULE_OIDS
        }
        payload["2.5.1"] = self.clock_value()
        payload["4.1.11"] = class_value
        payload["4.1.9"] = "1"
        await self.write_oids(payload)

    async def set_home(self) -> None:
        """Activate In/Home for the whole week."""
        await self.set_preset(CLASS_HOME)

    async def set_away(self) -> None:
        """Activate Away for the whole week."""
        await self.set_preset(CLASS_AWAY)

    async def set_out(self) -> None:
        """Activate Out for the whole week."""
        await self.set_preset(CLASS_OUT)

    async def set_sleep(self) -> None:
        """Back-compat alias for Out."""
        await self.set_out()

    async def resume_schedule(self) -> None:
        """Resume programmed schedule (clear hold)."""
        await self.write_oids({"4.1.7": HOLD_OFF, "4.1.9": "1"})

    async def set_hold(self, hold_type: int) -> None:
        """Set hold state (temporary or permanent)."""
        await self.write_oids({"4.1.7": hold_type, "4.1.9": "1"})

    async def set_temperature(
        self,
        heat: float | None,
        cool: float | None,
        *,
        commit_schedule: bool = False,
    ) -> None:
        """Set heat and/or cool setback temperatures.

        By default this does not send OID 4.1.9. Including schedule commit with a
        setpoint write makes the thermostat discard the new temps on this firmware.
        """
        oids: dict[str, Any] = {}
        if heat is not None:
            oids["4.1.5"] = fahrenheit_to_decidegrees(heat)
        if cool is not None:
            oids["4.1.6"] = fahrenheit_to_decidegrees(cool)
        if not oids:
            return
        if commit_schedule:
            oids["4.1.9"] = "1"
        await self.write_oids(oids)

    async def set_hvac_mode(self, mode: int) -> None:
        """Set HVAC mode."""
        await self.write_oids({"4.1.1": mode, "4.1.9": "1"})

    async def set_fan_mode(self, mode: int) -> None:
        """Set fan mode."""
        await self.write_oids({"4.1.4": mode, "4.1.9": "1"})

    async def set_vacation(
        self,
        start: int,
        end: int,
        heat: float,
        cool: float | None = None,
    ) -> None:
        """Apply Away-class setbacks for all periods (vacation-style setpoint)."""
        del start, end  # PDP R1.11 has no reliable vacation date OIDs on this path.
        await self.set_preset_temperature("away", heat=heat, cool=cool)

    async def clear_vacation(self) -> None:
        """Disable vacation mode when firmware supports it."""
        await self.write_oids({"4.1.10": 0, "4.1.9": "1"})

    async def set_schedule_temperature(
        self,
        preset: str,
        period: int,
        heat: float | None,
        cool: float | None,
    ) -> None:
        """Set one day-class period heat and/or cool setback."""
        from .const import (
            PRESET_TO_SCHEDULE_CLASS,
            schedule_cool_oid,
            schedule_heat_oid,
        )

        class_index = PRESET_TO_SCHEDULE_CLASS.get(preset)
        if class_index is None:
            raise ValueError(f"Unknown schedule preset: {preset}")
        if period < 1 or period > 4:
            raise ValueError(f"Invalid schedule period: {period}")

        oids: dict[str, Any] = {"4.1.9": "1"}
        if heat is not None:
            oids[schedule_heat_oid(class_index, period)] = fahrenheit_to_decidegrees(
                heat
            )
        if cool is not None:
            oids[schedule_cool_oid(class_index, period)] = fahrenheit_to_decidegrees(
                cool
            )
        await self.write_oids(oids)

    async def set_preset_temperature(
        self, preset: str, heat: float | None, cool: float | None
    ) -> None:
        """Set all four periods for a day class to the same heat/cool values."""
        from .const import (
            PRESET_TO_SCHEDULE_CLASS,
            schedule_cool_oid,
            schedule_heat_oid,
        )

        class_index = PRESET_TO_SCHEDULE_CLASS.get(preset)
        if class_index is None:
            raise ValueError(f"Unknown schedule preset: {preset}")

        oids: dict[str, Any] = {"4.1.9": "1"}
        for period in range(1, 5):
            if heat is not None:
                oids[schedule_heat_oid(class_index, period)] = (
                    fahrenheit_to_decidegrees(heat)
                )
            if cool is not None:
                oids[schedule_cool_oid(class_index, period)] = (
                    fahrenheit_to_decidegrees(cool)
                )
        await self.write_oids(oids)

    async def reboot(self) -> None:
        """Reboot the thermostat."""
        await self.write_oids({"2.2.1": 1})

    async def read_oid(self, oid: str) -> str | None:
        """Read a single OID by short id."""
        raw = await self.read_oids([oid])
        from .models import oid_key

        return raw.get(oid_key(oid))

    async def write_oid(self, oid: str, value: Any) -> None:
        """Write a single OID by short id."""
        await self.write_oids({oid: value})

    async def async_close(self) -> None:
        """Close is a no-op; session owned by HA."""
        return
