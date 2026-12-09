from datetime import datetime, timezone

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_capture_events
from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry

from custom_components.beurer_healthmanager.const import EVENT_NEW_MEASUREMENT
from custom_components.beurer_healthmanager.sensor import classify_bp

from .conftest import DAY, T0

P = "sensor.healthmanager_pro_test_"


async def _setup(hass, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_weight_sensors(hass, mock_api, entry):
    await _setup(hass, entry)
    assert mock_api["_calls"] == [True]  # first refresh loads the complete history
    assert hass.states.get(P + "weight").state == "71.9"
    # newest weighing has no body analysis -> last known value from the older one
    fat = hass.states.get(P + "body_fat")
    assert fat.state == "14.5"
    assert fat.attributes["measured_at"] == datetime.fromtimestamp(T0 + 100, timezone.utc).isoformat()
    assert hass.states.get(P + "body_water").state == "58.8"
    assert hass.states.get(P + "last_weighing").state not in ("unknown", "unavailable")
    # unassigned measurement (85 kg) is not shown as own weight but counted
    un = hass.states.get(P + "unassigned_scale_measurements")
    assert un.state == "1"
    assert un.attributes["latest_weight"] == 85.0
    # disabled by default
    assert hass.states.get(P + "soft_lean_mass") is None
    assert er.async_get(hass).async_get(P + "soft_lean_mass").disabled_by is not None


async def test_weight_change(hass, mock_api, entry):
    await _setup(hass, entry)
    latest = T0 + 300
    # 7 days: reference interpolated between T0-10d (74.0) and T0+100 (72.979996)
    target = latest - 7 * DAY
    older, newer = T0 - 10 * DAY, T0 + 100
    ref7 = 74.0 + (72.979996 - 74.0) * (target - older) / (newer - older)
    st = hass.states.get(P + "weight_change_7_days")
    assert float(st.state) == pytest.approx(round(71.9 - ref7, 2))
    assert st.attributes["reference_weight"] == pytest.approx(round(ref7, 2))
    # 30 days: between T0-40d (76.0) and T0-10d (74.0)
    target = latest - 30 * DAY
    ref30 = 76.0 + (74.0 - 76.0) * (target - (T0 - 40 * DAY)) / (30 * DAY)
    assert float(hass.states.get(P + "weight_change_30_days").state) == pytest.approx(round(71.9 - ref30, 2))


async def test_discovered_sensors(hass, mock_api, entry):
    await _setup(hass, entry)
    sys_ = hass.states.get(P + "blood_pressure_systolic")
    assert sys_.state == "142"
    assert sys_.attributes["unit_of_measurement"] == "mmHg"
    assert sys_.attributes["comment"] == "morning"
    assert hass.states.get(P + "blood_pressure_pulse").attributes["unit_of_measurement"] == "bpm"
    assert hass.states.get(P + "blood_pressure_last_entry").state not in ("unknown", "unavailable")
    # averages: only the two measurements of the last 7 days
    avg = hass.states.get(P + "systolic_7_day_average")
    assert float(avg.state) == 131.0
    assert avg.attributes["measurements"] == 2
    assert float(hass.states.get(P + "diastolic_7_day_average").state) == 80.0
    assert hass.states.get(P + "blood_pressure_category").state == "grade_1"
    med = hass.states.get(P + "medicines_count")
    assert med.state == "2"
    assert med.attributes["names"] == ["Aspirin", "Vitamin D"]
    # empty categories create nothing; booleans are not sensors
    assert hass.states.get(P + "sleep_last_entry") is None
    assert hass.states.get(P + "blood_pressure_arrhythmia") is None


@pytest.mark.parametrize(
    ("sys_", "dia", "expected"),
    [(115, 75, "optimal"), (125, 75, "normal"), (118, 86, "high_normal"), (145, 85, "grade_1"),
     (150, 105, "grade_2"), (185, 80, "grade_3"), (120, 80, "normal")],
)
def test_classify_bp(sys_, dia, expected):
    assert classify_bp(sys_, dia) == expected


async def test_new_category_event_and_button(hass, mock_api, entry):
    await _setup(hass, entry)
    events = async_capture_events(hass, EVENT_NEW_MEASUREMENT)
    mock_api["temperature"] = [{"id": T0 + 900, "temperature": 36.8}]
    mock_api["weight"].insert(0, {"id": T0 + 1000, "weight": 71.5, "bmi": 22.3, "isUserUnknown": False})
    await hass.services.async_call("button", "press", {"entity_id": "button.healthmanager_pro_test_refresh"},
                                   blocking=True)
    await hass.async_block_till_done()

    assert mock_api["_calls"] == [True, False]  # later polls only fetch the newest page
    assert hass.states.get(P + "weight").state == "71.5"
    assert hass.states.get(P + "temperature_temperature").state == "36.8"
    assert sorted(e.data["category"] for e in events) == ["temperature", "weight"]
    w = next(e for e in events if e.data["category"] == "weight")
    assert "account" not in w.data
    assert w.data["entry_id"] == entry.entry_id
    assert w.data["previous"]["weight"] == 71.9
    assert "device" not in w.data["data"]


async def test_deleted_entries(hass, mock_api, entry):
    await _setup(hass, entry)
    from custom_components.beurer_healthmanager.api import SyncResult

    async def get_records(self, history=False, max_pages=100):
        return SyncResult(records={"weight": []}, deleted={"weight": {str(T0 + 300)}})

    from unittest.mock import patch

    with patch("custom_components.beurer_healthmanager.api.BeurerHealthManagerApi.get_records", get_records):
        await entry.runtime_data.async_refresh()
    assert hass.states.get(P + "weight").state == "72.98"


async def test_unload_and_diagnostics(hass, hass_client, mock_api, entry):
    await _setup(hass, entry)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert "test@example.com" not in str(diag)
    assert "AA:BB:CC" not in str(diag)
    assert diag["categories"]["bloodPressure"]["latest"]["systolic"] == 142
    assert diag["unit_formats"] == {"weightFormat": 0, "glucoseFormat": 0}
    assert "weight.weight" in diag["statistics_sources"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_device_name_without_first_name(hass, mock_api, entry):
    """Without a first name the device gets a neutral name, never the e-mail address."""
    from unittest.mock import PropertyMock, patch

    from homeassistant.helpers import device_registry as dr

    with patch(
        "custom_components.beurer_healthmanager.api.BeurerHealthManagerApi.first_name",
        new_callable=PropertyMock, return_value=None,
    ):
        await _setup(hass, entry)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [d.name for d in devices] == ["HealthManager Pro"]
