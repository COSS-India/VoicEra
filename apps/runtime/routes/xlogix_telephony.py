"""Thin xlogix WebSocket media route.

Session logic lives in ``apps.telephony.providers.xlogix.stream_session``.
"""

from __future__ import annotations

from fastapi import APIRouter, WebSocket

from apps.runtime.services.agent_routing import telephony_provider
from apps.runtime.services.backend import BackendError, backend_client
from apps.runtime.services.pipecat.runners import run_telephony_bot
from apps.telephony.providers.xlogix.stream_session import (
    XlogixStreamDeps,
    run_xlogix_stream_session,
)

router = APIRouter(tags=["xlogix-telephony"])


def _deps() -> XlogixStreamDeps:
    return XlogixStreamDeps(
        get_agent=backend_client.get_agent,
        get_provider_auth=backend_client.get_provider_auth,
        create_inbound_call=backend_client.create_inbound_call,
        run_bot=run_telephony_bot,
        telephony_provider=telephony_provider,
        backend_error_type=BackendError,
    )


@router.websocket("/xlogix/stream/{org_id}/{agent_id}")
async def xlogix_stream_websocket(websocket: WebSocket, org_id: str, agent_id: str) -> None:
    """Signed media stream of one xlogix call."""
    await run_xlogix_stream_session(websocket, _deps(), org_id=org_id, agent_id=agent_id)
