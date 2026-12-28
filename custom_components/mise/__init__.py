"""The Mise integration: the tasks and lists of a Mise account in Home Assistant."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import CONF_ACCESS_TOKEN, Platform
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MiseClient
from .const import CONF_ACCOUNT_ID, CONF_ENCRYPTION_KEY, DOMAIN
from .coordinator import MiseConfigEntry, MiseCoordinator
from .encryption import AccountKey
from .sealed import SealedClient
from .services import async_setup_services

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

PLATFORMS = [Platform.SENSOR, Platform.TODO]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(  # pylint: disable=invalid-name
    DOMAIN
)


async def async_setup(
    hass: HomeAssistant,
    config: ConfigType,  # noqa: ARG001  # pylint: disable=unused-argument
) -> bool:
    """Register the actions once."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MiseConfigEntry) -> bool:
    """Set up Mise from a config entry."""
    if not (token := entry.data.get(CONF_ACCESS_TOKEN)):
        # An entry from before Mise accounts: ask for a token.
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="unauthorized"
        )
    session = async_get_clientsession(hass)
    client = MiseClient(session, token)
    if key := entry.data.get(CONF_ENCRYPTION_KEY):
        client = SealedClient(
            session, token, entry.data[CONF_ACCOUNT_ID], AccountKey.from_hex(key)
        )
    coordinator = MiseCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MiseConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old entries: only the token stays."""
    if entry.version > 1:
        return False
    if entry.minor_version < 3:
        token = entry.data.get(CONF_ACCESS_TOKEN)
        hass.config_entries.async_update_entry(
            entry,
            data={CONF_ACCESS_TOKEN: token} if token else {},
            options={},
            minor_version=3,
        )
    return True
