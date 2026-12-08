"""Agent WebSocket endpoint — telephony and browser media streams."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from loguru import logger

from apps.runtime.services.agent_routing import (
    AgentRoutingError,
    agent_category,
    platform_call_provider,
    telephony_provider,
)
from apps.runtime.services.backend import BackendError, backend_client
from apps.runtime.services.pipecat.audio import resolve_custom_variables
from apps.runtime.services.pipecat.runners import run_telephony_bot, run_websocket_bot
from apps.runtime.services.platform_fallback import play_fallback_and_hangup
from apps.telephony import parse_stream_start, resolve_provider_call_sid
from apps.telephony.providers.go2market.stream_protocol import resolve_stream_sid
from apps.telephony.stream_session import recv_media_stream_start

router = APIRouter()

# API call-admission refusals (rate limit / limiter unavailable). Unlike other
# registration failures, running the call anyway would bypass the limit.
_ADMISSION_DENIED = frozenset({429, 503})


async def _close_if_denied(websocket: WebSocket, exc: BackendError) -> bool:
    if exc.status_code not in _ADMISSION_DENIED:
        return False
    logger.warning("Call admission denied — closing: {}", exc)
    await websocket.close(code=1013, reason="Call limit reached")
    return True


async def _prefetch_call_log(call_id: str | None, org_id: str) -> dict[str, Any] | None:
    if not call_id:
        return None
    try:
        return await backend_client.get_call(call_id, org_id)
    except BackendError:
        return None


def _platform_log(call_log: dict[str, Any] | None, agent_id: str) -> dict[str, Any] | None:
    """The CallLog if it is a live sandbox platform call for this agent."""
    if (
        platform_call_provider(call_log)
        and str((call_log or {}).get("agent_id") or "") == agent_id
        and not (call_log or {}).get("end_time_utc")
    ):
        return call_log
    return None


async def _mark_platform_in_progress(
    call_log: dict[str, Any] | None, call_id: str | None, org_id: str
) -> None:
    if not call_id or not (call_log or {}).get("platform_telephony"):
        return
    try:
        await backend_client.update_call(call_id, org_id, {"status": "in_progress"})
    except BackendError as exc:
        logger.warning("Platform call in_progress failed call_id={}: {}", call_id, exc)


@router.websocket("/agent/{org_id}/{agent_id}")
async def agent_websocket(websocket: WebSocket, org_id: str, agent_id: str) -> None:
    """Accept telephony or browser media stream and run the Pipecat pipeline."""
    await websocket.accept()
    call_id = (websocket.query_params.get("call_id") or "").strip() or None
    logger.info(
        "WebSocket accepted org_id={} agent_id={} call_id={}",
        org_id,
        agent_id,
        call_id or "n/a",
    )

    call_sid: str | None = None
    stream_sid: str | None = None

    try:
        agent = await backend_client.get_agent(agent_id, org_id)
        category = agent_category(agent)
        logger.info(
            "Loaded agent name={!r} category={} telephony={}",
            agent.get("name"),
            category,
            (agent.get("telephony") or {}).get("provider"),
        )

        prefetched = (
            await _prefetch_call_log(call_id, org_id) if category == "websocket" else None
        )
        platform_log = _platform_log(prefetched, agent_id)

        if category == "websocket" and platform_log is None:
            call_log: dict[str, Any] | None = None
            if call_id:
                try:
                    call_log = prefetched or await backend_client.get_call(
                        call_id, org_id
                    )
                    if str(call_log.get("call_type") or "") != "web":
                        logger.warning(
                            "Ignoring call_id={} — expected call_type=web, got {}",
                            call_id,
                            call_log.get("call_type"),
                        )
                        call_id = None
                        call_log = None
                    elif str(call_log.get("agent_id") or "") != agent_id:
                        logger.warning(
                            "Ignoring call_id={} — agent_id mismatch",
                            call_id,
                        )
                        call_id = None
                        call_log = None
                    elif call_log.get("end_time_utc"):
                        # An ended call's slot is released; reusing its id
                        # would run a new call without admission.
                        logger.warning("Ignoring call_id={} — call already ended", call_id)
                        call_id = None
                        call_log = None
                except BackendError as exc:
                    logger.warning(
                        "Failed to load web call log call_id={} org_id={}: {}",
                        call_id,
                        org_id,
                        exc,
                    )
                    call_id = None
                    call_log = None

            if not call_id:
                try:
                    result = await backend_client.create_web_call(org_id, agent_id)
                    call_id = str(result.get("call_id") or "") or None
                    logger.info("Registered web call call_id={}", call_id)
                    if call_id:
                        try:
                            call_log = await backend_client.get_call(call_id, org_id)
                        except BackendError as exc:
                            logger.warning(
                                "Failed to load new web call log call_id={}: {}",
                                call_id,
                                exc,
                            )
                except BackendError as exc:
                    if await _close_if_denied(websocket, exc):
                        return
                    logger.warning(
                        "Web call registration failed org_id={} agent_id={}: {}",
                        org_id,
                        agent_id,
                        exc,
                    )

            if call_id:
                # Confirms the call's pending concurrency slot now that the
                # browser has actually connected (see call_admission.py).
                try:
                    await backend_client.update_call(
                        call_id, org_id, {"status": "in_progress"}
                    )
                except BackendError as exc:
                    logger.warning(
                        "Web call slot confirm failed call_id={}: {}", call_id, exc
                    )

            custom_variables = resolve_custom_variables(agent, call_log)
            await run_websocket_bot(
                websocket,
                org_id=org_id,
                agent=agent,
                call_id=call_id,
                custom_variables=custom_variables,
            )
            return

        provider = platform_call_provider(platform_log) or telephony_provider(agent)

        try:
            data = await recv_media_stream_start(websocket)
        except ValueError as exc:
            logger.warning("Media stream start failed: {}", exc)
            await websocket.close(code=1008, reason=str(exc)[:120])
            return

        start_info = data.get("start") or {}
        if not isinstance(start_info, dict):
            start_info = {}
        stream_meta = parse_stream_start(start_info)
        call_sid = (
            resolve_provider_call_sid(data)
            or stream_meta.get("provider_call_sid")
            or start_info.get("callSid")
            or start_info.get("callId")
            or start_info.get("call_uuid")
            or call_id
            or "unknown"
        )
        stream_sid = resolve_stream_sid(data) or ""
        # Go2Market often omits streamSid and sends only the call id. That id
        # is already the provider call id; echo it on outbound media.
        if (
            not stream_sid
            and call_sid
            and str(call_sid).strip().lower() != "unknown"
        ):
            stream_sid = str(call_sid).strip()
        # Explicit caller/callee dump — confirms whether the carrier populates
        # from/to on inbound (docs say yes; we currently store "unknown").
        caller_from = (
            start_info.get("from")
            or data.get("from")
            or start_info.get("From")
            or data.get("From")
        )
        callee_to = (
            start_info.get("to")
            or data.get("to")
            or start_info.get("To")
            or data.get("To")
        )
        logger.info(
            "Call start provider={} call_sid={} stream_sid={} from={!r} to={!r} "
            "direction={!r} start_keys={} top_keys={}",
            provider,
            call_sid,
            stream_sid,
            caller_from,
            callee_to,
            start_info.get("direction") or data.get("direction"),
            sorted(start_info.keys()),
            sorted(data.keys()),
        )

        if not call_id and call_sid and call_sid != "unknown":
            try:
                result = await backend_client.create_inbound_call(
                    org_id,
                    agent_id,
                    provider_call_sid=str(call_sid),
                    from_number=str(caller_from or "").strip() or "unknown",
                    to_number=str(callee_to or "").strip() or "unknown",
                )
                call_id = str(result.get("call_id") or "") or None
                logger.info(
                    "Registered inbound call from WebSocket call_id={} provider_call_sid={}",
                    call_id,
                    call_sid,
                )
            except BackendError as exc:
                if await _close_if_denied(websocket, exc):
                    return
                logger.warning(
                    "WebSocket inbound registration failed org_id={} call_sid={}: {}",
                    org_id,
                    call_sid,
                    exc,
                )

        call_log = platform_log
        if call_id and call_log is None:
            try:
                call_log = await backend_client.get_call(call_id, org_id)
                logger.info(
                    "Call context call_id={} call_type={} custom_variables={}",
                    call_id,
                    call_log.get("call_type"),
                    call_log.get("custom_variables"),
                )
            except BackendError as exc:
                logger.warning(
                    "Failed to load call log call_id={} org_id={}: {}",
                    call_id,
                    org_id,
                    exc,
                )

        custom_variables = resolve_custom_variables(agent, call_log)
        await _mark_platform_in_progress(call_log, call_id, org_id)

        platform_call = bool((call_log or {}).get("platform_telephony"))
        try:
            await run_telephony_bot(
                websocket,
                org_id=org_id,
                provider=provider,
                stream_sid=str(stream_sid),
                call_sid=str(call_sid),
                call_id=call_id,
                agent=agent,
                custom_variables=custom_variables,
                platform_call=platform_call,
            )
        except WebSocketDisconnect:
            raise
        except Exception:
            # The caller would otherwise sit in silence until the cap.
            if platform_call:
                await play_fallback_and_hangup(org_id, provider, str(call_sid))
            raise
    except AgentRoutingError as exc:
        logger.warning("Agent routing error agent_id={}: {}", agent_id, exc)
        try:
            await websocket.close(code=1008, reason=str(exc)[:120])
        except Exception:
            pass
    except BackendError as exc:
        logger.error("Backend error for agent {}: {}", agent_id, exc)
        try:
            await websocket.close(code=1011, reason=str(exc)[:120])
        except Exception:
            pass
    except WebSocketDisconnect:
        logger.info(
            "WebSocket disconnected agent_id={} call_sid={}",
            agent_id,
            call_sid,
        )
    except Exception:
        logger.exception(
            "WebSocket pipeline failed agent_id={} call_sid={}",
            agent_id,
            call_sid,
        )
        try:
            await websocket.close(code=1011, reason="Pipeline error")
        except Exception:
            pass
    finally:
        logger.info(
            "WebSocket closed agent_id={} call_sid={}",
            agent_id,
            call_sid,
        )
