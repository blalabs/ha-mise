"""Tests for an account with end-to-end encryption, against a server that can't read."""

# Fixtures use other fixtures by name.
# pylint: disable=redefined-outer-name

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.components.todo import DOMAIN as TODO_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.mise.const import DOMAIN, EVENT_TASK_COMPLETED
from custom_components.mise.diagnostics import async_get_config_entry_diagnostics

from .conftest import ACCOUNT_ID, API, KEY, LIST_ID, SEALED_DATA, today_iso

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from yarl import URL


class SealedServer:
    """Keeps records like Mise does, and never sees a title."""

    def __init__(self, mock: AiohttpClientMocker) -> None:
        """Answer the two requests for sealed records."""
        self.records: dict[str, dict[str, Any]] = {}
        self.rev = 0
        self.error: str | None = None
        self.before_write: list[tuple[str, dict[str, Any]]] = []
        mock.get(f"{API}/me", status=401)
        mock.get(f"{API}/sealed_records", side_effect=self._read)
        mock.post(f"{API}/sealed_records", side_effect=self._write)

    def put(self, kind: str, record_id: str, data: dict[str, Any] | None) -> None:
        """Write as another device."""
        self.rev += 1
        payload = KEY.seal(kind, record_id, data) if data else None
        self.records[record_id] = {
            "id": record_id,
            "kind": kind,
            "payload": payload,
            "rev": self.rev,
        }

    def task(self, task_id: str) -> dict[str, Any] | None:
        """Read a task as another device."""
        payload = self.records[task_id]["payload"]
        return KEY.open("task", task_id, payload) if payload else None

    def tasks(self) -> dict[str, dict[str, Any]]:
        """All live tasks by title."""
        return {
            task["title"]: {**task, "id": record_id}
            for record_id, record in self.records.items()
            if record["kind"] == "task" and (task := self.task(record_id))
        }

    def _respond(
        self, method: str, url: URL, body: dict[str, Any]
    ) -> AiohttpClientMockResponse:
        if self.error:
            return AiohttpClientMockResponse(
                method, url, status=409, json={"error": self.error}
            )
        return AiohttpClientMockResponse(method, url, json=body)

    async def _read(self, method: str, url: URL, _: Any) -> AiohttpClientMockResponse:
        since = int(url.query["since"])
        found = [record for record in self.records.values() if record["rev"] > since]
        return self._respond(method, url, {"records": found, "rev": self.rev})

    async def _write(
        self, method: str, url: URL, data: dict[str, Any]
    ) -> AiohttpClientMockResponse:
        if self.before_write:
            task_id, task = self.before_write.pop(0)
            self.put("task", task_id, task)
        for record in data["records"]:
            current = self.records.get(record["id"], {"rev": 0})
            if record["base_rev"] != current["rev"]:
                return AiohttpClientMockResponse(
                    method, url, status=409, json={"error": "conflict"}
                )
        self.rev += 1
        written = []
        for record in data["records"]:
            stored = {k: record[k] for k in ("id", "kind", "payload")}
            self.records[record["id"]] = stored | {"rev": self.rev}
            written.append(self.records[record["id"]])
        return self._respond(method, url, {"records": written})


def task(title: str, **extra: Any) -> dict[str, Any]:
    """Return a task as the apps seal it."""
    return {"title": title, "status": "open", "sort_order": 0, **extra}


@pytest.fixture
def server(aioclient_mock: AiohttpClientMocker) -> SealedServer:
    """Fill an encrypted account."""
    server = SealedServer(aioclient_mock)
    server.put("list", LIST_ID, {"name": "Groceries", "role": "owner"})
    server.put("person", "p-1", {"name": "Jan"})
    server.put("task", "t-milk", task("Milk", list_id=LIST_ID, tags=["shop"]))
    server.put("task", "t-late", task("Tax return", when_date=today_iso(-1)))
    server.put("task", "t-later", task("Later", when_date=today_iso(1)))
    server.put(
        "task", "t-old", task("Old", status="done", completed_at="2020-01-01T00:00:00Z")
    )
    server.put("task", "t-gone", None)
    return server


@pytest.fixture
async def entry(hass: HomeAssistant, server: SealedServer) -> MockConfigEntry:  # noqa: ARG001  # pylint: disable=unused-argument,redefined-outer-name
    """Set up Mise with the key of the account."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DOMAIN, version=1, minor_version=3, data=SEALED_DATA
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def todo(hass: HomeAssistant, service: str, item: str, **data: Any) -> None:
    """Call an action on the Inbox."""
    entity = data.pop("entity", "todo.mise_inbox")
    await hass.services.async_call(
        TODO_DOMAIN,
        service,
        {"entity_id": entity, "item": item, **data},
        blocking=True,
    )
    await hass.async_block_till_done()


def state(hass: HomeAssistant, entity_id: str) -> str:
    """Return the state of an entity."""
    found = hass.states.get(entity_id)
    assert found
    return found.state


@pytest.mark.usefixtures("entry")
async def test_entities_show_the_opened_records(hass: HomeAssistant) -> None:
    """Lists, Today and the counts are made here."""
    assert state(hass, "todo.mise_groceries") == "1"
    assert state(hass, "todo.mise_inbox") == "2"
    assert state(hass, "todo.mise_today") == "1"
    assert state(hass, "sensor.mise_overdue") == "1"


@pytest.mark.usefixtures("entry")
async def test_adding_changing_and_deleting(
    hass: HomeAssistant, server: SealedServer, aioclient_mock: AiohttpClientMocker
) -> None:
    """The server gets sealed records with everything the apps need."""
    await todo(
        hass, "add_item", "Secret plan", due_date=today_iso(), description="Notes"
    )
    added = server.tasks()["Secret plan"]
    assert added["status"] == "open"
    assert added["when_date"] == today_iso()
    assert added["notes"] == "Notes"
    assert added["created_by"] == ACCOUNT_ID
    assert added["created_at"].endswith("Z")
    assert "Secret plan" not in str(aioclient_mock.mock_calls)
    assert state(hass, "todo.mise_today") == "2"

    await todo(hass, "update_item", "Secret plan", due_date=today_iso(3))
    changed = server.tasks()["Secret plan"]
    assert (changed["when_date"], changed["postponed_count"]) == (today_iso(3), 1)
    assert changed["notes"] == "Notes"

    server.put("task", "t-step", task("Step", parent_id=added["id"]))
    await todo(hass, "remove_item", "Secret plan")
    assert "Secret plan" not in server.tasks()
    assert "Step" not in server.tasks()


@pytest.mark.usefixtures("entry")
async def test_a_field_of_another_device_survives(
    hass: HomeAssistant, server: SealedServer
) -> None:
    """When another device was first, its change stays and ours is made again."""
    entity = "todo.mise_groceries"
    server.before_write = [
        ("t-milk", task("Milk", list_id=LIST_ID, tags=["urgent"], energy="low"))
    ]
    await todo(hass, "update_item", "Milk", rename="Oat milk", entity=entity)
    milk = server.task("t-milk")
    assert milk
    assert milk["title"] == "Oat milk"
    assert (milk["tags"], milk["energy"]) == (["urgent"], "low")


@pytest.mark.usefixtures("entry")
async def test_repeating_tasks_continue(
    hass: HomeAssistant, server: SealedServer
) -> None:
    """Completing makes the next task, and reopening removes it again."""
    reminder = dt_util.now().replace(hour=9, minute=0, second=0, microsecond=0)
    server.put(
        "task",
        "t-plants",
        task(
            "Plants",
            when_date=today_iso(),
            deadline=today_iso(1),
            reminder_at=reminder.isoformat(),
            recurrence={"rule": "FREQ=DAILY;INTERVAL=2", "mode": "schedule"},
            created_at="2020-01-01T00:00:00Z",
        ),
    )
    events = async_capture_events(hass, EVENT_TASK_COMPLETED)
    answer = await hass.services.async_call(
        DOMAIN,
        "complete_task",
        {"task_id": "t-plants"},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()

    assert answer
    following = answer["next_task"]
    assert isinstance(following, dict)
    assert following["when_date"] == today_iso(2)
    assert following["deadline"] == today_iso(3)
    assert following["series_id"] == "t-plants"
    assert following["status"] == "open"
    moved = dt_util.parse_datetime(str(following["reminder_at"]))
    assert moved
    assert dt_util.as_local(moved).strftime("%H:%M") == "09:00"
    done = server.task("t-plants")
    assert done
    assert done["status"] == "done"
    assert [event.data["title"] for event in events] == ["Plants"]

    await todo(hass, "update_item", "t-plants", status="needs_action")
    assert server.tasks()["Plants"]["id"] == "t-plants"
    assert server.records[str(following["id"])]["payload"] is None


@pytest.mark.usefixtures("entry")
async def test_add_task_keeps_the_text(
    hass: HomeAssistant, server: SealedServer
) -> None:
    """The text never goes to the server to be understood."""
    await hass.services.async_call(
        DOMAIN, "add_task", {"text": "Call Jan tomorrow"}, blocking=True
    )
    assert "Call Jan tomorrow" in server.tasks()


@pytest.mark.parametrize("error", ["account_encrypted", "account_not_encrypted"])
async def test_a_changed_account_asks_the_user(
    hass: HomeAssistant, entry: MockConfigEntry, server: SealedServer, error: str
) -> None:
    """Never go on by ourselves when encryption was changed elsewhere."""
    server.error = error
    with pytest.raises(HomeAssistantError):
        await todo(hass, "add_item", "Not sent")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_records_of_another_key_ask_the_user(
    hass: HomeAssistant, entry: MockConfigEntry, server: SealedServer
) -> None:
    """Encryption was turned on again with a new code."""
    server.put("task", "t-new", task("New"))
    server.records["t-new"]["payload"] = server.records["t-milk"]["payload"]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(hass.config_entries.flow.async_progress()) == 1


async def test_diagnostics_hold_no_key(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Only whether there is one."""
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["encrypted"] is True
    assert KEY.hex() not in str(diagnostics)
