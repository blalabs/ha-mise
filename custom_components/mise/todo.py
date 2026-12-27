"""To-do entities for the Mise Inbox, each visible list and the Today view."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import STATUS_DONE, STATUS_OPEN, MiseConfigEntry, MiseCoordinator
from .entity import MiseEntity, call_api

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.typing import UndefinedType

LIST_KEY_PREFIX = "list_"

WRITABLE_FEATURES = (
    TodoListEntityFeature.CREATE_TODO_ITEM
    | TodoListEntityFeature.UPDATE_TODO_ITEM
    | TodoListEntityFeature.DELETE_TODO_ITEM
    | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
    | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MiseConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Mise to-do entities and follow lists as they come and go."""
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    list_entities: dict[str, MiseListTodoEntity] = {}

    async_add_entities(
        [MiseListTodoEntity(coordinator, None), MiseTodayTodoEntity(coordinator)]
    )

    @callback
    def sync_lists() -> None:
        visible = {task_list["id"] for task_list in coordinator.data.visible_lists}

        if new := [list_id for list_id in visible if list_id not in list_entities]:
            entities = [MiseListTodoEntity(coordinator, list_id) for list_id in new]
            list_entities.update(zip(new, entities, strict=True))
            async_add_entities(entities)

        # Removing the registry entry also removes the entity from the platform.
        list_prefix = f"{entry.entry_id}_{LIST_KEY_PREFIX}"
        for registry_entry in er.async_entries_for_config_entry(
            registry, entry.entry_id
        ):
            if (
                registry_entry.domain != "todo"
                or not registry_entry.unique_id.startswith(list_prefix)
            ):
                continue
            list_id = registry_entry.unique_id.removeprefix(list_prefix)
            if list_id not in visible:
                list_entities.pop(list_id, None)
                registry.async_remove(registry_entry.entity_id)

    sync_lists()
    entry.async_on_unload(coordinator.async_add_listener(sync_lists))


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _parse_datetime(value: str | None) -> datetime | None:
    return dt_util.parse_datetime(value) if value else None


def _to_item(task: dict[str, Any]) -> TodoItem:
    return TodoItem(
        summary=task.get("title"),
        uid=task["id"],
        status=(
            TodoItemStatus.COMPLETED
            if task.get("status") == STATUS_DONE
            else TodoItemStatus.NEEDS_ACTION
        ),
        due=_parse_date(task.get("when_date")),
        description=task.get("notes"),
        completed=_parse_datetime(task.get("completed_at")),
    )


def _when_date(due: date | datetime | None) -> str | None:
    if due is None:
        return None
    if isinstance(due, datetime):
        due = dt_util.as_local(due).date()
    return due.isoformat()


class _MiseTodoBase(MiseEntity, TodoListEntity):
    """Shared behaviour for Mise to-do entities."""

    def _find_task(self, uid: str | None) -> dict[str, Any]:
        for task in self._tasks():
            if task["id"] == uid:
                return task
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="task_not_found"
        )

    def _tasks(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @property
    def todo_items(self) -> list[TodoItem]:
        """Return the items from the coordinator's latest snapshot."""
        return [_to_item(task) for task in self._tasks()]

    async def _async_set_status(
        self, task: dict[str, Any], status: TodoItemStatus | None
    ) -> None:
        if status == TodoItemStatus.COMPLETED and task["status"] == STATUS_OPEN:
            await call_api(self.coordinator.async_complete_task(task["id"]))
        elif status == TodoItemStatus.NEEDS_ACTION and task["status"] == STATUS_DONE:
            await call_api(self.coordinator.async_reopen_task(task["id"]))


class MiseListTodoEntity(_MiseTodoBase):
    """The Inbox (`list_id` None) or one Mise list."""

    def __init__(self, coordinator: MiseCoordinator, list_id: str | None) -> None:
        """Show the Inbox or the given list."""
        super().__init__(
            coordinator, "inbox" if list_id is None else f"{LIST_KEY_PREFIX}{list_id}"
        )
        self.list_id = list_id
        if list_id is None:
            self._attr_translation_key = "inbox"

    def _task_list(self) -> dict[str, Any] | None:
        if self.list_id is None:
            return None
        return next(
            (
                task_list
                for task_list in self.coordinator.data.lists
                if task_list["id"] == self.list_id
            ),
            None,
        )

    @property
    def name(self) -> str | UndefinedType | None:
        """List entities are named after the list; the Inbox uses its translation."""
        if self.list_id is None:
            return super().name
        task_list = self._task_list()
        return task_list["name"] if task_list else None

    @property
    def available(self) -> bool:
        """A list entity is available while its list is visible."""
        return super().available and (
            self.list_id is None or self._task_list() is not None
        )

    @property
    def supported_features(self) -> TodoListEntityFeature:
        """Viewers of a shared list may only read it."""
        task_list = self._task_list()
        if task_list is not None and task_list.get("role") == "viewer":
            return TodoListEntityFeature(0)
        return WRITABLE_FEATURES

    def _tasks(self) -> list[dict[str, Any]]:
        return self.coordinator.data.tasks_in_list(self.list_id)

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Create a task in this list."""
        body: dict[str, Any] = {"title": item.summary}
        if self.list_id is not None:
            body["list_id"] = self.list_id
        if item.description:
            body["notes"] = item.description
        if item.due is not None:
            body["when_date"] = _when_date(item.due)
        task = await call_api(self.coordinator.client.create_task(body))
        if item.status == TodoItemStatus.COMPLETED:
            await call_api(self.coordinator.async_complete_task(task["id"]))
        else:
            await self.coordinator.async_request_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Update title, notes, to-do date and status of a task."""
        task = self._find_task(item.uid)
        changes: dict[str, Any] = {}
        if item.summary is not None and item.summary != task.get("title"):
            changes["title"] = item.summary
        if (item.description or None) != task.get("notes"):
            changes["notes"] = item.description or None
        if (when_date := _when_date(item.due)) != task.get("when_date"):
            changes["when_date"] = when_date
        if changes:
            await call_api(self.coordinator.client.update_task(task["id"], changes))
        await self._async_set_status(task, item.status)
        if changes:
            await self.coordinator.async_request_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Delete (soft) tasks."""
        for uid in uids:
            await call_api(self.coordinator.client.delete_task(uid))
        await self.coordinator.async_request_refresh()


class MiseTodayTodoEntity(_MiseTodoBase):
    """The Today view: read it and tick items off, nothing else."""

    _attr_translation_key = "today"
    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, coordinator: MiseCoordinator) -> None:
        """Show the Today view."""
        super().__init__(coordinator, "today_view")

    def _tasks(self) -> list[dict[str, Any]]:
        return self.coordinator.data.today

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Only completing (or reopening) is allowed from the Today view."""
        task = self._find_task(item.uid)
        if (
            (item.summary is not None and item.summary != task.get("title"))
            or (item.description or None) != task.get("notes")
            or _when_date(item.due) != task.get("when_date")
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="today_read_only"
            )
        await self._async_set_status(task, item.status)
