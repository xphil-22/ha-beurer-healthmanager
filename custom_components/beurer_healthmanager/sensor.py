from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from aiobeurer import record_time
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    UnitOfLength,
    UnitOfMass,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CATEGORIES, CONF_GOAL_WEIGHT, META_FIELDS, NON_MEASUREMENT
from .coordinator import BeurerCoordinator, BeurerData, StatSource
from .entity import BeurerEntity

_M = SensorStateClass.MEASUREMENT
BPM = "bpm"
MMHG = UnitOfPressure.MMHG
KCAL = "kcal"

# --------------------------------------------------------------------------------------------
# Scale: field names verified against real data.
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class WeightSensorDescription(SensorEntityDescription):
    field: str


def _w(key: str, field: str, unit: str | None, precision: int, enabled: bool = True, **kw: Any):
    return WeightSensorDescription(
        key=key, field=field, translation_key=key, native_unit_of_measurement=unit,
        suggested_display_precision=precision, entity_registry_enabled_default=enabled,
        state_class=kw.pop("state_class", _M), **kw,
    )


_KG = {"device_class": SensorDeviceClass.WEIGHT}
WEIGHT_SENSORS: tuple[WeightSensorDescription, ...] = (
    _w("weight", "weight", UnitOfMass.KILOGRAMS, 2, **_KG),
    _w("bmi", "bmi", None, 1),
    _w("body_fat", "bodyFat", PERCENTAGE, 1),
    _w("body_water", "bodyWater", PERCENTAGE, 1),
    _w("muscle", "musclePercentage", PERCENTAGE, 1),
    _w("bone_mass", "boneWeight", UnitOfMass.KILOGRAMS, 1, **_KG),
    _w("bmr", "bmr", KCAL, 0),
    _w("amr", "amr", KCAL, 0),
    _w("soft_lean_mass", "softLeanMass", UnitOfMass.KILOGRAMS, 1, False, **_KG),
    _w("lean_body_mass", "leanBodyMass", UnitOfMass.KILOGRAMS, 1, False, **_KG),
    _w("protein_mass", "proteinMass", UnitOfMass.KILOGRAMS, 1, False, **_KG),
    _w("subcutaneous_fat", "subcutaneousFat", PERCENTAGE, 1, False),
    _w("ideal_weight", "idealWeight", UnitOfMass.KILOGRAMS, 1, False, state_class=None, **_KG),
)
# Weight fields handled above or not useful as sensors. Other numeric fields (e.g. segment values of
# 8-electrode scales) are picked up by the generic discovery below.
_WEIGHT_HANDLED = {d.field for d in WEIGHT_SENSORS} | {"impedance", "upperImpedance", "height"}

# --------------------------------------------------------------------------------------------
# Other categories: sensors are created for every numeric field the cloud delivers.
# Field metadata below is a best guess for common names; unknown fields still appear without unit.
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldMeta:
    unit: str | None = None
    device_class: SensorDeviceClass | None = None
    precision: int | None = None
    state_class: SensorStateClass | None = _M


FIELD_META: dict[str, FieldMeta] = {
    "systolic": FieldMeta(MMHG, SensorDeviceClass.PRESSURE, 0),
    "diastolic": FieldMeta(MMHG, SensorDeviceClass.PRESSURE, 0),
    "sys": FieldMeta(MMHG, SensorDeviceClass.PRESSURE, 0),
    "dia": FieldMeta(MMHG, SensorDeviceClass.PRESSURE, 0),
    "pulse": FieldMeta(BPM, None, 0),
    "heartRate": FieldMeta(BPM, None, 0),
    "spo2": FieldMeta(PERCENTAGE, None, 0),
    "spO2": FieldMeta(PERCENTAGE, None, 0),
    "saturation": FieldMeta(PERCENTAGE, None, 0),
    "oxygenSaturation": FieldMeta(PERCENTAGE, None, 0),
    "perfusionIndex": FieldMeta(PERCENTAGE, None, 1),
    "temperature": FieldMeta(UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, 1),
    "steps": FieldMeta("steps", None, 0, SensorStateClass.TOTAL),
    "calories": FieldMeta(KCAL, None, 0, SensorStateClass.TOTAL),
    "distance": FieldMeta(UnitOfLength.METERS, SensorDeviceClass.DISTANCE, 0, SensorStateClass.TOTAL),
    "duration": FieldMeta(UnitOfTime.MINUTES, SensorDeviceClass.DURATION, 0),
    "amount": FieldMeta(UnitOfVolume.MILLILITERS, SensorDeviceClass.VOLUME, 0),
}

CATEGORY_NAMES: dict[str, str] = {
    "weight": "Scale",
    "bloodPressure": "Blood pressure",
    "bloodGlucose": "Blood glucose",
    "pulseOximetry": "Pulse oximeter",
    "temperature": "Temperature",
    "ecg": "ECG",
    "activity": "Activity",
    "activityPulse": "Activity pulse",
    "sleep": "Sleep",
    "water": "Water intake",
    "medication": "Medication",
    "medicine": "Medicines",
    "comment": "Diary",
}
_NON_MEASUREMENT = NON_MEASUREMENT

# Blood pressure classification of the European Society of Hypertension (ESH 2023), office values.
BP_CLASSES = ["optimal", "normal", "high_normal", "grade_1", "grade_2", "grade_3"]
_SYS_LIMITS = (120, 130, 140, 160, 180)
_DIA_LIMITS = (80, 85, 90, 100, 110)


def classify_bp(systolic: float, diastolic: float) -> str:
    def idx(v: float, limits: tuple[int, ...]) -> int:
        return next((i for i, lim in enumerate(limits) if v < lim), len(limits))

    return BP_CLASSES[max(idx(systolic, _SYS_LIMITS), idx(diastolic, _DIA_LIMITS))]


def _humanize(field: str) -> str:
    return " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", field).split()).lower()


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _numeric_fields(records: list[dict[str, Any]]) -> set[str]:
    return {k for r in records for k, v in r.items() if k not in META_FIELDS and _is_number(v)}


def _weight_points(data: BeurerData | None) -> list[tuple[datetime, float]]:
    """(time, kg) of all own weighings, newest first."""
    if not data:
        return []
    return [
        (ts, float(r["weight"]))
        for r in data.records.get("weight", ())
        if _is_number(r.get("weight")) and r["weight"] > 0 and (ts := record_time(r))
    ]


def weight_trend(points: list[tuple[datetime, float]], days: int = 30) -> tuple[float, int] | None:
    """Least-squares slope in kg per week over the `days` before the latest weighing.

    Needs at least three weighings spanning a week, otherwise single outliers dominate.
    Returns (kg/week, number of weighings).
    """
    if not points:
        return None
    since = points[0][0] - timedelta(days=days)
    pts = [(ts.timestamp() / 86_400, w) for ts, w in points if ts >= since]
    if len(pts) < 3 or pts[0][0] - pts[-1][0] < 7:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    var = sum((x - mx) ** 2 for x, _ in pts)
    slope = sum((x - mx) * (y - my) for x, y in pts) / var
    return slope * 7, len(pts)


def bp_period(ts: datetime) -> str | None:
    """Home measurement slot (ESH): morning 04:00–11:59, evening 17:00–03:59 local time."""
    hour = dt_util.as_local(ts).hour
    if 4 <= hour < 12:
        return "morning"
    if hour >= 17 or hour < 4:
        return "evening"
    return None


def _attrs(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if not record:
        return None
    ts = record_time(record)
    attrs: dict[str, Any] = {"measured_at": ts.isoformat() if ts else None}
    if record.get("comment"):
        attrs["comment"] = record["comment"]
    return attrs


# --------------------------------------------------------------------------------------------


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: BeurerCoordinator = entry.runtime_data
    known: set[str] = set()

    entities: list[SensorEntity] = [WeightSensor(coordinator, d) for d in WEIGHT_SENSORS]
    entities += [
        LastEntrySensor(coordinator, "weight"),
        WeightChangeSensor(coordinator, 7),
        WeightChangeSensor(coordinator, 30),
        UnassignedSensor(coordinator),
        WeightAverageSensor(coordinator),
        WeightTrendSensor(coordinator),
        DaysSinceSensor(coordinator, "weight"),
    ]
    goal = entry.options.get(CONF_GOAL_WEIGHT) or 0
    if goal > 0:
        entities.append(GoalSensor(coordinator, float(goal)))
    known.update(e.unique_id for e in entities)  # type: ignore[misc]

    @callback
    def discover() -> None:
        data: BeurerData | None = coordinator.data
        if data is None:
            return
        new: list[SensorEntity] = []
        for category in CATEGORIES:
            recs = data.records.get(category) or []
            if not recs:
                continue
            candidates: list[SensorEntity] = []
            if category != "weight":
                candidates.append(LastEntrySensor(coordinator, category))
                if category not in _NON_MEASUREMENT:
                    candidates.append(DaysSinceSensor(coordinator, category))
            if category == "medicine":
                candidates.append(CountSensor(coordinator, category))
            # Medication, medicines and diary entries are not measurements: last entry/count only.
            fields = set() if category in _NON_MEASUREMENT else _numeric_fields(recs)
            for fld in sorted(fields):
                if category == "weight" and fld in _WEIGHT_HANDLED:
                    continue
                candidates.append(FieldSensor(coordinator, category, fld))
            if category == "bloodPressure" and {"systolic", "diastolic"} <= fields:
                candidates += [
                    BloodPressureAverageSensor(coordinator, fld, period)
                    for period in (None, "morning", "evening")
                    for fld in ("systolic", "diastolic")
                ]
                candidates += [BloodPressureClassSensor(coordinator), PulsePressureSensor(coordinator)]
            for ent in candidates:
                if ent.unique_id not in known:
                    known.add(ent.unique_id)  # type: ignore[arg-type]
                    new.append(ent)
        if new:
            async_add_entities(new)

    async_add_entities(entities)
    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


class BeurerSensor(BeurerEntity, SensorEntity):
    pass


class WeightSensor(BeurerSensor):
    entity_description: WeightSensorDescription

    def __init__(self, coordinator: BeurerCoordinator, description: WeightSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._src = StatSource("weight", description.field, True, description.native_unit_of_measurement)
        if description.state_class == _M:
            coordinator.stat_sources[self._attr_unique_id] = self._src

    def _record(self) -> dict[str, Any] | None:
        return self.data.latest_with("weight", self._src.field, positive=True) if self.data else None

    @property
    def native_value(self) -> float | None:
        rec = self._record()
        return round(float(rec[self._src.field]), 2) if rec else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return _attrs(self._record())


class FieldSensor(BeurerSensor):
    """Numeric field of any category, discovered from the data."""

    def __init__(self, coordinator: BeurerCoordinator, category: str, field: str) -> None:
        super().__init__(coordinator, f"{category}_{field}")
        meta = FIELD_META.get(field, FieldMeta())
        self._src = StatSource(category, field, False, meta.unit)
        self._attr_name = f"{CATEGORY_NAMES.get(category, _humanize(category))} {_humanize(field)}"
        self._attr_native_unit_of_measurement = meta.unit
        self._attr_device_class = meta.device_class
        self._attr_state_class = meta.state_class
        self._attr_suggested_display_precision = meta.precision
        if meta.state_class == _M:
            coordinator.stat_sources[self._attr_unique_id] = self._src

    def _record(self) -> dict[str, Any] | None:
        return self.data.latest_with(self._src.category, self._src.field) if self.data else None

    @property
    def native_value(self) -> float | None:
        rec = self._record()
        if not rec:
            return None
        v = rec[self._src.field]
        return v if isinstance(v, int) else round(float(v), 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return _attrs(self._record())


class LastEntrySensor(BeurerSensor):
    """Time of the newest entry of a category; its fields are exposed as attributes."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: BeurerCoordinator, category: str) -> None:
        super().__init__(coordinator, "measured_at" if category == "weight" else f"{category}_last")
        self._category = category
        if category == "weight":
            self._attr_translation_key = "measured_at"
        else:
            self._attr_name = f"{CATEGORY_NAMES.get(category, _humanize(category))} last entry"

    @property
    def native_value(self) -> datetime | None:
        rec = self.data.latest(self._category) if self.data else None
        return record_time(rec) if rec else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        rec = self.data.latest(self._category) if self.data else None
        if not rec:
            return None
        if self._category == "weight":
            device = rec.get("device") or {}
            return {"scale_type_id": device.get("name"), "user_slot": rec.get("slot")}
        return {k: v for k, v in rec.items() if k not in ("device", "syncUpdate", "itemUpdate", "id")}


class CountSensor(BeurerSensor):
    """Number of entries in a list-like category (e.g. configured medicines)."""

    _attr_state_class = _M

    def __init__(self, coordinator: BeurerCoordinator, category: str) -> None:
        super().__init__(coordinator, f"{category}_count")
        self._category = category
        self._attr_name = f"{CATEGORY_NAMES.get(category, _humanize(category))} count"

    @property
    def native_value(self) -> int | None:
        return len(self.data.records.get(self._category) or []) if self.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        recs = self.data.records.get(self._category) if self.data else None
        if not recs:
            return None
        names = [r.get("name") for r in recs if isinstance(r.get("name"), str)]
        return {"names": names} if names else None


class UnassignedSensor(BeurerSensor):
    """Scale measurements that could not be assigned to a user (multi-user scales)."""

    _attr_translation_key = "unassigned"
    _attr_state_class = _M

    def __init__(self, coordinator: BeurerCoordinator) -> None:
        super().__init__(coordinator, "unassigned")

    @property
    def native_value(self) -> int | None:
        return len(self.data.unassigned) if self.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not self.data or not self.data.unassigned:
            return None
        rec = self.data.unassigned[0]
        ts = record_time(rec)
        return {"latest_measured_at": ts.isoformat() if ts else None, "latest_weight": rec.get("weight")}


class WeightChangeSensor(BeurerSensor):
    """Weight change over the N days before the latest weighing.

    The reference weight N days earlier is interpolated linearly between the surrounding
    weighings, so the value is meaningful even if you do not weigh yourself every day.
    """

    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.KILOGRAMS
    _attr_state_class = _M
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: BeurerCoordinator, days: int) -> None:
        super().__init__(coordinator, f"weight_change_{days}d")
        self._attr_translation_key = f"weight_change_{days}d"
        self._days = days

    def _calc(self) -> tuple[float, float, datetime] | None:
        points = _weight_points(self.data)
        if len(points) < 2:
            return None
        latest_ts, latest_w = points[0]
        target = latest_ts - timedelta(days=self._days)
        newer = points[0]
        for ts, w in points[1:]:
            if ts <= target:
                span = (newer[0] - ts).total_seconds()
                ref = w if span <= 0 else w + (newer[1] - w) * (target - ts).total_seconds() / span
                return latest_w - ref, ref, target
            newer = (ts, w)
        return None  # no weighing older than the period

    @property
    def native_value(self) -> float | None:
        res = self._calc()
        return round(res[0], 2) if res else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        res = self._calc()
        if not res:
            return None
        return {"reference_weight": round(res[1], 2), "reference_date": res[2].isoformat()}


class BloodPressureAverageSensor(BeurerSensor):
    """Average of the blood pressure measurements of the last 7 days.

    With `period` only morning or evening measurements count, as recommended by the ESH for
    home blood pressure monitoring.
    """

    _attr_device_class = SensorDeviceClass.PRESSURE
    _attr_native_unit_of_measurement = MMHG
    _attr_state_class = _M
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: BeurerCoordinator, field: str, period: str | None = None) -> None:
        suffix = f"_{period}" if period else ""
        super().__init__(coordinator, f"bloodPressure_{field}_avg_7d{suffix}")
        self._attr_translation_key = f"bp_{field}_avg_7d{suffix}"
        self._field = field
        self._period = period

    def _values(self) -> list[float]:
        if not self.data:
            return []
        since = dt_util.utcnow() - timedelta(days=7)
        return [
            float(r[self._field])
            for r in self.data.records.get("bloodPressure", ())
            if _is_number(r.get(self._field)) and (ts := record_time(r)) and ts >= since
            and (self._period is None or bp_period(ts) == self._period)
        ]

    @property
    def native_value(self) -> float | None:
        vals = self._values()
        return round(sum(vals) / len(vals), 1) if vals else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"measurements": len(self._values())}


class BloodPressureClassSensor(BeurerSensor):
    """ESH category of the latest blood pressure measurement. Not a diagnosis."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = BP_CLASSES
    _attr_translation_key = "bp_classification"

    def __init__(self, coordinator: BeurerCoordinator) -> None:
        super().__init__(coordinator, "bloodPressure_classification")

    def _record(self) -> dict[str, Any] | None:
        if not self.data:
            return None
        return next(
            (r for r in self.data.records.get("bloodPressure", ())
             if _is_number(r.get("systolic")) and _is_number(r.get("diastolic"))),
            None,
        )

    @property
    def native_value(self) -> str | None:
        rec = self._record()
        return classify_bp(rec["systolic"], rec["diastolic"]) if rec else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        rec = self._record()
        if not rec:
            return None
        return {**(_attrs(rec) or {}), "systolic": rec["systolic"], "diastolic": rec["diastolic"],
                "scale": "ESH 2023 (office blood pressure)"}


class PulsePressureSensor(BeurerSensor):
    """Systolic minus diastolic of the latest blood pressure measurement."""

    _attr_translation_key = "bp_pulse_pressure"
    _attr_device_class = SensorDeviceClass.PRESSURE
    _attr_native_unit_of_measurement = MMHG
    _attr_state_class = _M
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: BeurerCoordinator) -> None:
        super().__init__(coordinator, "bloodPressure_pulse_pressure")

    def _record(self) -> dict[str, Any] | None:
        if not self.data:
            return None
        return next(
            (r for r in self.data.records.get("bloodPressure", ())
             if _is_number(r.get("systolic")) and _is_number(r.get("diastolic"))),
            None,
        )

    @property
    def native_value(self) -> float | None:
        rec = self._record()
        return rec["systolic"] - rec["diastolic"] if rec else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return _attrs(self._record())


class WeightAverageSensor(BeurerSensor):
    """Mean of all weighings in the 7 days up to the latest one (smooths out water fluctuations)."""

    _attr_translation_key = "weight_avg_7d"
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.KILOGRAMS
    _attr_state_class = _M
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: BeurerCoordinator) -> None:
        super().__init__(coordinator, "weight_avg_7d")

    def _values(self) -> list[float]:
        points = _weight_points(self.data)
        if not points:
            return []
        since = points[0][0] - timedelta(days=7)
        return [w for ts, w in points if ts >= since]

    @property
    def native_value(self) -> float | None:
        vals = self._values()
        return round(sum(vals) / len(vals), 2) if vals else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"measurements": len(self._values())}


class WeightTrendSensor(BeurerSensor):
    """Weight trend in kg per week (linear regression over the last 30 days of weighings)."""

    _attr_translation_key = "weight_trend"
    _attr_native_unit_of_measurement = "kg/wk"
    _attr_state_class = _M
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: BeurerCoordinator) -> None:
        super().__init__(coordinator, "weight_trend")

    @property
    def native_value(self) -> float | None:
        res = weight_trend(_weight_points(self.data))
        return round(res[0], 3) if res else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        res = weight_trend(_weight_points(self.data))
        return {"measurements": res[1], "period_days": 30} if res else None


class GoalSensor(BeurerSensor):
    """Latest weight minus the goal weight from the options (positive = still to lose)."""

    _attr_translation_key = "weight_to_goal"
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.KILOGRAMS
    _attr_state_class = _M
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: BeurerCoordinator, goal: float) -> None:
        super().__init__(coordinator, "weight_to_goal")
        self._goal = goal

    @property
    def native_value(self) -> float | None:
        points = _weight_points(self.data)
        return round(points[0][1] - self._goal, 2) if points else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"goal_weight": self._goal}


class DaysSinceSensor(BeurerSensor):
    """Whole days since the newest entry of a category, e.g. for reminders."""

    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = _M
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: BeurerCoordinator, category: str) -> None:
        super().__init__(coordinator, f"{category}_days_since")
        self._category = category
        if category == "weight":
            self._attr_translation_key = "days_since_weighing"
        else:
            self._attr_name = f"{CATEGORY_NAMES.get(category, _humanize(category))} days since last entry"

    @property
    def native_value(self) -> int | None:
        rec = self.data.latest(self._category) if self.data else None
        ts = record_time(rec) if rec else None
        return max(0, (dt_util.utcnow() - ts).days) if ts else None
