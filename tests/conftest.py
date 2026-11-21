from __future__ import annotations

import copy
import time
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.beurer_healthmanager.api import SyncResult
from custom_components.beurer_healthmanager.const import DOMAIN

DAY = 86_400
T0 = (int(time.time()) // 3600) * 3600 - 3 * DAY  # three days ago, full hour


def weight(ts: int, **kw: Any) -> dict[str, Any]:
    rec = {
        "id": ts, "weight": 72.979996, "bmi": 22.7, "bodyFat": 14.5, "bodyWater": 58.796936,
        "musclePercentage": 43.2, "boneWeight": 3.2, "bmr": 1730.0, "amr": 2590.0, "softLeanMass": 58.7,
        "subcutaneousFat": None, "impedance": None, "slot": None, "userMode": 0, "isUserUnknown": False,
        "comment": "", "medicines": [], "syncUpdate": ts, "itemUpdate": ts,
        "device": {"name": 33, "id": "AA:BB:CC:DD:EE:FF", "sourceOS": "ANDROID", "ocrDeviceName": None},
    }
    rec.update(kw)
    return rec


RECORDS: dict[str, list[dict[str, Any]]] = {
    "weight": [
        # newest: weight only (no body analysis)
        weight(T0 + 300, weight=71.9, bmi=22.4, bodyFat=None, bodyWater=None, musclePercentage=None,
               boneWeight=None, bmr=None, amr=None, softLeanMass=None),
        weight(T0 + 200, isUserUnknown=True, weight=85.0),
        weight(T0 + 100),
        weight(T0 - 10 * DAY, weight=74.0),
        weight(T0 - 40 * DAY, weight=76.0),
    ],
    "bloodPressure": [
        {"id": T0 + 50, "systolic": 142, "diastolic": 79, "pulse": 64, "arrhythmia": False,
         "comment": "morning", "syncUpdate": T0, "itemUpdate": T0},
        {"id": T0 - DAY, "systolic": 120, "diastolic": 81, "pulse": 70},
        {"id": T0 - 20 * DAY, "systolic": 160, "diastolic": 100, "pulse": 70},
    ],
    "medicine": [{"id": "abc", "name": "Aspirin"}, {"id": "def", "name": "Vitamin D"}],
    "sleep": [],
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def records() -> dict[str, list[dict[str, Any]]]:
    return copy.deepcopy(RECORDS)


@pytest.fixture
def mock_api(records):
    calls: list[bool] = []

    async def login(self):
        self.claims = {"sub": "user-123", "firstname": "Test"}

    async def get_records(self, history: bool = False, max_pages: int = 100):
        if not self.claims:
            await login(self)
        calls.append(history)
        return SyncResult(records=copy.deepcopy(records), deleted={})

    with patch("custom_components.beurer_healthmanager.api.BeurerHealthManagerApi.login", login), patch(
        "custom_components.beurer_healthmanager.api.BeurerHealthManagerApi.get_records", get_records
    ), patch(
        "custom_components.beurer_healthmanager.api.BeurerHealthManagerApi.get_profile",
        return_value={"weightFormat": 0, "glucoseFormat": 0},
    ):
        records["_calls"] = calls  # type: ignore[assignment]
        yield records


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, unique_id="user-123", title="test@example.com",
        data={"email": "test@example.com", "password": "pw", "region": "eu"},
    )
