"""Tests for setting up and migrating Mise."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mise.const import DOMAIN
from custom_components.mise.diagnostics import async_get_config_entry_diagnostics

from .conftest import API, TOKEN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )


async def test_setup_and_unload(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Setup polls with the token, creates one service device and unloads."""
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert str(url).startswith(API)
    assert headers == {"Authorization": f"Bearer {TOKEN}"}

    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    assert len(devices) == 1
    assert devices[0].identifiers == {(DOMAIN, entry.entry_id)}
    assert devices[0].entry_type is dr.DeviceEntryType.SERVICE

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(
    ("status", "state", "reauth"),
    [
        (502, ConfigEntryState.SETUP_RETRY, 0),
        (401, ConfigEntryState.SETUP_ERROR, 1),
    ],
)
async def test_setup_failures(  # noqa: PLR0913, PLR0917  # pylint: disable=too-many-arguments
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    state: ConfigEntryState,
    reauth: int,
) -> None:
    """Retry when Mise is unreachable; ask for a new token when it is revoked."""
    aioclient_mock.get(f"{API}/lists", status=status)
    aioclient_mock.get(f"{API}/me", status=status)
    aioclient_mock.get(f"{API}/tasks", status=status)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is state
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH] * reauth


@pytest.mark.usefixtures("mock_polling")
@pytest.mark.parametrize(
    ("data", "migrated", "state"),
    [
        (
            {"url": "https://mise-api.blalabs.net", CONF_ACCESS_TOKEN: TOKEN},
            {CONF_ACCESS_TOKEN: TOKEN},
            ConfigEntryState.LOADED,
        ),
        (
            {"url": "http://local-mise:8000", "proxy_secret": "secret"},
            {},
            ConfigEntryState.SETUP_ERROR,
        ),
    ],
)
async def test_migrate_from_1_2(
    hass: HomeAssistant,
    data: dict[str, Any],
    migrated: dict[str, Any],
    state: ConfigEntryState,
) -> None:
    """Older entries keep their token; without one, Mise asks for it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        version=1,
        minor_version=2,
        data=data,
        options={"user_id": "someone"},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 3
    assert entry.data == migrated
    assert entry.options == {}
    assert entry.state is state


async def test_diagnostics_hold_only_counts(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No token, titles or list names."""
    diagnostics = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert diagnostics["tasks_by_status"] == {"open": 3, "done": 1, "cancelled": 1}
    for private in (TOKEN, "Call Jan", "Groceries"):
        assert private not in str(diagnostics)
