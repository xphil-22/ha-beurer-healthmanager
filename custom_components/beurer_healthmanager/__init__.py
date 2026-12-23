"""beurer HealthManager Pro integration (unofficial)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import BeurerHealthManagerApi
from .const import CONF_REGION, DOMAIN
from .coordinator import BeurerCoordinator
from .services import async_setup_services
from .statistics import HistoryImporter

PLATFORMS = [Platform.BUTTON, Platform.SENSOR]

type BeurerConfigEntry = ConfigEntry[BeurerCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BeurerConfigEntry) -> bool:
    api = BeurerHealthManagerApi(
        async_get_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
        entry.data.get(CONF_REGION, "eu"),
    )
    coordinator = BeurerCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    importer = HistoryImporter(hass, coordinator)

    @callback
    def _import_history() -> None:
        entry.async_create_background_task(hass, importer.async_run(), f"{entry.domain} history import")

    entry.async_on_unload(coordinator.async_add_listener(_import_history))
    _import_history()
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: BeurerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BeurerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BeurerConfigEntry) -> None:
    """Forget which measurements were imported (the statistics themselves stay)."""
    from homeassistant.helpers.storage import Store

    from .statistics import STORAGE_VERSION

    for key in ("cloud_unreachable", "unexpected_response"):
        ir.async_delete_issue(hass, DOMAIN, f"{key}_{entry.entry_id}")
    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.imported").async_remove()
