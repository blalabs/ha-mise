"""Tests for the Mise to-do entities."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest
from homeassistant.components.todo import DOMAIN as TODO_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.mise.const import EVENT_TASK_COMPLETED

from .conftest import API, LIST_ID, make_list, make_task, mock_api, today_iso

if TYPE_CHECKING:
    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant, State
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

INBOX = "todo.mise_inbox"
TODAY = "todo.mise_today"
GROCERIES = "todo.mise_groceries"
FAMILY = "todo.mise_family"


def _state(hass: HomeAssistant, entity_id: str) -> State:
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict[str, Any]]:
    result = await hass.services.async_call(
        TODO_DOMAIN,
        "get_items",
        {ATTR_ENTITY_ID: entity_id},
        blocking=True,
        return_response=True,
    )
    items: list[dict[str, Any]] = cast("Any", result)[entity_id]["items"]
    return items


def _calls(aioclient_mock: AiohttpClientMocker, method: str) -> list[tuple[str, Any]]:
    return [
        (str(url), data)
        for call_method, url, data, _ in aioclient_mock.mock_calls
        if call_method.upper() == method
    ]


@pytest.mark.usefixtures("setup_integration")
async def test_entities_and_items(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Inbox, Today and one entity per visible list, with mapped items."""
    for entity_id in (INBOX, TODAY, GROCERIES, FAMILY):
        assert hass.states.get(entity_id) is not None, entity_id
    assert hass.states.get("todo.mise_old") is None

    assert _state(hass, INBOX).state == "2"
    assert _state(hass, GROCERIES).state == "1"
    assert _state(hass, TODAY).state == "1"
    entry = entity_registry.async_get(GROCERIES)
    assert entry is not None
    assert entry.unique_id.endswith(f"_list_{LIST_ID}")

    inbox = await _items(hass, INBOX)
    assert inbox[0] == {
        "uid": "t-inbox",
        "summary": "Call Jan",
        "status": "needs_action",
        "due": today_iso(),
        "description": "About the party",
    }
    groceries = await _items(hass, GROCERIES)
    assert {item["summary"]: item["status"] for item in groceries} == {
        "Milk": "needs_action",
        "Bread": "completed",
    }


@pytest.mark.usefixtures("setup_integration")
async def test_create_item(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Adding an item posts title, list, notes and when_date."""
    aioclient_mock.post(f"{API}/tasks", status=201, json=make_task("t-new", "Eggs"))
    await hass.services.async_call(
        TODO_DOMAIN,
        "add_item",
        {"item": "Eggs", "due_date": "2026-12-20", "description": "Free range"},
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    assert _calls(aioclient_mock, "POST") == [
        (
            f"{API}/tasks",
            {
                "title": "Eggs",
                "list_id": LIST_ID,
                "notes": "Free range",
                "when_date": "2026-12-20",
            },
        )
    ]


@pytest.mark.usefixtures("setup_integration")
async def test_create_item_in_inbox(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Inbox items are created without a list."""
    aioclient_mock.post(f"{API}/tasks", status=201, json=make_task("t-new", "Think"))
    await hass.services.async_call(
        TODO_DOMAIN,
        "add_item",
        {"item": "Think"},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    assert _calls(aioclient_mock, "POST") == [(f"{API}/tasks", {"title": "Think"})]


@pytest.mark.usefixtures("setup_integration")
async def test_complete_and_reopen(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Status changes use the completion endpoints; the event fires once."""
    events = async_capture_events(hass, EVENT_TASK_COMPLETED)
    done = make_task("t-milk", "Milk", list_id=LIST_ID, status="done")
    aioclient_mock.post(
        f"{API}/tasks/t-milk/completion", json={"task": done, "next_task": None}
    )
    aioclient_mock.delete(
        f"{API}/tasks/t-bread/completion",
        json=make_task("t-bread", "Bread", list_id=LIST_ID),
    )

    await hass.services.async_call(
        TODO_DOMAIN,
        "update_item",
        {"item": "t-milk", "status": "completed"},
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    await hass.services.async_call(
        TODO_DOMAIN,
        "update_item",
        {"item": "Bread", "status": "needs_action"},
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    assert _calls(aioclient_mock, "POST") == [(f"{API}/tasks/t-milk/completion", None)]
    assert _calls(aioclient_mock, "DELETE") == [
        (f"{API}/tasks/t-bread/completion", None)
    ]
    assert _calls(aioclient_mock, "PATCH") == []

    assert len(events) == 1
    assert events[0].data == {
        "task_id": "t-milk",
        "title": "Milk",
        "list_id": LIST_ID,
        "source": "home_assistant",
    }


@pytest.mark.usefixtures("setup_integration")
async def test_update_and_delete(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Renaming, clearing the date and deleting map to PATCH and DELETE."""
    aioclient_mock.patch(
        f"{API}/tasks/t-inbox", json=make_task("t-inbox", "Call Jan now")
    )
    aioclient_mock.delete(f"{API}/tasks/t-late", status=204)

    await hass.services.async_call(
        TODO_DOMAIN,
        "update_item",
        {"item": "t-inbox", "rename": "Call Jan now", "due_date": None},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    await hass.services.async_call(
        TODO_DOMAIN,
        "remove_item",
        {"item": ["t-late"]},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    assert _calls(aioclient_mock, "PATCH") == [
        (f"{API}/tasks/t-inbox", {"title": "Call Jan now", "when_date": None})
    ]
    assert _calls(aioclient_mock, "DELETE") == [(f"{API}/tasks/t-late", None)]


@pytest.mark.usefixtures("setup_integration")
async def test_api_errors_are_translated(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A 404 becomes a validation error, a 502 a Home Assistant error."""
    aioclient_mock.delete(f"{API}/tasks/t-late", status=404)
    aioclient_mock.post(f"{API}/tasks", status=502)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            TODO_DOMAIN,
            "remove_item",
            {"item": ["t-late"]},
            target={ATTR_ENTITY_ID: INBOX},
            blocking=True,
        )
    assert err.value.translation_key == "task_not_found"
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            TODO_DOMAIN,
            "add_item",
            {"item": "X"},
            target={ATTR_ENTITY_ID: INBOX},
            blocking=True,
        )
    assert error.value.translation_key == "cannot_connect"


@pytest.mark.usefixtures("setup_integration")
async def test_viewer_list_is_read_only(hass: HomeAssistant) -> None:
    """A list shared with the user as viewer supports no writes."""
    assert _state(hass, FAMILY).attributes["supported_features"] == 0
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            TODO_DOMAIN,
            "add_item",
            {"item": "X"},
            target={ATTR_ENTITY_ID: FAMILY},
            blocking=True,
        )


@pytest.mark.usefixtures("setup_integration")
async def test_today_entity(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Today allows completing but nothing else."""
    done = make_task("t-inbox", "Call Jan", status="done")
    aioclient_mock.post(
        f"{API}/tasks/t-inbox/completion", json={"task": done, "next_task": None}
    )
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            TODO_DOMAIN,
            "update_item",
            {"item": "t-inbox", "rename": "Other"},
            target={ATTR_ENTITY_ID: TODAY},
            blocking=True,
        )
    assert err.value.translation_key == "today_read_only"
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            TODO_DOMAIN,
            "add_item",
            {"item": "X"},
            target={ATTR_ENTITY_ID: TODAY},
            blocking=True,
        )

    await hass.services.async_call(
        TODO_DOMAIN,
        "update_item",
        {"item": "t-inbox", "status": "completed"},
        target={ATTR_ENTITY_ID: TODAY},
        blocking=True,
    )
    assert _calls(aioclient_mock, "POST") == [(f"{API}/tasks/t-inbox/completion", None)]


@pytest.mark.usefixtures("setup_integration")
async def test_lists_come_and_go(  # noqa: PLR0913, PLR0917  # pylint: disable=too-many-arguments
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    api_tasks: list[dict[str, Any]],
    api_today: list[dict[str, Any]],
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Lists come and go with their entity, and remote completions fire events."""
    events = async_capture_events(hass, EVENT_TASK_COMPLETED)
    tasks = [
        {**task, "status": "done"} if task["id"] == "t-milk" else task
        for task in api_tasks
    ]
    aioclient_mock.clear_requests()
    mock_api(
        aioclient_mock,
        [
            make_list(LIST_ID, "Groceries"),
            make_list("44444444-4444-4444-8444-444444444444", "Work"),
        ],
        tasks,
        api_today,
    )
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get("todo.mise_work") is not None
    assert hass.states.get(FAMILY) is None
    assert entity_registry.async_get(FAMILY) is None
    assert _state(hass, GROCERIES).state == "0"

    assert [event.data["task_id"] for event in events] == ["t-milk"]
    assert events[0].data["source"] == "mise"
