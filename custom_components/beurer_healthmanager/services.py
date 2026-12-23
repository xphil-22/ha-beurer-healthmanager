"""Action `beurer_healthmanager.get_measurements`: returns stored measurements as response data."""
from __future__ import annotations

import re
from typing import Any

import voluptuous as vol
from aiobeurer import record_time
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import CATEGORIES, DOMAIN, SERVICE_GET_MEASUREMENTS

# Translation keys must be snake_case: blood_pressure -> bloodPressure (the cloud's name).
OPTIONS: dict[str, str] = {re.sub(r"(?<=[a-z])([A-Z])", r"_\1", c).lower(): c for c in CATEGORIES}

ATTR_CONFIG_ENTRY = "config_entry_id"
ATTR_CATEGORY = "category"
ATTR_START = "start"
ATTR_END = "end"
ATTR_LIMIT = "limit"
MAX_LIMIT = 1000

SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required(ATTR_CATEGORY): vol.In(OPTIONS),
        vol.Optional(ATTR_START): cv.datetime,
        vol.Optional(ATTR_END): cv.datetime,
        vol.Optional(ATTR_LIMIT, default=100): vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_LIMIT)),
    }
)

# Internal bookkeeping, not part of the response.
_HIDDEN = {"id", "device", "syncUpdate", "itemUpdate"}


def _entry_records(hass: HomeAssistant, entry_id: str, category: str) -> list[dict[str, Any]]:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_found")
    if entry.state is not ConfigEntryState.LOADED or entry.runtime_data.data is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
    return entry.runtime_data.data.records.get(category) or []


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def get_measurements(call: ServiceCall) -> ServiceResponse:
        records = _entry_records(hass, call.data[ATTR_CONFIG_ENTRY], OPTIONS[call.data[ATTR_CATEGORY]])
        start = dt_util.as_utc(call.data[ATTR_START]) if ATTR_START in call.data else None
        end = dt_util.as_utc(call.data[ATTR_END]) if ATTR_END in call.data else None
        out: list[dict[str, Any]] = []
        for rec in records:  # newest first
            ts = record_time(rec)
            if (start or end) and ts is None:
                continue
            if (end and ts > end) or (start and ts < start):  # type: ignore[operator]
                continue
            out.append({"measured_at": ts.isoformat() if ts else None,
                        **{k: v for k, v in rec.items() if k not in _HIDDEN}})
            if len(out) >= call.data[ATTR_LIMIT]:
                break
        return {"category": call.data[ATTR_CATEGORY], "count": len(out), "measurements": out}

    hass.services.async_register(
        DOMAIN, SERVICE_GET_MEASUREMENTS, get_measurements, schema=SCHEMA, supports_response=SupportsResponse.ONLY
    )
