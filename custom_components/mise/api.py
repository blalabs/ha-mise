"""Small async client for the REST API (v1) of Mise."""

from __future__ import annotations

import asyncio
from http import HTTPStatus
from typing import Any, NamedTuple

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import ACCOUNT_URL

BASE_URL = f"{ACCOUNT_URL}/api/v1"
TIMEOUT = ClientTimeout(total=15)


class MiseError(Exception):
    """Base error for the Mise API."""


class MiseConnectionError(MiseError):
    """Mise could not be reached or answered with a server error."""


class MiseAuthError(MiseError):
    """Mise rejected the token."""


class MiseForbiddenError(MiseError):
    """The token is read-only, or the account may not do this."""


class MiseNotFoundError(MiseError):
    """The object does not exist or is not visible to this user."""


class MiseValidationError(MiseError):
    """Mise rejected the request body (422)."""


class MiseConflictError(MiseError):
    """Another device changed the same record first."""


class MiseKeyError(MiseError):
    """The account is encrypted, and the key is missing or no longer right."""


class MiseNotEncryptedError(MiseError):
    """There is a key, but the server says the account is not encrypted."""


CONFLICTS: dict[str, type[MiseError]] = {
    "account_encrypted": MiseKeyError,
    "account_not_encrypted": MiseNotEncryptedError,
    "conflict": MiseConflictError,
}


class Snapshot(NamedTuple):
    """What one poll returns."""

    lists: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    today: list[dict[str, Any]]


class MiseClient:
    """Talk to the API as one account."""

    def __init__(self, session: ClientSession, access_token: str) -> None:
        """Act as the account that the token belongs to."""
        self._session = session
        self._headers = {"Authorization": f"Bearer {access_token}"}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        try:
            async with self._session.request(
                method,
                f"{BASE_URL}{path}",
                params=params,
                json=json,
                headers=self._headers,
                timeout=TIMEOUT,
            ) as response:
                if response.status == HTTPStatus.UNAUTHORIZED:
                    raise MiseAuthError
                if response.status == HTTPStatus.FORBIDDEN:
                    raise MiseForbiddenError
                if response.status == HTTPStatus.NOT_FOUND:
                    raise MiseNotFoundError
                if response.status == HTTPStatus.CONFLICT:
                    code = (await response.json()).get("error")
                    raise CONFLICTS.get(code, MiseValidationError)(code)
                if response.status == HTTPStatus.UNPROCESSABLE_ENTITY:
                    raise MiseValidationError(await response.text())
                if response.status >= 400:
                    msg = f"HTTP {response.status}"
                    raise MiseConnectionError(msg)
                if response.status == HTTPStatus.NO_CONTENT:
                    return None
                return await response.json()
        except (ClientError, TimeoutError) as err:
            raise MiseConnectionError(str(err)) from err

    async def get_me(self) -> dict[str, Any]:
        """Return the user these requests act as."""
        result: dict[str, Any] = await self._request("GET", "/me")
        return result

    async def get_encryption_check(self) -> str | None:
        """Return what a key must match, or `None` when the account is readable."""
        result: dict[str, Any] = await self._request("GET", "/me/encryption")
        return result["check"] if result["enabled"] else None

    async def get_snapshot(self) -> Snapshot:
        """Return the lists, the tasks and the Today view."""
        return Snapshot(
            *await asyncio.gather(
                self.get_lists(), self.get_tasks(), self.get_tasks(view="today")
            )
        )

    async def get_lists(self) -> list[dict[str, Any]]:
        """Return the lists visible to the user."""
        result: list[dict[str, Any]] = (await self._request("GET", "/lists"))["lists"]
        return result

    async def get_tasks(self, view: str | None = None) -> list[dict[str, Any]]:
        """Return open tasks plus recently completed ones, or the tasks of one view."""
        params = {"view": view} if view else None
        result: list[dict[str, Any]] = (
            await self._request("GET", "/tasks", params=params)
        )["tasks"]
        return result

    async def create_task(self, data: dict[str, Any]) -> dict[str, Any]:
        """Create a task."""
        result: dict[str, Any] = await self._request("POST", "/tasks", json=data)
        return result

    async def update_task(self, task_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """Patch a task."""
        result: dict[str, Any] = await self._request(
            "PATCH", f"/tasks/{task_id}", json=data
        )
        return result

    async def delete_task(self, task_id: str) -> None:
        """Soft-delete a task."""
        await self._request("DELETE", f"/tasks/{task_id}")

    async def complete_task(self, task_id: str) -> dict[str, Any]:
        """Complete a task; returns `{"task", "next_task"}`."""
        result: dict[str, Any] = await self._request(
            "POST", f"/tasks/{task_id}/completion"
        )
        return result

    async def reopen_task(self, task_id: str) -> dict[str, Any]:
        """Reopen a completed task."""
        result: dict[str, Any] = await self._request(
            "DELETE", f"/tasks/{task_id}/completion"
        )
        return result

    async def quick_task(self, text: str, list_id: str | None = None) -> dict[str, Any]:
        """Create a task from natural language."""
        body: dict[str, Any] = {"text": text}
        if list_id:
            body["list_id"] = list_id
        result: dict[str, Any] = await self._request("POST", "/quick_tasks", json=body)
        return result
