"""xlogix media session: check who is calling, register the call, run the agent.

Runtime collaborators are injected, as for VI, so this package does not import
``apps.runtime``.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from loguru import logger
from starlette.websockets import WebSocket, WebSocketDisconnect

START_TIMEOUT_SECS = 15.0
MAX_CLOCK_SKEW_SECS = 300

CALL_ID_HEADER = "x-xlogix-call-id"
TIMESTAMP_HEADER = "x-xlogix-timestamp"
SIGNATURE_HEADER = "x-xlogix-signature"


@dataclass(frozen=True)
class XlogixStreamDeps:
    """Runtime-injected collaborators."""

    get_agent: Callable[[str, str], Awaitable[dict[str, Any]]]
    get_provider_auth: Callable[[str, str], Awaitable[dict[str, Any]]]
    create_inbound_call: Callable[..., Awaitable[dict[str, Any]]]
    run_bot: Callable[..., Awaitable[None]]
    telephony_provider: Callable[[dict[str, Any]], str]
    backend_error_type: type[Exception]


def sign(auth_token: str, timestamp: str, call_id: str) -> str:
    """HMAC-SHA256 of ``<timestamp>.<call id>``; the key is the token's SHA-256 in hex."""
    key = hashlib.sha256(auth_token.encode()).hexdigest()
    return hmac.new(key.encode(), f"{timestamp}.{call_id}".encode(), hashlib.sha256).hexdigest()


def signed_call_id(headers: Mapping[str, str]) -> str | None:
    """The call id, if every signature header is there and the timestamp is recent."""
    call_id = headers.get(CALL_ID_HEADER, "")
    timestamp = headers.get(TIMESTAMP_HEADER, "")
    if not call_id or not headers.get(SIGNATURE_HEADER):
        return None
    if not (timestamp.isascii() and timestamp.isdecimal() and len(timestamp) <= 12):
        return None
    if abs(time.time() - int(timestamp)) > MAX_CLOCK_SKEW_SECS:
        return None
    return call_id


def signature_matches(headers: Mapping[str, str], auth_token: str) -> bool:
    if not auth_token:
        return False
    expected = sign(auth_token, headers[TIMESTAMP_HEADER], headers[CALL_ID_HEADER])
    return hmac.compare_digest(expected.encode(), headers[SIGNATURE_HEADER].encode())


async def _authenticate(
    websocket: WebSocket, deps: XlogixStreamDeps, org_id: str
) -> str | None:
    call_id = signed_call_id(websocket.headers)
    if call_id is None:
        return None
    try:
        auth = await deps.get_provider_auth("xlogix", org_id)
    except deps.backend_error_type as exc:
        logger.warning("xlogix credentials not available org_id={}: {}", org_id, exc)
        return None
    token = str(auth.get("auth_token") or "").strip()
    return call_id if signature_matches(websocket.headers, token) else None


async def _load_agent(
    deps: XlogixStreamDeps, org_id: str, agent_id: str
) -> dict[str, Any] | None:
    try:
        agent = await deps.get_agent(agent_id, org_id)
        provider = deps.telephony_provider(agent)
    except (deps.backend_error_type, ValueError) as exc:
        logger.error("xlogix call for agent_id={} cannot be answered: {}", agent_id, exc)
        return None
    if provider != "xlogix":
        logger.error("xlogix call for agent_id={}, which uses {}", agent_id, provider)
        return None
    return agent


async def _read_start(websocket: WebSocket, call_id: str) -> dict[str, Any]:
    raw = await asyncio.wait_for(websocket.receive_text(), timeout=START_TIMEOUT_SECS)
    start = json.loads(raw)
    if not isinstance(start, dict) or start.get("type") != "start":
        raise ValueError("the first message is not a start message")
    if start.get("call_id") != call_id:
        raise ValueError("the start message is for another call")
    return start


async def run_xlogix_stream_session(
    websocket: WebSocket, deps: XlogixStreamDeps, *, org_id: str, agent_id: str
) -> None:
    """Answer one xlogix call. Closing before ``accept`` refuses the handshake with 403."""
    call_sid = await _authenticate(websocket, deps, org_id)
    if call_sid is None:
        logger.warning("xlogix stream refused: no valid signature org_id={}", org_id)
        await websocket.close(code=1008)
        return
    agent = await _load_agent(deps, org_id, agent_id)
    if agent is None:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    try:
        start = await _read_start(websocket, call_sid)
    except WebSocketDisconnect:
        logger.info("xlogix caller left before the call started: call_sid={}", call_sid)
        return
    except (asyncio.TimeoutError, ValueError, KeyError) as exc:
        # KeyError: starlette's receive_text() on a binary message
        logger.error("xlogix stream did not start: call_sid={} {!r}", call_sid, exc)
        await websocket.close(code=1008, reason="No valid start message")
        return

    # /answer registered this call already; the same xlogix call id returns that CallLog.
    call_id: str | None = None
    try:
        created = await deps.create_inbound_call(
            org_id,
            agent_id,
            provider_call_sid=call_sid,
            from_number=str(start.get("caller") or "unknown"),
            to_number=str(start.get("destination") or "unknown"),
        )
        call_id = str(created.get("call_id") or "") or None
    except deps.backend_error_type as exc:
        logger.warning("xlogix create_inbound_call failed: {}", exc)

    logger.info("xlogix call started: agent={} call_sid={} call_id={}", agent_id, call_sid, call_id)
    try:
        await deps.run_bot(
            websocket,
            org_id=org_id,
            provider="xlogix",
            stream_sid=call_sid,
            call_sid=call_sid,
            call_id=call_id,
            agent=agent,
        )
    except WebSocketDisconnect:
        pass
    logger.info("xlogix call ended: agent={} call_sid={}", agent_id, call_sid)
