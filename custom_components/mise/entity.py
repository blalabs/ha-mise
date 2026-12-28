"""Shared entity base and error translation for Mise."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import (
    MiseAuthError,
    MiseError,
    MiseForbiddenError,
    MiseKeyError,
    MiseNotEncryptedError,
    MiseNotFoundError,
    MiseValidationError,
)
from .const import DOMAIN
from .coordinator import MiseCoordinator

if TYPE_CHECKING:
    from collections.abc import Awaitable


class MiseEntity(CoordinatorEntity[MiseCoordinator]):
    """An entity on the Mise service device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MiseCoordinator, key: str) -> None:
        """Give the entity a stable ID on the Mise device."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = coordinator.device_info


async def call_api[T](call: Awaitable[T]) -> T:
    """Await an API call, turning Mise errors into translated HA errors."""
    try:
        return await call
    except MiseNotFoundError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="task_not_found"
        ) from err
    except MiseValidationError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="invalid_request"
        ) from err
    except MiseForbiddenError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="forbidden"
        ) from err
    except MiseAuthError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="unauthorized"
        ) from err
    except MiseKeyError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="account_encrypted"
        ) from err
    except MiseNotEncryptedError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="account_not_encrypted"
        ) from err
    except MiseError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from err


def task_titles(tasks: list[dict[str, Any]]) -> list[str]:
    """Titles of tasks, for state attributes."""
    return [task.get("title") or "" for task in tasks]
