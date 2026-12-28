"""The client for an account with end-to-end encryption.

The server only keeps sealed records there, so the work it does for other accounts
(views, repeating tasks, deleting steps) happens here.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from homeassistant.util import dt as dt_util

from .api import (
    MiseClient,
    MiseConflictError,
    MiseKeyError,
    MiseNotFoundError,
    MiseValidationError,
    Snapshot,
)
from .encryption import AccountKey, UnreadableError
from .recurrence import Rule, next_date

if TYPE_CHECKING:
    from collections.abc import Callable

    from aiohttp import ClientSession

LIST = "list"
TASK = "task"
KINDS = (LIST, TASK)
MAX_ATTEMPTS = 5
RECENT = timedelta(days=30)

type Record = dict[str, Any]


class Edit:
    """Changes that belong together. Reads see the changes made so far."""

    def __init__(self, records: dict[str, dict[str, Record]], account_id: str) -> None:
        """Start from the records of the last pull."""
        self._records = records
        self.account_id = account_id
        self.now = dt_util.now()
        self.timestamp = _format(self.now)
        self.changes: dict[tuple[str, str], Record | None] = {}

    def get(self, kind: str, record_id: str) -> Record | None:
        """Return a copy of a record."""
        if (kind, record_id) in self.changes:
            record = self.changes[kind, record_id]
        else:
            record = self._records[kind].get(record_id)
        return dict(record) if record is not None else None

    def task(self, task_id: str) -> Record:
        """Return a copy of a task that must exist."""
        if (task := self.get(TASK, task_id)) is None:
            raise MiseNotFoundError
        return task

    def save(self, kind: str, record_id: str, record: Record) -> None:
        """Change or add a record."""
        self.changes[kind, record_id] = {
            **record,
            "created_at": record.get("created_at") or self.timestamp,
            "updated_at": self.timestamp,
        }

    def delete_tasks(self, matches: Callable[[str, Record], bool]) -> None:
        """Delete the tasks this is true for."""
        for task_id, task in self._records[TASK].items():
            if matches(task_id, task):
                self.changes[TASK, task_id] = None

    def write_task(self, task_id: str, fields: dict[str, Any]) -> None:
        """Create or change a task."""
        old = self.get(TASK, task_id)
        task = {
            **(
                old
                or {
                    "status": "open",
                    "sort_order": 0,
                    "postponed_count": 0,
                    "tags": [],
                    "people": [],
                    "created_by": self.account_id,
                }
            ),
            **fields,
        }
        if not (task.get("title") or "").strip():
            msg = "title"
            raise MiseValidationError(msg)
        if (list_id := task.get("list_id")) and self.get(LIST, list_id) is None:
            msg = "list_id"
            raise MiseValidationError(msg)
        if not task.get("when_date") and task.get("when_bucket") == "evening":
            # Home Assistant can clear the date, but does not know about the evening.
            task["when_bucket"] = None
        before, after = (old or {}).get("when_date"), task.get("when_date")
        today = self.now.date().isoformat()
        if task["status"] == "open" and before and after and before <= today < after:
            task["postponed_count"] = (task.get("postponed_count") or 0) + 1
        self.save(TASK, task_id, task)

    def complete_task(self, task_id: str) -> str | None:
        """Complete a task; returns the ID of the next one in its series."""
        task = self.task(task_id)
        if task["status"] != "open":
            return None
        if recurrence := task.get("recurrence"):
            task["series_id"] = task.get("series_id") or task_id
        self.save(
            TASK, task_id, {**task, "status": "done", "completed_at": self.timestamp}
        )
        if not recurrence:
            return None

        today = self.now.date()
        previous = _date(task.get("when_date"))
        try:
            rule = Rule.parse(recurrence["rule"])
        except ValueError as err:
            raise MiseValidationError(str(err)) from err
        following = next_date(rule, recurrence.get("mode", ""), previous, today)
        shift = following - (previous or today)

        task |= {
            "when_date": following.isoformat(),
            "postponed_count": 0,
            "created_at": None,
        }
        if deadline := _date(task.get("deadline")):
            task["deadline"] = (deadline + shift).isoformat()
        if reminder := _datetime(task.get("reminder_at")):
            # The same time on the clock, also when daylight saving changes.
            task["reminder_at"] = _format(dt_util.as_local(reminder) + shift)
        next_id = str(uuid4())
        self.save(TASK, next_id, task)
        return next_id

    def reopen_task(self, task_id: str) -> None:
        """Reopen a task, and delete the next one its completion made."""
        task = self.task(task_id)
        if task["status"] == "open":
            return
        series, completed = task.get("series_id"), _datetime(task.get("completed_at"))
        if series and completed:
            self.delete_tasks(
                lambda other_id, other: (
                    other_id != task_id
                    and other.get("series_id") == series
                    and other["status"] == "open"
                    and (_datetime(other.get("created_at")) or completed) >= completed
                )
            )
        self.save(TASK, task_id, {**task, "status": "open", "completed_at": None})


class SealedClient(MiseClient):
    """Answers like `MiseClient`, from records only this key can read."""

    def __init__(
        self,
        session: ClientSession,
        access_token: str,
        account_id: str,
        key: AccountKey,
    ) -> None:
        """Read the account with this key."""
        super().__init__(session, access_token)
        self._account_id = account_id
        self._key = key
        self._records: dict[str, dict[str, Record]] = {kind: {} for kind in KINDS}
        self._revs: dict[tuple[str, str], int] = {}
        self._rev = 0
        self._lock = asyncio.Lock()

    async def get_snapshot(self) -> Snapshot:
        """Pull what changed and return the lists, the tasks and the Today view."""
        async with self._lock:
            await self._pull()
            lists = [self._wire(LIST, list_id) for list_id in self._records[LIST]]
            tasks = [self._wire(TASK, task_id) for task_id in self._records[TASK]]
        lists.sort(key=_order)
        tasks.sort(key=_order)
        since = dt_util.utcnow() - RECENT
        recent = [
            task
            for task in tasks
            if task["status"] == "open"
            or (
                (completed := _datetime(task.get("completed_at"))) and completed > since
            )
        ]
        return Snapshot(lists, recent, _today(tasks))

    async def create_task(self, data: dict[str, Any]) -> dict[str, Any]:
        """Create a task."""
        task_id = str(uuid4())
        await self._edit(lambda edit: edit.write_task(task_id, data))
        return self._wire(TASK, task_id)

    async def update_task(self, task_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """Change a task."""

        def change(edit: Edit) -> None:
            edit.task(task_id)
            edit.write_task(task_id, data)

        await self._edit(change)
        return self._wire(TASK, task_id)

    async def delete_task(self, task_id: str) -> None:
        """Delete a task and its steps."""

        def change(edit: Edit) -> None:
            edit.task(task_id)
            edit.delete_tasks(
                lambda other_id, other: task_id in (other_id, other.get("parent_id"))
            )

        await self._edit(change)

    async def complete_task(self, task_id: str) -> dict[str, Any]:
        """Complete a task; returns `{"task", "next_task"}`."""
        next_id = await self._edit(lambda edit: edit.complete_task(task_id))
        return {
            "task": self._wire(TASK, task_id),
            "next_task": self._wire(TASK, next_id) if next_id else None,
        }

    async def reopen_task(self, task_id: str) -> dict[str, Any]:
        """Reopen a completed task."""
        await self._edit(lambda edit: edit.reopen_task(task_id))
        return self._wire(TASK, task_id)

    async def quick_task(self, text: str, list_id: str | None = None) -> dict[str, Any]:
        """Use the text as title: only the server and the apps understand more."""
        return await self.create_task({"title": text, "list_id": list_id})

    def _wire(self, kind: str, record_id: str) -> dict[str, Any]:
        return {
            **self._records[kind][record_id],
            "id": record_id,
            "rev": self._revs[kind, record_id],
        }

    async def _edit[T](self, change: Callable[[Edit], T]) -> T:
        """Apply a change to the latest records; again when another device was first."""
        async with self._lock:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                await self._pull()
                edit = Edit(self._records, self._account_id)
                result = change(edit)
                try:
                    await self._push(edit)
                except MiseConflictError:
                    if attempt == MAX_ATTEMPTS:
                        raise
                else:
                    return result
        raise MiseConflictError

    async def _pull(self) -> None:
        page = await self._request(
            "GET", "/sealed_records", params={"since": str(self._rev)}
        )
        for record in page["records"]:
            kind, record_id, payload = record["kind"], record["id"], record["payload"]
            if kind not in KINDS:
                continue
            data = None
            if payload is not None:
                try:
                    data = self._key.open(kind, record_id, payload)
                except UnreadableError as err:
                    raise MiseKeyError from err
            self._store(kind, record_id, record["rev"], data)
        self._rev = page["rev"]

    async def _push(self, edit: Edit) -> None:
        if not edit.changes:
            return
        records = [
            {
                "id": record_id,
                "kind": kind,
                "payload": self._key.seal(kind, record_id, data) if data else None,
                "base_rev": self._revs.get((kind, record_id), 0),
            }
            for (kind, record_id), data in edit.changes.items()
        ]
        answer = await self._request(
            "POST", "/sealed_records", json={"records": records}
        )
        # `_rev` stays: changes of other devices in between are still to be pulled.
        for record in answer["records"]:
            kind, record_id = record["kind"], record["id"]
            self._store(kind, record_id, record["rev"], edit.changes[kind, record_id])

    def _store(self, kind: str, record_id: str, rev: int, data: Record | None) -> None:
        self._revs[kind, record_id] = rev
        if data is None:
            self._records[kind].pop(record_id, None)
        else:
            self._records[kind][record_id] = data


def _today(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the open tasks with a to-do date up to today, the evening last."""
    today = dt_util.now().date().isoformat()
    found = [
        task
        for task in tasks
        if task["status"] == "open"
        and (when := task.get("when_date"))
        and when <= today
        and task.get("when_bucket") != "someday"
    ]
    return sorted(found, key=lambda task: task.get("when_bucket") == "evening")


def _order(record: dict[str, Any]) -> tuple[int, str, str]:
    return (
        record.get("sort_order") or 0,
        record.get("created_at") or "",
        record["id"],
    )


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _datetime(value: str | None) -> datetime | None:
    return dt_util.parse_datetime(value) if value else None


def _format(value: datetime) -> str:
    text = value.astimezone(UTC).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")
