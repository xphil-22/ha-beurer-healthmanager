"""History import into long-term statistics, with a real recorder."""
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from .conftest import DAY, T0

WEIGHT = "sensor.healthmanager_pro_test_weight"


def _hour(ts: int) -> datetime:
    return datetime.fromtimestamp(ts - ts % 3600, timezone.utc)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """The recorder has to be set up before hass (overrides the conftest fixture)."""
    yield


async def test_history_import(recorder_mock, hass, mock_api, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    # Nothing is imported before the recorder created the statistic of the sensor.
    stats = await hass.async_add_executor_job(
        statistics_during_period, hass, dt_util.utcnow() - timedelta(days=60), None, {WEIGHT}, "hour", None,
        {"mean"},
    )
    assert stats == {}

    # Simulate the recorder having compiled statistics for the sensor (normally ~1 h after setup).
    async_import_statistics(
        hass,
        {"source": "recorder", "statistic_id": WEIGHT, "name": None, "unit_of_measurement": "kg",
         "unit_class": "mass", "mean_type": StatisticMeanType.ARITHMETIC, "has_sum": False},
        [{"start": _hour(int(dt_util.utcnow().timestamp())) - timedelta(hours=2), "mean": 71.9, "min": 71.9,
          "max": 71.9}],
    )
    await async_wait_recording_done(hass)

    await entry.runtime_data.async_refresh()  # triggers the importer
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)

    stats = await hass.async_add_executor_job(
        statistics_during_period, hass, dt_util.utcnow() - timedelta(days=60), None, {WEIGHT}, "hour", None,
        {"mean", "min", "max"},
    )
    rows = {datetime.fromtimestamp(r["start"], timezone.utc): r for r in stats[WEIGHT]}
    # every own weighing at its real hour; the unassigned 85 kg weighing is not included
    assert rows[_hour(T0 - 40 * DAY)]["mean"] == pytest.approx(76.0)
    assert rows[_hour(T0 - 10 * DAY)]["mean"] == pytest.approx(74.0)
    # T0+100 (72.98) and T0+300 (71.9) fall into the same hour -> mean/min/max
    h = rows[_hour(T0)]
    assert h["mean"] == pytest.approx((72.979996 + 71.9) / 2)
    assert h["min"] == pytest.approx(71.9)
    assert h["max"] == pytest.approx(72.979996)
    assert all(r["max"] < 80 for r in rows.values())

    # Body fat: statistic not created yet -> no import, no error
    assert "sensor.healthmanager_pro_test_body_fat" not in await hass.async_add_executor_job(
        statistics_during_period, hass, dt_util.utcnow() - timedelta(days=60), None,
        {"sensor.healthmanager_pro_test_body_fat"}, "hour", None, {"mean"},
    )
