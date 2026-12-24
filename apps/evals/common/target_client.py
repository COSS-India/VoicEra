"""Client for a target VoicEra API: agent, web call, call record, transcript, metrics, recording.

The bearer token comes from VoicEra provider auth (X-R19). It lives only in the
HTTP client's headers and never reaches an error message or a log line: those carry
the method, path and status (or exception class) and nothing else.
"""

from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Self

import httpx
from loguru import logger

from apps.evals.common.config import EvalConfig
from apps.evals.common.extcall_log import external_call
from apps.evals.common.safety import TargetRefusedError, check_target, run_target
from apps.evals.contracts import Target
from apps.runtime.services.backend import BackendError, backend_client

_RETRY = object()  # sentinel: this attempt failed in a retryable way
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)


def _check_call_id(call_id: str) -> str:
    # ponytail: validated UUID needs no URL-escaping
    if not isinstance(call_id, str) or not _UUID_RE.match(call_id):
        raise ValueError("invalid call_id: must be a UUID")
    return call_id


def _retry_error(exc: httpx.TransportError, connect_only: bool) -> bool:
    return not connect_only or isinstance(
        exc, (httpx.ConnectError, httpx.ConnectTimeout)
    )


async def _read_token(target: Target, backend: Any) -> str:
    org = os.environ.get("EVAL_ORG_ID", "").strip()
    if not org:
        raise TargetApiError("EVAL_ORG_ID is not set")
    try:
        auth = await backend.get_provider_auth_internal(target.token_ref, org)
    except BackendError:
        raise TargetApiError(
            f"Cannot read provider auth {target.token_ref} for org {org}"
        ) from None
    token = auth.get("token") if isinstance(auth, dict) else None
    if not token or not isinstance(token, str):
        raise TargetApiError(
            f"Provider auth {target.token_ref} for org {org} has no token"
        )
    return token


def _resolve_target(
    target_id: str,
    config: EvalConfig,
    allow_production: bool,
    store: Any,
    run_id: str | None,
) -> Target:
    if run_id is None:
        return check_target(target_id, config.allowlist, allow_production)
    if allow_production:
        raise ValueError("allow_production comes from the run when run_id is given")
    run = store.get_run(run_id)
    if run is None:
        raise TargetRefusedError(f"run {run_id!r} not found")
    return run_target(run, target_id, config.allowlist)


def _json(response: httpx.Response, label: str) -> Any:
    try:
        return response.json()
    except ValueError:
        raise TargetApiError(f"{label} failed: bad JSON") from None


class TargetAuthError(Exception):
    """The target rejected the token (401)."""


class TargetApiError(Exception):
    """Any other failure talking to the target API."""


class TargetClient:
    """Async client for one target agent. Build it with :meth:`open`."""

    def __init__(
        self,
        target: Target,
        http: httpx.AsyncClient,
        retry_delays_s: list[float],
        store: Any,
        run_id: str | None = None,
    ) -> None:
        self.target = target
        self._http = http
        self._retry_delays_s = list(retry_delays_s)
        self._store = store
        self._run_id = run_id
        self.agent: dict | None = None

    @classmethod
    async def open(
        cls,
        target_id: str,
        config: EvalConfig,
        *,
        allow_production: bool = False,
        store: Any,
        run_id: str | None = None,
        backend: Any = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> TargetClient:
        """Check the allow-list, read the token, build the client, and check the agent.

        With ``run_id`` the target and production confirmation come from the run.
        """
        target = _resolve_target(target_id, config, allow_production, store, run_id)
        token = await _read_token(target, backend or backend_client)
        http = httpx.AsyncClient(
            base_url=target.api_base_url.rstrip("/") + "/api/v1",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=config.limits.target_api.timeout_s,
            follow_redirects=False,
            transport=transport,
        )
        client = cls(target, http, config.limits.target_api.retry_delays_s, store, run_id)
        try:
            agent = await client.get_agent()
            client._check_agent(agent)
        except BaseException:
            await client.aclose()
            raise
        client.agent = agent
        return client

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def __repr__(self) -> str:
        return f"TargetClient(target_id={self.target.target_id!r})"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        data_type: str,
        json: Any = None,
        retry_connect_only: bool = False,
    ) -> httpx.Response | None:
        """Send one request with retries. None on 404."""
        retry = "connect" if retry_connect_only else "all"
        for delay in self._retry_delays_s:
            result = await self._attempt(method, path, data_type, json, retry)
            if result is not _RETRY:
                return result
            await asyncio.sleep(delay)
        return await self._attempt(method, path, data_type, json, "none")

    async def _attempt(
        self, method: str, path: str, data_type: str, json: Any, retry: str
    ) -> Any:
        """One request: a response, None (404), or ``_RETRY``."""
        request = self._http.build_request(method, path, json=json)
        try:
            async with external_call(
                self._store, self._run_id, "target_api", data_type, len(request.content)
            ) as call:
                response = await self._http.send(request)
                call.status = str(response.status_code)
                call.bytes_in = len(response.content)
        except httpx.TransportError as exc:
            name = type(exc).__name__
            if retry != "none" and _retry_error(exc, retry == "connect"):
                logger.warning(f"{method} {path} failed: {name}; retrying")
                return _RETRY
            raise TargetApiError(f"{method} {path} failed: {name}") from None
        return self._handle_status(response, f"{method} {path}", retry == "all")

    @staticmethod
    def _handle_status(response: httpx.Response, label: str, retry_5xx: bool) -> Any:
        status = response.status_code
        if 200 <= status < 300:
            return response
        if status == 404:
            return None
        if status == 401:
            raise TargetAuthError("target token expired or invalid; save a new one")
        if retry_5xx and status >= 500:
            logger.warning(f"{label} failed: {status}; retrying")
            return _RETRY
        raise TargetApiError(f"{label} failed: {status}")

    async def _must(self, path: str, *, data_type: str) -> httpx.Response:
        response = await self._request("GET", path, data_type=data_type)
        if response is None:
            raise TargetApiError(f"GET {path} failed: 404")
        return response

    async def get_agent(self) -> dict:
        path = f"/agents/{self.target.agent_id}"
        return _json(await self._must(path, data_type="agent_record"), f"GET {path}")

    async def register_web_call(self) -> str:
        response = await self._request(
            "POST",
            "/calls/web",
            data_type="call_registration",
            json={"agent_id": self.target.agent_id},
            retry_connect_only=True,
        )
        if response is None:
            raise TargetApiError("POST /calls/web failed: 404")
        try:
            return _check_call_id(response.json()["call_id"])
        except (ValueError, KeyError, TypeError):
            raise TargetApiError("POST /calls/web failed: no call_id") from None

    async def get_call(self, call_id: str) -> dict:
        path = f"/calls/{_check_call_id(call_id)}"
        return _json(await self._must(path, data_type="call_record"), f"GET {path}")

    async def require_call(self, call_id: str) -> dict:
        try:
            return await self.get_call(call_id)
        except TargetApiError as exc:
            if str(exc).endswith(": 404"):
                raise TargetApiError(
                    f"Call {call_id} not found on {self.target.target_id}; "
                    "use a call made in that stack's dashboard"
                ) from None
            raise

    async def get_transcript(self, call_id: str) -> str | None:
        response = await self._request(
            "GET",
            f"/calls/{_check_call_id(call_id)}/transcript",
            data_type="transcript",
        )
        return None if response is None else response.text

    async def get_metrics(self, call_id: str) -> dict | None:
        path = f"/calls/{_check_call_id(call_id)}/metrics"
        response = await self._request("GET", path, data_type="metrics")
        return None if response is None else _json(response, f"GET {path}")

    async def get_recording(self, call_id: str) -> bytes | None:
        response = await self._request(
            "GET", f"/calls/{_check_call_id(call_id)}/recording", data_type="recording"
        )
        return None if response is None else response.content

    def _check_agent(self, agent: dict) -> None:
        """S1-R1: only a websocket agent of the target's org with the target's agent_id may be called."""
        category = agent.get("agent_category")
        if category != "websocket":
            raise TargetRefusedError(f"Agent category is {category!r}, not 'websocket'")
        if agent.get("org_id") != self.target.org_id:
            raise TargetRefusedError("Agent belongs to a different org than the target")
        if agent.get("agent_id") != self.target.agent_id:
            raise TargetRefusedError("Agent id does not match the target")
