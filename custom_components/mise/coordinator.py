"""Polling coordinator for Mise lists and tasks."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    MiseAuthError,
    MiseClient,
    MiseError,
    MiseKeyError,
    MiseNotEncryptedError,
)
from .const import DOMAIN, EVENT_TASK_COMPLETED, UPDATE_INTERVAL_SECONDS

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

STATUS_OPEN = "open"
STATUS_DONE = "done"

type MiseConfigEntry = ConfigEntry[MiseCoordinator]


@dataclass
class MiseData:
    """One snapshot of the account."""

    lists: list[dict[str, Any]] = field(default_factory=list)
    tasks: list[dict[str, Any]] = field(default_factory=list)
    today: list[dict[str, Any]] = field(default_factory=list)

    @property
    def visible_lists(self) -> list[dict[str, Any]]:
        """Lists that are neither archived nor deleted."""
        return [
            task_list
            for task_list in self.lists
            if not task_list.get("archived") and task_list.get("deleted_at") is None
        ]

    def tasks_in_list(self, list_id: str | None) -> list[dict[str, Any]]:
        """Open and done tasks in a list (`None` = Inbox), cancelled ones left out."""
        return [
            task
            for task in self.tasks
            if task.get("list_id") == list_id
            and task.get("status") in (STATUS_OPEN, STATUS_DONE)
            and task.get("deleted_at") is None
        ]

    def overdue(self, today: date) -> list[dict[str, Any]]:
        """Open tasks whose to-do date or deadline lies before today."""
        today_iso = today.isoformat()
        return [
            task
            for task in self.tasks
            if task.get("status") == STATUS_OPEN
            and task.get("deleted_at") is None
            and any(
                (value := task.get(key)) and value < today_iso
                for key in ("when_date", "deadline")
            )
        ]


class MiseCoordinator(DataUpdateCoordinator[MiseData]):
    """Fetch lists, tasks and the Today view every 30 seconds."""

    config_entry: MiseConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MiseConfigEntry, client: MiseClient
    ) -> None:
        """Poll with the given client."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        self.client = client
        # Last known status per task id, to notice open -> done transitions.
        self._known_status: dict[str, str] | None = None

    @property
    def device_info(self) -> DeviceInfo:
        """The single service device that all Mise entities belong to."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.config_entry.entry_id)},
            name="Mise",
            manufacturer="Blalabs",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def _async_update_data(self) -> MiseData:
        try:
            lists, tasks, today = await self.client.get_snapshot()
        except MiseAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="unauthorized"
            ) from err
        except MiseKeyError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="account_encrypted"
            ) from err
        except MiseNotEncryptedError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="account_not_encrypted"
            ) from err
        except MiseError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from err

        self._detect_completions(tasks)
        return MiseData(lists=lists, tasks=tasks, today=today)

    def _detect_completions(self, tasks: list[dict[str, Any]]) -> None:
        previous = self._known_status
        self._known_status = {task["id"]: task["status"] for task in tasks}
        if previous is None:
            return
        for task in tasks:
            if (
                previous.get(task["id"]) == STATUS_OPEN
                and task["status"] == STATUS_DONE
            ):
                self._fire_completed(task, source="mise")

    def _fire_completed(self, task: dict[str, Any], source: str) -> None:
        self.hass.bus.async_fire(
            EVENT_TASK_COMPLETED,
            {
                "task_id": task["id"],
                "title": task.get("title"),
                "list_id": task.get("list_id"),
                "source": source,
            },
        )

    async def async_complete_task(self, task_id: str) -> dict[str, Any]:
        """Complete a task, fire the event and refresh."""
        result = await self.client.complete_task(task_id)
        task = result["task"]
        if self._known_status is not None:
            # The next poll must not fire the event a second time.
            self._known_status[task["id"]] = task["status"]
        self._fire_completed(task, source="home_assistant")
        await self.async_request_refresh()
        return result

    async def async_reopen_task(self, task_id: str) -> dict[str, Any]:
        """Reopen a completed task and refresh."""
        task = await self.client.reopen_task(task_id)
        if self._known_status is not None:
            self._known_status[task["id"]] = task["status"]
        await self.async_request_refresh()
        return task


def local_today() -> date:
    """Today's date in Home Assistant's time zone."""
    return dt_util.now().date()
