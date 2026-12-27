"""Tests for the Mise config flow."""

# pylint: disable=protected-access

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from aiohttp import ClientError
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.data_entry_flow import FlowResultType

from custom_components.mise.const import DOMAIN

from .conftest import API, TOKEN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

ME = {"id": "1", "name": "user@example.com", "locale": "en"}
NEW_TOKEN = "mise_new"
FAILURES = [
    ({"status": 401}, "invalid_auth"),
    ({"status": 503}, "cannot_connect"),
    ({"exc": ClientError()}, "cannot_connect"),
    ({"exc": TimeoutError()}, "cannot_connect"),
]


@pytest.mark.parametrize(("failure", "error"), FAILURES)
async def test_user_flow_recovers_and_creates_the_entry(
    hass: HomeAssistant,
    mock_polling: AiohttpClientMocker,
    failure: dict[str, Any],
    error: str,
) -> None:
    """A refused token shows an error; a good one, with stray spaces, works."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    mock_polling.get(f"{API}/me", **failure)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: "wrong"}
    )
    assert result["errors"] == {"base": error}

    # The mocker answers with the first match, so register everything again.
    responses = [m for m in mock_polling._mocks if not str(m._url).endswith("/me")]
    mock_polling._mocks[:] = responses
    mock_polling.get(f"{API}/me", json=ME)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: f" {TOKEN}\n"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ACCESS_TOKEN: TOKEN}
    assert result["result"].state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("config_entry")
async def test_only_one_entry(hass: HomeAssistant) -> None:
    """A second account is refused."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT


@pytest.mark.parametrize("source", ["reconfigure", "reauth"])
async def test_replacing_the_token_keeps_the_entities(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    source: str,
) -> None:
    """Both flows store the new token, reload and use it."""
    entry = setup_integration
    entities = set(hass.states.async_entity_ids())
    aioclient_mock.get(f"{API}/me", json=ME)

    if source == "reauth":
        result = await entry.start_reauth_flow(hass)
    else:
        result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    aioclient_mock.mock_calls.clear()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: NEW_TOKEN}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == f"{source}_successful"
    assert entry.data == {CONF_ACCESS_TOKEN: NEW_TOKEN}
    assert entry.state is ConfigEntryState.LOADED
    assert set(hass.states.async_entity_ids()) == entities
    for *_, headers in aioclient_mock.mock_calls:
        assert headers == {"Authorization": f"Bearer {NEW_TOKEN}"}


async def test_a_refused_token_changes_nothing(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The stored token stays when the new one does not work."""
    aioclient_mock.get(f"{API}/me", status=401)
    result = await setup_integration.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    assert setup_integration.data == {CONF_ACCESS_TOKEN: TOKEN}
