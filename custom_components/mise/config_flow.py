"""Config flow for Mise."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import MiseAuthError, MiseClient, MiseError
from .const import DOMAIN

if TYPE_CHECKING:
    from collections.abc import Mapping

TOKEN_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_ACCESS_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")
        )
    }
)


class MiseConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect Home Assistant to a Mise account."""

    VERSION = 1
    MINOR_VERSION = 3

    async def _check(
        self, user_input: dict[str, Any] | None
    ) -> tuple[dict[str, str] | None, dict[str, str]]:
        """Return the entry data when Mise accepts the token, or the form errors."""
        if user_input is None:
            return None, {}
        token = user_input[CONF_ACCESS_TOKEN].strip()
        try:
            await MiseClient(async_get_clientsession(self.hass), token).get_me()
        except MiseAuthError:
            return None, {"base": "invalid_auth"}
        except MiseError:
            return None, {"base": "cannot_connect"}
        return {CONF_ACCESS_TOKEN: token}, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for an API token."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        data, errors = await self._check(user_input)
        if data:
            return self.async_create_entry(title="Mise", data=data)
        return self.async_show_form(
            step_id="user", data_schema=TOKEN_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the token; the entities stay."""
        data, errors = await self._check(user_input)
        if data:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data=data
            )
        return self.async_show_form(
            step_id="reconfigure", data_schema=TOKEN_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002  # pylint: disable=unused-argument
    ) -> ConfigFlowResult:
        """Ask for a new token after Mise rejected the stored one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Store the new token."""
        data, errors = await self._check(user_input)
        if data:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data=data
            )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=TOKEN_SCHEMA, errors=errors
        )
