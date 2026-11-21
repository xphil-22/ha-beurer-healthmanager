from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.beurer_healthmanager.api import BeurerAuthError
from custom_components.beurer_healthmanager.const import DOMAIN

USER = {"email": " test@example.com ", "password": "pw", "region": "eu"}


async def test_user_flow(hass, mock_api):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    with patch("custom_components.beurer_healthmanager.async_setup_entry", return_value=True):
        r = await hass.config_entries.flow.async_configure(r["flow_id"], USER)
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["title"] == "test@example.com"
    assert r["result"].unique_id == "user-123"


async def test_duplicate_account(hass, mock_api, entry):
    entry.add_to_hass(hass)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], USER)
    assert r["type"] is FlowResultType.ABORT
    assert r["reason"] == "already_configured"


async def test_options_flow(hass, mock_api, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"scan_interval": 5})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.update_interval.total_seconds() == 300


async def test_invalid_auth(hass):
    with patch("custom_components.beurer_healthmanager.api.BeurerHealthManagerApi.login", side_effect=BeurerAuthError):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], USER)
    assert r["type"] is FlowResultType.FORM
    assert r["errors"] == {"base": "invalid_auth"}
