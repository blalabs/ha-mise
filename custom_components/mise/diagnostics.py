"""Diagnostics: only counts, no token, no key and no texts."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from .const import CONF_ENCRYPTION_KEY

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import MiseConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,  # noqa: ARG001  # pylint: disable=unused-argument
    entry: MiseConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "last_update_success": coordinator.last_update_success,
        "update_interval": str(coordinator.update_interval),
        "encrypted": CONF_ENCRYPTION_KEY in entry.data,
        "lists": len(data.lists),
        "visible_lists": len(data.visible_lists),
        "today": len(data.today),
        "tasks_by_status": dict(Counter(task["status"] for task in data.tasks)),
    }
