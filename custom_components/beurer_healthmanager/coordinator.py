from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import BeurerApiError, BeurerAuthError, BeurerHealthManagerApi, record_time
from .const import (
    CATEGORIES,
    DEFAULT_SCAN_MINUTES,
    DOMAIN,
    EVENT_NEW_MEASUREMENT,
    FULL_SYNC_HOURS,
    REPAIR_AFTER_HOURS,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class StatSource:
    """Where a long-term-statistics sensor takes its values from."""

    category: str
    field: str
    positive: bool = False
    unit: str | None = None

    def value(self, rec: dict[str, Any]) -> float | None:
        v = rec.get(self.field)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return None
        if self.positive and v <= 0:
            return None
        return float(v)


@dataclass
class BeurerData:
    # category -> own records (complete history), newest first
    records: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # weight measurements the scale could not assign to a user ("unknown user"), newest first
    unassigned: list[dict[str, Any]] = field(default_factory=list)

    def latest(self, category: str) -> dict[str, Any] | None:
        recs = self.records.get(category)
        return recs[0] if recs else None

    def latest_with(self, category: str, key: str, positive: bool = False) -> dict[str, Any] | None:
        """Newest record of `category` that actually contains a value for `key`.

        Not every measurement has every value (e.g. weight-only entries without body analysis),
        so sensors keep showing the last known value instead of becoming unknown.
        """
        src = StatSource(category, key, positive)
        for rec in self.records.get(category, ()):
            if src.value(rec) is not None:
                return rec
        return None


class BeurerCoordinator(DataUpdateCoordinator[BeurerData]):
    """Polls the cloud for all categories of one HealthManager Pro account."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: BeurerHealthManagerApi) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_MINUTES)
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(minutes=minutes))
        self.api = api
        self.entry = entry
        # unique_id -> source, registered by the sensor platform; used by the history importer
        self.stat_sources: dict[str, StatSource] = {}
        self._cache: dict[str, dict[str, dict[str, Any]]] = {}
        self._last_full = 0.0
        self._seen: dict[str, set[str]] | None = None
        self._failing_since: datetime | None = None

    async def _async_update_data(self) -> BeurerData:
        full = not self._cache or time.monotonic() - self._last_full > FULL_SYNC_HOURS * 3600
        try:
            result = await self.api.get_records(history=full)
        except BeurerAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except BeurerApiError as err:
            self._track_failure(str(err))
            raise UpdateFailed(str(err)) from err
        self._failing_since = None
        self._delete_issue("cloud_unreachable")
        # The cloud interface is undocumented: no known category at all means it has changed.
        if any(c in result.records for c in CATEGORIES):
            self._delete_issue("unexpected_response")
        else:
            _LOGGER.warning("Unexpected response from the beurer cloud, categories: %s", sorted(result.records))
            self._create_issue("unexpected_response")

        if full:
            self._cache = {}
            self._last_full = time.monotonic()
        for category in CATEGORIES:
            cache = self._cache.setdefault(category, {})
            for rec in result.records.get(category, ()):
                cache[str(rec.get("id"))] = rec
            for rec_id in result.deleted.get(category, ()):
                cache.pop(rec_id, None)

        data = BeurerData()
        for category, cache in self._cache.items():
            recs = sorted(cache.values(), key=lambda r: (t.timestamp() if (t := record_time(r)) else 0), reverse=True)
            data.records[category] = [r for r in recs if not r.get("isUserUnknown")]
            if category == "weight":
                data.unassigned = [r for r in recs if r.get("isUserUnknown")]

        self._fire_events(data)
        return data

    # ---- repair issues (Settings -> Repairs) -------------------------------------------------

    def _issue_id(self, key: str) -> str:
        return f"{key}_{self.entry.entry_id}"

    def _create_issue(self, key: str, **placeholders: str) -> None:
        first_name = self.api.first_name
        ir.async_create_issue(
            self.hass, DOMAIN, self._issue_id(key), is_fixable=False, severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={
                "account": f"HealthManager Pro {first_name}" if first_name else "HealthManager Pro",
                **placeholders,
            },
            learn_more_url="https://github.com/xphil-22/ha-beurer-healthmanager/issues",
        )

    def _delete_issue(self, key: str) -> None:
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(key))

    def _track_failure(self, error: str) -> None:
        now = dt_util.utcnow()
        if self._failing_since is None:
            self._failing_since = now
        elif now - self._failing_since >= timedelta(hours=REPAIR_AFTER_HOURS):
            self._create_issue("cloud_unreachable", hours=str(REPAIR_AFTER_HOURS), error=error[:200])

    def _fire_events(self, data: BeurerData) -> None:
        seen = {c: {str(r.get("id")) for r in recs} for c, recs in data.records.items()}
        if self._seen is not None:  # no events for the initial load
            for category, recs in data.records.items():
                for idx in range(len(recs) - 1, -1, -1):  # oldest first
                    rec = recs[idx]
                    if str(rec.get("id")) in self._seen.get(category, set()):
                        continue
                    ts = record_time(rec)
                    previous = recs[idx + 1] if idx + 1 < len(recs) else None
                    self.hass.bus.async_fire(
                        EVENT_NEW_MEASUREMENT,
                        {
                            "entry_id": self.entry.entry_id,
                            "category": category,
                            "measured_at": ts.isoformat() if ts else None,
                            "data": _public(rec),
                            "previous": _public(previous) if previous else None,
                        },
                    )
        self._seen = seen


def _public(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if k != "device"}
