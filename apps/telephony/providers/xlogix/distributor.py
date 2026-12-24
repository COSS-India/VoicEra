"""Distributor client: the deployment's own xlogix account, which owns every tenant.

Each VoicEra organisation is one xlogix account, found by ``reference`` = ``org_id``.
"""

from __future__ import annotations

from typing import Any

from .api import XlogixApi


class XlogixDistributor:
    def __init__(self, base_url: str, distributor_id: str, distributor_token: str) -> None:
        self._api = XlogixApi(base_url, distributor_id, distributor_token)

    async def list_accounts(self) -> list[dict[str, Any]]:
        return await self._api.request("GET", "accounts")

    async def find_account(self, reference: str) -> dict[str, Any] | None:
        found = await self._api.request("GET", "accounts", params={"reference": reference})
        return found[0] if found else None

    async def create_account(
        self, *, reference: str, name: str, email: str, timezone: str | None = None
    ) -> dict[str, Any]:
        """Create a tenant. The answer holds its ``auth_token``, which is not shown again."""
        body = {"reference": reference, "name": name, "email": email, "timezone": timezone}
        return await self._api.request("POST", "accounts", json=body)

    async def update_account(self, account_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        return await self._api.request("PATCH", "accounts", account_id, json=changes)

    async def delete_account(self, account_id: str) -> None:
        await self._api.request("DELETE", "accounts", account_id, params={"confirm": account_id})

    async def rotate_token(self, account_id: str) -> str:
        """Return a new account token; the old one stops working at once."""
        answer = await self._api.request("POST", "accounts", account_id, "token")
        return str(answer["auth_token"])

    async def list_numbers(self, account_id: str) -> list[dict[str, Any]]:
        return await self._api.request("GET", "accounts", account_id, "numbers")

    async def add_number(
        self, account_id: str, number: str, name: str | None = None
    ) -> dict[str, Any]:
        body = {"number": number, "name": name}
        return await self._api.request("POST", "accounts", account_id, "numbers", json=body)

    async def remove_number(self, account_id: str, number: str) -> None:
        await self._api.request("DELETE", "accounts", account_id, "numbers", number)
