from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BeurerCoordinator, BeurerData


class BeurerEntity(CoordinatorEntity[BeurerCoordinator]):
    """One device per HealthManager Pro account (= per person)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: BeurerCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.entry
        account = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{account}_{key}"
        first_name = coordinator.api.first_name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, account)},
            name=f"HealthManager Pro {first_name}" if first_name else "HealthManager Pro",
            manufacturer="beurer",
            model="HealthManager Pro (cloud)",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def data(self) -> BeurerData | None:
        return self.coordinator.data
