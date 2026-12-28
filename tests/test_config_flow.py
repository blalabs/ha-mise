"""Tests for the Mise config flow."""

# pylint: disable=protected-access

from __future__ import annotations

from base64 import b64encode
from typing import TYPE_CHECKING, Any

import pytest
from aiohttp import ClientError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.data_entry_flow import FlowResultType

from custom_components.mise.const import CONF_RECOVERY_CODE, DOMAIN

from .conftest import ACCOUNT_ID, API, CODE, KEY, SEALED_DATA, TOKEN, mock_api

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

    from custom_components.mise.encryption import AccountKey

ME = {"id": ACCOUNT_ID, "name": "user@example.com", "locale": "en"}
NEW_TOKEN = "mise_new"
FAILURES = [
    ({"status": 401}, "invalid_auth"),
    ({"status": 503}, "cannot_connect"),
    ({"exc": ClientError()}, "cannot_connect"),
    ({"exc": TimeoutError()}, "cannot_connect"),
]


def mock_account(mock: AiohttpClientMocker, check: str | None = None) -> None:
    """Answer the questions about the account; with a check it is encrypted."""
    mock.get(f"{API}/me", json=ME)
    mock.get(
        f"{API}/me/encryption", json={"enabled": check is not None, "check": check}
    )
    if check:
        mock.get(f"{API}/sealed_records", json={"records": [], "rev": 1})


def make_check(key: AccountKey = KEY) -> str:
    """Seal the text `mise` like the apps do."""
    nonce = bytes(12)
    sealed = AESGCM(bytes.fromhex(key.hex())).encrypt(nonce, b"mise", b"check")
    return "v1." + b64encode(nonce + sealed).decode()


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
    mock_account(mock_polling)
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
async def test_replacing_the_token_keeps_the_entities(  # noqa: PLR0913, PLR0917  # pylint: disable=too-many-arguments
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    api_lists: list[dict[str, Any]],
    api_tasks: list[dict[str, Any]],
    api_today: list[dict[str, Any]],
    source: str,
) -> None:
    """Both flows store the new token, reload and use it."""
    entry = setup_integration
    entities = set(hass.states.async_entity_ids())
    mock_account(aioclient_mock)

    if source == "reauth":
        # Only a refused token leads to the form that asks for a new one.
        aioclient_mock.clear_requests()
        aioclient_mock.get(f"{API}/me", status=401)
    if source == "reauth":
        result = await entry.start_reauth_flow(hass)
    else:
        result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    aioclient_mock.clear_requests()
    mock_account(aioclient_mock)
    mock_api(aioclient_mock, api_lists, api_tasks, api_today)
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


async def test_an_encrypted_account_asks_for_the_code(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Only the key is stored, and only when it is the right one."""
    mock_account(aioclient_mock, make_check())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: TOKEN}
    )
    assert result["step_id"] == "recovery_code"
    for code, error in (
        ("abc", "invalid_code"),
        (CODE.replace("K", "M"), "wrong_code"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_RECOVERY_CODE: code}
        )
        assert result["errors"] == {"base": error}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_RECOVERY_CODE: CODE.lower()}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == SEALED_DATA
    assert result["result"].state is ConfigEntryState.LOADED
    assert CODE not in str(aioclient_mock.mock_calls)


async def test_turning_encryption_on_and_off(  # noqa: PLR0913, PLR0917  # pylint: disable=too-many-arguments
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    api_lists: list[dict[str, Any]],
    api_tasks: list[dict[str, Any]],
    api_today: list[dict[str, Any]],
) -> None:
    """The token stays; Home Assistant asks for the code, or to confirm it is off."""
    entry = setup_integration
    aioclient_mock.clear_requests()
    mock_account(aioclient_mock, make_check())
    aioclient_mock.get(f"{API}/lists", status=409, json={"error": "account_encrypted"})
    aioclient_mock.get(f"{API}/tasks", status=409, json={"error": "account_encrypted"})
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "recovery_code"
    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_RECOVERY_CODE: CODE}
    )
    await hass.async_block_till_done()
    assert entry.data == SEALED_DATA
    assert entry.state is ConfigEntryState.LOADED

    aioclient_mock.clear_requests()
    mock_account(aioclient_mock)
    aioclient_mock.get(
        f"{API}/sealed_records", status=409, json={"error": "account_not_encrypted"}
    )
    mock_api(aioclient_mock, api_lists, api_tasks, api_today)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "encryption_off"
    assert entry.data == SEALED_DATA
    await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    await hass.async_block_till_done()
    assert entry.data == {CONF_ACCESS_TOKEN: TOKEN}
    assert entry.state is ConfigEntryState.LOADED


async def test_a_new_token_keeps_the_key(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The code is only asked for again when it changed."""
    entry = setup_integration
    hass.config_entries.async_update_entry(entry, data=SEALED_DATA)
    mock_account(aioclient_mock, make_check())
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: NEW_TOKEN}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert entry.data == {**SEALED_DATA, CONF_ACCESS_TOKEN: NEW_TOKEN}
