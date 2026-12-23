"""Action get_measurements, derived sensors, goal weight and repair issues."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.beurer_healthmanager.api import BeurerApiError, SyncResult
from custom_components.beurer_healthmanager.const import DOMAIN
from custom_components.beurer_healthmanager.sensor import bp_period, weight_trend

from .conftest import DAY, T0

P = "sensor.healthmanager_pro_test_"
GET_RECORDS = "custom_components.beurer_healthmanager.api.BeurerHealthManagerApi.get_records"


def _utc(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


async def _setup(hass, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


# ---- action -------------------------------------------------------------------------------


async def test_get_measurements(hass, mock_api, entry):
    await _setup(hass, entry)
    res = await hass.services.async_call(
        DOMAIN, "get_measurements", {"config_entry_id": entry.entry_id, "category": "weight"},
        blocking=True, return_response=True,
    )
    # unassigned weighing (85 kg) is not part of the own measurements
    assert res["count"] == 4
    first = res["measurements"][0]
    assert first["weight"] == 71.9
    assert first["measured_at"] == _utc(T0 + 300).isoformat()
    assert "device" not in first and "id" not in first

    res = await hass.services.async_call(
        DOMAIN, "get_measurements",
        {"config_entry_id": entry.entry_id, "category": "weight",
         "start": _utc(T0 - 20 * DAY).isoformat(), "end": _utc(T0 + 200).isoformat()},
        blocking=True, return_response=True,
    )
    assert [m["weight"] for m in res["measurements"]] == [72.979996, 74.0]

    res = await hass.services.async_call(
        DOMAIN, "get_measurements", {"config_entry_id": entry.entry_id, "category": "blood_pressure", "limit": 1},
        blocking=True, return_response=True,
    )
    assert res["count"] == 1 and res["measurements"][0]["systolic"] == 142


async def test_get_measurements_errors(hass, mock_api, entry):
    await _setup(hass, entry)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "get_measurements", {"config_entry_id": "nope", "category": "weight"},
            blocking=True, return_response=True,
        )
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "get_measurements", {"config_entry_id": entry.entry_id, "category": "weight"},
            blocking=True, return_response=True,
        )


# ---- derived sensors ----------------------------------------------------------------------


async def test_weight_average_trend_and_days_since(hass, mock_api, entry):
    await _setup(hass, entry)
    # 7 days before the latest weighing: 71.9 and 72.979996
    avg = hass.states.get(P + "weight_7_day_average")
    assert float(avg.state) == pytest.approx(round((71.9 + 72.979996) / 2, 2))
    assert avg.attributes["measurements"] == 2

    points = [(_utc(T0 + 300), 71.9), (_utc(T0 + 100), 72.979996), (_utc(T0 - 10 * DAY), 74.0)]
    expected, n = weight_trend(points)
    trend = hass.states.get(P + "weight_trend")
    assert float(trend.state) == pytest.approx(round(expected, 3))
    assert trend.attributes["measurements"] == n == 3
    assert expected < 0

    # T0 is three days ago (full hour), the measurements a few minutes later
    assert hass.states.get(P + "days_since_last_weighing").state in ("2", "3")
    assert hass.states.get(P + "blood_pressure_days_since_last_entry").state in ("2", "3")
    # no "days since" sensor for lists like medicines
    assert hass.states.get(P + "medicines_days_since_last_entry") is None


def test_weight_trend():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    # -0.5 kg per week, newest first
    points = [(start + timedelta(days=d), 80 - 0.5 * d / 7) for d in range(28, -1, -2)]
    slope, n = weight_trend(points)
    assert slope == pytest.approx(-0.5)
    assert n == 15
    assert weight_trend(points[:2]) is None  # too few weighings
    assert weight_trend([(start + timedelta(days=d), 80.0) for d in (3, 2, 1)]) is None  # less than a week


async def test_blood_pressure_extras(hass, mock_api, entry):
    await _setup(hass, entry)
    assert hass.states.get(P + "pulse_pressure").state == "63"
    recent = [(T0 + 50, 142, 79), (T0 - DAY, 120, 81)]  # within 7 days
    for period in ("morning", "evening"):
        vals = [s for ts, s, _ in recent if bp_period(_utc(ts)) == period]
        st = hass.states.get(P + f"systolic_7_day_average_{period}")
        assert st is not None
        if vals:
            assert float(st.state) == pytest.approx(round(sum(vals) / len(vals), 1))
        else:
            assert st.state == "unknown"
        assert st.attributes["measurements"] == len(vals)


def test_bp_period(hass):
    def local(hour: int) -> datetime:
        return dt_util.as_utc(datetime(2026, 5, 1, hour, 30, tzinfo=dt_util.get_default_time_zone()))

    assert bp_period(local(7)) == "morning"
    assert bp_period(local(4)) == "morning"
    assert bp_period(local(13)) is None
    assert bp_period(local(21)) == "evening"
    assert bp_period(local(1)) == "evening"


# ---- goal weight --------------------------------------------------------------------------


async def test_goal_weight(hass, mock_api):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="user-123", title="test@example.com",
        data={"email": "test@example.com", "password": "pw", "region": "eu"},
        options={"scan_interval": 15, "goal_weight": 70.0},
    )
    await _setup(hass, entry)
    st = hass.states.get(P + "weight_to_goal")
    assert float(st.state) == pytest.approx(1.9)
    assert st.attributes["goal_weight"] == 70.0


async def test_no_goal_sensor_without_goal(hass, mock_api, entry):
    await _setup(hass, entry)
    assert hass.states.get(P + "weight_to_goal") is None


# ---- repairs ------------------------------------------------------------------------------


async def test_repair_when_cloud_keeps_failing(hass, mock_api, entry):
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    issue_id = f"cloud_unreachable_{entry.entry_id}"
    registry = ir.async_get(hass)

    async def fail(self, history=False, max_pages=100):
        raise BeurerApiError("sync HTTP 503")

    with patch(GET_RECORDS, fail):
        await coordinator.async_refresh()
        assert registry.async_get_issue(DOMAIN, issue_id) is None  # a single failure is no issue
        coordinator._failing_since = dt_util.utcnow() - timedelta(hours=7)
        await coordinator.async_refresh()
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert "503" in issue.translation_placeholders["error"]
    assert "test@example.com" not in str(issue.translation_placeholders)

    await coordinator.async_refresh()  # works again
    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_repair_on_unknown_response(hass, mock_api, entry):
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    issue_id = f"unexpected_response_{entry.entry_id}"
    registry = ir.async_get(hass)

    async def changed(self, history=False, max_pages=100):
        return SyncResult(records={"somethingNew": []}, deleted={})

    with patch(GET_RECORDS, changed):
        await coordinator.async_refresh()
    assert registry.async_get_issue(DOMAIN, issue_id) is not None
    await coordinator.async_refresh()
    assert registry.async_get_issue(DOMAIN, issue_id) is None
