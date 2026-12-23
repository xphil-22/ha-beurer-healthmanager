"""Diagnostics: shows which categories/fields the cloud delivers, to help add proper sensors."""
from __future__ import annotations

from typing import Any

from aiobeurer import BeurerApiError
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from . import BeurerConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, "comment", "name", "id", "ocrDeviceName", "unique_id", "title"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: BeurerConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    data = coordinator.data
    categories: dict[str, Any] = {}
    if data:
        for category, recs in data.records.items():
            if not recs:
                continue
            fields: dict[str, set[str]] = {}
            for rec in recs:
                for k, v in rec.items():
                    fields.setdefault(k, set()).add(type(v).__name__)
            categories[category] = {
                "count": len(recs),
                "fields": {k: sorted(v) for k, v in sorted(fields.items())},
                # Latest entry with free text/ids/MAC removed; values are needed to infer units.
                "latest": async_redact_data(recs[0], TO_REDACT),
            }
        categories["unassigned_weight_count"] = len(data.unassigned)

    # Unit settings of the app (e.g. glucoseFormat) – needed to map units correctly.
    try:
        profile = await coordinator.api.get_profile()
        formats = {k: v for k, v in profile.items() if k.endswith("Format")}
        # Field names only (no values): shows whether the cloud offers e.g. a goal weight.
        profile_fields: list[str] | dict[str, str] = sorted(profile)
    except BeurerApiError as err:
        formats = {"error": str(err)}
        profile_fields = {"error": str(err)}

    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT | {"data"}),
        "region": entry.data.get("region"),
        "unit_formats": formats,
        "profile_fields": profile_fields,
        "statistics_sources": sorted(f"{s.category}.{s.field}" for s in coordinator.stat_sources.values()),
        "categories": categories,
    }
