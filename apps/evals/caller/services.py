"""Shared HTTP and provider-auth helpers for simulated-caller services."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from apps.evals.common.extcall_log import external_call
from apps.runtime.services.backend import BackendError

if TYPE_CHECKING:
    from apps.evals.caller.place_call import CallSetup

_TIMEOUT_S = 20.0
_RETRY_AFTER_S = 1.0
PROVIDER_LABELS = {
    "sarvam": "Sarvam",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
}


class ServiceFailed(Exception):
    """A caller service call failed; message is safe to persist."""


class _Transient(ServiceFailed):
    """Retryable caller service failure (429, 5xx, or transport error)."""


@dataclass(frozen=True)
class Request:
    """One outgoing HTTP POST to an external caller service."""

    service: str
    data_type: str
    label: str
    url: str
    headers: dict[str, str]
    bytes_out: int
    body: dict[str, Any]


async def read_api_key(provider: str, backend: Any) -> str:
    """Read a provider API key from VoicEra provider auth using ``EVAL_ORG_ID``."""
    label = PROVIDER_LABELS.get(provider, provider)
    org = os.environ.get("EVAL_ORG_ID", "").strip()
    if not org:
        raise ServiceFailed("EVAL_ORG_ID is not set")
    try:
        auth = await backend.get_provider_auth_internal(provider, org)
    except BackendError as exc:
        raise ServiceFailed(f"{label} auth failed: {type(exc).__name__}") from None
    key = auth.get("api_key") if isinstance(auth, dict) else None
    if not isinstance(key, str) or not key.strip():
        raise ServiceFailed(f"{label} provider auth has no api_key")
    return key


def _check_status(resp: httpx.Response, label: str) -> None:
    if resp.status_code == 429 or resp.status_code >= 500:
        raise _Transient(f"{label} failed: HTTP {resp.status_code}")
    if not resp.is_success:
        raise ServiceFailed(f"{label} failed: HTTP {resp.status_code}")


def _parse_response(resp: httpx.Response, label: str) -> dict[str, Any]:
    _check_status(resp, label)
    try:
        data = resp.json()
    except ValueError:
        raise ServiceFailed(f"{label} failed: invalid JSON") from None
    if not isinstance(data, dict):
        raise ServiceFailed(f"{label} failed: expected JSON object")
    return data


async def _post_once(
    client: httpx.AsyncClient,
    setup: CallSetup,
    run_id: str | None,
    request: Request,
) -> dict[str, Any]:
    async with external_call(
        setup.store,
        run_id,
        request.service,
        request.data_type,
        bytes_out=request.bytes_out,
    ) as call:
        try:
            resp = await client.post(
                request.url, headers=request.headers, **request.body
            )
        except httpx.TransportError as exc:
            call.status = type(exc).__name__
            raise _Transient(f"{request.label} failed: {type(exc).__name__}") from None
        except httpx.HTTPError as exc:
            call.status = type(exc).__name__
            raise ServiceFailed(
                f"{request.label} failed: {type(exc).__name__}"
            ) from None
        call.bytes_in = len(resp.content)
        call.status = str(resp.status_code)
        return _parse_response(resp, request.label)


async def post(
    setup: CallSetup, run_id: str | None, request: Request
) -> dict[str, Any]:
    """POST ``request`` with one retry on transient failures and extcall logging."""
    async with httpx.AsyncClient(
        timeout=_TIMEOUT_S, transport=setup.transport
    ) as client:
        try:
            return await _post_once(client, setup, run_id, request)
        except _Transient:
            await asyncio.sleep(_RETRY_AFTER_S)
        return await _post_once(client, setup, run_id, request)
