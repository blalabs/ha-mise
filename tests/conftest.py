"""Fixtures for the Mise integration tests."""

# Fixtures use other fixtures by name.
# pylint: disable=redefined-outer-name

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mise.const import (
    ACCOUNT_URL,
    CONF_ACCOUNT_ID,
    CONF_ENCRYPTION_KEY,
    DOMAIN,
)
from custom_components.mise.encryption import AccountKey

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

API = f"{ACCOUNT_URL}/api/v1"
TOKEN = "mise_test"
LIST_ID = "11111111-1111-4111-8111-111111111111"
SHARED_LIST_ID = "22222222-2222-4222-8222-222222222222"
ACCOUNT_ID = "1"
CODE = "000G-40R4-0M30-E209-185G-R38E-1W81-24GK"
KEY = AccountKey.from_code(ACCOUNT_ID, CODE)
SEALED_DATA = {
    CONF_ACCESS_TOKEN: TOKEN,
    CONF_ACCOUNT_ID: ACCOUNT_ID,
    CONF_ENCRYPTION_KEY: KEY.hex(),
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(  # pylint: disable=unused-argument
    enable_custom_integrations: None,
) -> None:
    """Load custom_components/mise in every test."""


def make_list(
    list_id: str, name: str, role: str = "owner", **extra: Any
) -> dict[str, Any]:
    """Return a TaskList like Mise does."""
    return {
        "id": list_id,
        "owner_id": "owner",
        "name": name,
        "icon": None,
        "color": None,
        "sort_order": 0,
        "archived": False,
        "role": role,
        "deleted_at": None,
        "rev": 1,
        **extra,
    }


def make_task(task_id: str, title: str, **extra: Any) -> dict[str, Any]:
    """Return a Task like Mise does."""
    return {
        "id": task_id,
        "list_id": None,
        "parent_id": None,
        "title": title,
        "notes": None,
        "status": "open",
        "when_date": None,
        "when_bucket": None,
        "deadline": None,
        "completed_at": None,
        "deleted_at": None,
        "rev": 1,
        **extra,
    }


def today_iso(offset_days: int = 0) -> str:
    """Today (plus an offset) in HA's time zone."""
    return (dt_util.now().date() + timedelta(days=offset_days)).isoformat()


@pytest.fixture
def api_lists() -> list[dict[str, Any]]:
    """Return the answer of GET /lists."""
    return [
        make_list(LIST_ID, "Groceries"),
        make_list(SHARED_LIST_ID, "Family", role="viewer"),
        make_list("33333333-3333-4333-8333-333333333333", "Old", archived=True),
    ]


@pytest.fixture
def api_tasks() -> list[dict[str, Any]]:
    """Tasks returned by GET /tasks."""
    return [
        make_task(
            "t-inbox", "Call Jan", when_date=today_iso(), notes="About the party"
        ),
        make_task("t-milk", "Milk", list_id=LIST_ID),
        make_task(
            "t-bread",
            "Bread",
            list_id=LIST_ID,
            status="done",
            completed_at="2026-12-13T10:00:00Z",
        ),
        make_task("t-late", "Tax return", deadline=today_iso(-2)),
        make_task("t-cancelled", "Nope", list_id=LIST_ID, status="cancelled"),
    ]


@pytest.fixture
def api_today() -> list[dict[str, Any]]:
    """Tasks returned by GET /tasks?view=today."""
    return [
        make_task("t-inbox", "Call Jan", when_date=today_iso(), notes="About the party")
    ]


def mock_api(
    aioclient_mock: AiohttpClientMocker,
    lists: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    today: list[dict[str, Any]],
) -> None:
    """Register the polling endpoints (the today view must come before plain /tasks)."""
    aioclient_mock.get(f"{API}/lists", json={"lists": lists, "rev": 1})
    aioclient_mock.get(f"{API}/tasks?view=today", json={"tasks": today, "rev": 1})
    aioclient_mock.get(f"{API}/tasks", json={"tasks": tasks, "rev": 1})


@pytest.fixture
def mock_polling(
    aioclient_mock: AiohttpClientMocker,
    api_lists: list[dict[str, Any]],
    api_tasks: list[dict[str, Any]],
    api_today: list[dict[str, Any]],
) -> AiohttpClientMocker:
    """Answer the coordinator's requests."""
    mock_api(aioclient_mock, api_lists, api_tasks, api_today)
    return aioclient_mock


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Add a Mise config entry with a token."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Mise",
        unique_id=DOMAIN,
        version=1,
        minor_version=3,
        data={CONF_ACCESS_TOKEN: TOKEN},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_polling: AiohttpClientMocker,  # noqa: ARG001  # pylint: disable=unused-argument
) -> MockConfigEntry:
    """Set up Mise with the mocked API."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
