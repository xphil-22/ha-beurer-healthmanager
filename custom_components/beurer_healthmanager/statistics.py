"""Import measurements with their real timestamps into the long-term statistics of the sensors.

Home Assistant records a sensor value at the time it is polled, not at the time it was measured,
and it knows nothing about measurements from before the integration was installed. This module
writes one hourly statistics row per measurement hour into the sensor's own statistic, so the
statistics graphs show the complete history at the correct time.

To stay consistent with the recorder:
- the metadata (unit, unit class, mean type) is taken from the statistic the recorder created for
  the sensor; nothing is imported before the recorder has created it (about an hour after setup);
- only completed hours that the recorder has already compiled are written (import = upsert), so the
  recorder never overwrites the imported rows afterwards.
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from aiobeurer import record_time
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
# Hour H is compiled by the recorder shortly after H+1h; leave some margin.
COMPILE_MARGIN = timedelta(hours=1, minutes=15)


class HistoryImporter:
    def __init__(self, hass: HomeAssistant, coordinator) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self._store: Store[dict[str, list[str]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{coordinator.entry.entry_id}.imported"
        )
        self._imported: dict[str, set[str]] | None = None
        self._lock = asyncio.Lock()

    async def async_run(self) -> None:
        if "recorder" not in self.hass.config.components or self.coordinator.data is None:
            return
        if self._lock.locked():
            return
        async with self._lock:
            try:
                await self._run()
            except Exception:  # never break polling because of statistics
                _LOGGER.exception("Importing measurement history into statistics failed")

    async def _run(self) -> None:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import async_import_statistics, get_metadata
        from homeassistant.util.unit_conversion import BaseUnitConverter

        if self._imported is None:
            stored = await self._store.async_load() or {}
            self._imported = {uid: set(ids) for uid, ids in stored.items()}

        registry = er.async_get(self.hass)
        targets: dict[str, tuple[str, Any]] = {}  # entity_id -> (unique_id, source)
        for uid, src in self.coordinator.stat_sources.items():
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, uid)
            entry = registry.async_get(entity_id) if entity_id else None
            if entry and not entry.disabled:
                targets[entity_id] = (uid, src)
        if not targets:
            return

        metadata = await get_instance(self.hass).async_add_executor_job(
            lambda: get_metadata(self.hass, statistic_ids=set(targets))
        )
        ready_before = dt_util.utcnow() - COMPILE_MARGIN
        data = self.coordinator.data
        changed = False

        for entity_id, (uid, src) in targets.items():
            if entity_id not in metadata:
                continue  # recorder has not created the statistic yet – retry on a later poll
            meta = dict(metadata[entity_id][1])
            convert = _converter(meta, src.unit, BaseUnitConverter)
            if convert is None:
                continue

            done = self._imported.setdefault(uid, set())
            by_hour: dict[datetime, list[float]] = defaultdict(list)
            pending_hours: set[datetime] = set()
            new_ids: list[str] = []
            for rec in data.records.get(src.category, ()):
                value, ts = src.value(rec), record_time(rec)
                if value is None or ts is None:
                    continue
                hour = dt_util.as_utc(ts).replace(minute=0, second=0, microsecond=0)
                if hour + timedelta(hours=1) > ready_before:
                    continue
                by_hour[hour].append(convert(value))
                rec_id = str(rec.get("id"))
                if rec_id not in done:
                    pending_hours.add(hour)
                    new_ids.append(rec_id)
            if not pending_hours:
                continue

            rows = [
                {"start": hour, "mean": sum(v) / len(v), "min": min(v), "max": max(v)}
                for hour, v in sorted(by_hour.items())
                if hour in pending_hours
            ]
            async_import_statistics(self.hass, meta, rows)
            done.update(new_ids)
            changed = True
            _LOGGER.debug("Imported %d hourly rows into %s", len(rows), entity_id)

        if changed:
            self._store.async_delay_save(lambda: {k: sorted(v) for k, v in self._imported.items()}, 10)


def _converter(meta: dict[str, Any], native_unit: str | None, base):
    """Function converting native values into the unit of the existing statistic (or None)."""
    stat_unit = meta.get("unit_of_measurement")
    if stat_unit == native_unit:
        return lambda v: v
    for conv in _all_converters(base):
        if native_unit in conv.VALID_UNITS and stat_unit in conv.VALID_UNITS:
            return lambda v, c=conv: c.convert(v, native_unit, stat_unit)
    _LOGGER.debug("Cannot convert %s -> %s, skipping %s", native_unit, stat_unit, meta.get("statistic_id"))
    return None


def _all_converters(base) -> list:
    out, stack = [], list(base.__subclasses__())
    while stack:
        c = stack.pop()
        out.append(c)
        stack.extend(c.__subclasses__())
    return out
