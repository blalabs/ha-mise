"""Tests for the mise.add_task and mise.complete_task services."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.mise.const import DOMAIN, EVENT_TASK_COMPLETED

from .conftest import API, LIST_ID, make_task

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )


@pytest.mark.usefixtures("setup_integration")
async def test_add_task_returns_task(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """add_task posts the text to /quick_tasks and returns the created task."""
    created = make_task("t-new", "Call Jan", list_id=LIST_ID, when_date="2026-12-15")
    aioclient_mock.post(f"{API}/quick_tasks", status=201, json=created)

    response = await hass.services.async_call(
        DOMAIN,
        "add_task",
        {"text": "Call Jan tomorrow", "list_id": LIST_ID},
        blocking=True,
        return_response=True,
    )
    assert response == created
    posts = [
        (str(url), data)
        for method, url, data, _ in aioclient_mock.mock_calls
        if method == "POST"
    ]
    assert posts == [
        (f"{API}/quick_tasks", {"text": "Call Jan tomorrow", "list_id": LIST_ID})
    ]

    # Without asking for a response the call also works.
    await hass.services.async_call(DOMAIN, "add_task", {"text": "Milk"}, blocking=True)


@pytest.mark.usefixtures("setup_integration")
async def test_complete_task_fires_event(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """complete_task completes, fires mise_task_completed and returns the result."""
    events = async_capture_events(hass, EVENT_TASK_COMPLETED)
    done = make_task("t-late", "Tax return", status="done")
    aioclient_mock.post(
        f"{API}/tasks/t-late/completion", json={"task": done, "next_task": None}
    )
    response = await hass.services.async_call(
        DOMAIN,
        "complete_task",
        {"task_id": "t-late"},
        blocking=True,
        return_response=True,
    )
    assert response == {"task": done, "next_task": None}
    assert len(events) == 1
    assert events[0].data == {
        "task_id": "t-late",
        "title": "Tax return",
        "list_id": None,
        "source": "home_assistant",
    }


@pytest.mark.usefixtures("setup_integration")
async def test_complete_unknown_task(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A 404 from Mise becomes a translated validation error."""
    aioclient_mock.post(f"{API}/tasks/nope/completion", status=404)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "complete_task", {"task_id": "nope"}, blocking=True
        )
    assert err.value.translation_key == "task_not_found"


async def test_services_need_loaded_entry(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Without a loaded entry the services raise a translated error."""
    await hass.config_entries.async_unload(setup_integration.entry_id)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "add_task", {"text": "X"}, blocking=True)
    assert err.value.translation_key == "not_loaded"


@pytest.mark.usefixtures("setup_integration")
async def test_a_read_only_token_gets_a_clear_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A 403 from Mise is not reported as a connection problem."""
    aioclient_mock.post(f"{API}/quick_tasks", status=403)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "add_task", {"text": "X"}, blocking=True)
    assert err.value.translation_key == "forbidden"
