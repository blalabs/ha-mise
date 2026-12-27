"""Services: mise.add_task and mise.complete_task."""

from __future__ import annotations

from typing import TYPE_CHECKING

import probatio
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    ATTR_LIST_ID,
    ATTR_TASK_ID,
    ATTR_TEXT,
    DOMAIN,
    SERVICE_ADD_TASK,
    SERVICE_COMPLETE_TASK,
)
from .entity import call_api

if TYPE_CHECKING:
    from .coordinator import MiseCoordinator

ADD_TASK_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_TEXT): probatio.All(cv.string, probatio.Length(min=1)),
        probatio.Optional(ATTR_LIST_ID): cv.string,
    }
)
COMPLETE_TASK_SCHEMA = probatio.Schema({probatio.Required(ATTR_TASK_ID): cv.string})


def _coordinator(hass: HomeAssistant) -> MiseCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            coordinator: MiseCoordinator = entry.runtime_data
            return coordinator
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="not_loaded"
    )


async def _add_task(call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(call.hass)
    task = await call_api(
        coordinator.client.quick_task(call.data[ATTR_TEXT], call.data.get(ATTR_LIST_ID))
    )
    await coordinator.async_request_refresh()
    return task


async def _complete_task(call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(call.hass)
    return await call_api(coordinator.async_complete_task(call.data[ATTR_TASK_ID]))


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the Mise services."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_TASK,
        _add_task,
        schema=ADD_TASK_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_COMPLETE_TASK,
        _complete_task,
        schema=COMPLETE_TASK_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
