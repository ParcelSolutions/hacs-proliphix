"""Run pytest after Home Assistant has aliased httpx.

Home Assistant 2026.11 and newer replace httpx during import. The pytest
plugin imports httpx first, so this process imports Home Assistant before
pytest loads that plugin.
"""

from __future__ import annotations

import sys

import homeassistant  # noqa: F401
import homeassistant.components.logger as ha_logger

# The pytest plugin still calls a helper Home Assistant removed in 2026.11.
# Our tests do not change logger levels, so the missing cleanup can be a no-op.
if not hasattr(ha_logger, "_clear_logger_overwrites"):

    def _clear_logger_overwrites(_hass: object) -> None:
        """Ignore logger cleanup from the older pytest plugin."""

    ha_logger._clear_logger_overwrites = _clear_logger_overwrites  # type: ignore[attr-defined]

import pytest

if __name__ == "__main__":
    raise SystemExit(pytest.main(sys.argv[1:]))
