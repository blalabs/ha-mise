"""Config flow for Mise."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import MiseAuthError, MiseClient, MiseError
from .const import (
    CONF_ACCOUNT_ID,
    CONF_ENCRYPTION_KEY,
    CONF_RECOVERY_CODE,
    DOMAIN,
)
from .encryption import AccountKey, InvalidCodeError

if TYPE_CHECKING:
    from collections.abc import Mapping

TOKEN_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_ACCESS_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")
        )
    }
)


CODE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_RECOVERY_CODE): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")
        )
    }
)


class MiseConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect Home Assistant to a Mise account."""

    VERSION = 1
    MINOR_VERSION = 3

    def __init__(self) -> None:
        """Start without an account."""
        self._token = ""
        self._account_id = ""
        # What the key of an encrypted account must match.
        self._check: str | None = None

    async def _use_token(self, token: str) -> dict[str, str]:
        """Look up the account of the token; returns the form errors."""
        client = MiseClient(async_get_clientsession(self.hass), token)
        try:
            self._account_id = (await client.get_me())["id"]
            self._check = await client.get_encryption_check()
        except MiseAuthError:
            return {"base": "invalid_auth"}
        except MiseError:
            return {"base": "cannot_connect"}
        self._token = token
        return {}

    def _entry(self) -> ConfigEntry | None:
        """Return the entry this flow changes."""
        if self.source == SOURCE_REAUTH:
            return self._get_reauth_entry()
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry()
        return None

    def _finish(self, key: AccountKey | None = None) -> ConfigFlowResult:
        data = {CONF_ACCESS_TOKEN: self._token}
        if key:
            data[CONF_ACCOUNT_ID] = self._account_id
            data[CONF_ENCRYPTION_KEY] = key.hex()
        if entry := self._entry():
            return self.async_update_reload_and_abort(entry, data=data)
        return self.async_create_entry(title="Mise", data=data)

    async def _ask_token(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Ask for a token, and after that what the account needs."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._use_token(user_input[CONF_ACCESS_TOKEN].strip())
            if not errors:
                return await self._after_token()
        return self.async_show_form(
            step_id=step_id, data_schema=TOKEN_SCHEMA, errors=errors
        )

    async def _after_token(self) -> ConfigFlowResult:
        entry = self._entry()
        stored = entry.data.get(CONF_ENCRYPTION_KEY) if entry else None
        if self._check is None:
            # Never fall back to readable data because only the server says so.
            return await self.async_step_encryption_off() if stored else self._finish()
        if stored and (key := AccountKey.from_hex(stored)).matches(self._check):
            return self._finish(key)
        return await self.async_step_recovery_code()

    async def async_step_recovery_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the recovery code of an encrypted account."""
        errors: dict[str, str] = {}
        if user_input is not None and self._check is not None:
            try:
                key = AccountKey.from_code(
                    self._account_id, user_input[CONF_RECOVERY_CODE]
                )
            except InvalidCodeError:
                errors["base"] = "invalid_code"
            else:
                if key.matches(self._check):
                    return self._finish(key)
                errors["base"] = "wrong_code"
        return self.async_show_form(
            step_id="recovery_code", data_schema=CODE_SCHEMA, errors=errors
        )

    async def async_step_encryption_off(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user confirm that they turned off encryption."""
        if user_input is not None:
            return self._finish()
        return self.async_show_form(step_id="encryption_off")

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for an API token."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return await self._ask_token("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the token; the entities stay."""
        return await self._ask_token("reconfigure", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Find out what changed: the token or the encryption."""
        token = entry_data.get(CONF_ACCESS_TOKEN)
        if token and not await self._use_token(token):
            if self._check is not None:
                return await self.async_step_recovery_code()
            if CONF_ENCRYPTION_KEY in entry_data:
                return await self.async_step_encryption_off()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token after Mise rejected the stored one."""
        return await self._ask_token("reauth_confirm", user_input)
