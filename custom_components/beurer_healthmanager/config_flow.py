from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, CONF_SCAN_INTERVAL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import BeurerApiError, BeurerAuthError, BeurerHealthManagerApi
from .const import (
    CONF_GOAL_WEIGHT,
    CONF_REGION,
    DEFAULT_SCAN_MINUTES,
    DOMAIN,
    MAX_SCAN_MINUTES,
    MIN_SCAN_MINUTES,
)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL)),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
        vol.Required(CONF_REGION, default="eu"): vol.In({"eu": "Europe / World", "us": "USA"}),
    }
)


class BeurerOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        current = options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_MINUTES)
        schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL, default=current): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_SCAN_MINUTES, max=MAX_SCAN_MINUTES)
                ),
                # 0 = no goal
                vol.Required(CONF_GOAL_WEIGHT, default=options.get(CONF_GOAL_WEIGHT, 0)): NumberSelector(
                    NumberSelectorConfig(min=0, max=300, step=0.1, unit_of_measurement="kg",
                                         mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


class BeurerConfigFlow(ConfigFlow, domain=DOMAIN):
    """One config entry per HealthManager Pro account (= one person on a multi-user scale)."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> BeurerOptionsFlow:
        return BeurerOptionsFlow()

    async def _validate(self, data: Mapping[str, Any]) -> tuple[str | None, BeurerHealthManagerApi]:
        api = BeurerHealthManagerApi(
            async_get_clientsession(self.hass), data[CONF_EMAIL].strip(), data[CONF_PASSWORD],
            data.get(CONF_REGION, "eu"),
        )
        try:
            await api.login()
            await api.get_records()
        except BeurerAuthError:
            return "invalid_auth", api
        except BeurerApiError:
            return "cannot_connect", api
        return None, api

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            err, api = await self._validate(user_input)
            if err is None:
                await self.async_set_unique_id(api.account_id or user_input[CONF_EMAIL].strip().lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=user_input[CONF_EMAIL].strip(), data=user_input)
            errors["base"] = err
        return self.async_show_form(
            step_id="user", data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input), errors=errors
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            err, _ = await self._validate(data)
            if err is None:
                return self.async_update_reload_and_abort(entry, data=data)
            errors["base"] = err
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )
