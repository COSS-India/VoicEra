"""HTTP access to the xlogix partner API, for the account and the distributor client."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from apps.telephony.base import DEFAULT_TIMEOUT

logger = logging.getLogger(__name__)


class XlogixApiError(Exception):
    """A refused or failed call. ``status_code`` is ``None`` when xlogix did not answer."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, list):  # validation errors, one entry per field
        detail = "; ".join(str(item.get("msg")) for item in detail if isinstance(item, dict))
    return str(detail or f"HTTP {response.status_code}")


class XlogixApi:
    """HTTP Basic client: the id is the user name, the token the password."""

    def __init__(self, base_url: str, auth_id: str, auth_token: str) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self._auth = (auth_id, auth_token)

    async def request(
        self,
        method: str,
        *path: str,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Call ``{base_url}/{path parts}``; return the JSON answer, ``None`` when empty."""
        if not self.base_url:
            raise XlogixApiError("XLOGIX_BASE_URL is not configured")
        url = "/".join([self.base_url, *(quote(part, safe="+") for part in path)])
        try:
            async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
                response = await client.request(
                    method, url, auth=self._auth, json=json, params=params
                )
        except httpx.RequestError as exc:
            logger.error("xlogix API not reachable: %s %s: %s", method, url, exc)
            raise XlogixApiError("Failed to connect to the xlogix API") from exc
        if response.status_code >= 400:
            detail = _detail(response)
            logger.error("xlogix API: %s %s: %s %s", method, url, response.status_code, detail)
            raise XlogixApiError(f"xlogix: {detail}", status_code=response.status_code)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise XlogixApiError("xlogix API did not return JSON") from exc
