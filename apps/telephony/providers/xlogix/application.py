"""xlogix number routing.

xlogix has no carrier application: a number is routed straight to the agent's
WebSocket. The application methods are stubs, as for VI and Go To Market.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional
from urllib.parse import parse_qs, quote, urlsplit

from apps.telephony.base import fail, success

from .api import XlogixApiError

if TYPE_CHECKING:
    from apps.telephony.providers.xlogix.client import XlogixClient

XLOGIX_STUB_APP_ID = "xlogix-app"


def answer_url_to_stream(answer_url: str) -> str:
    """Rewrite ``https://host/answer?org_id=..&agent_id=..`` to the agent's stream WSS."""
    parts = urlsplit(answer_url)
    query = parse_qs(parts.query)
    org_id = (query.get("org_id") or [""])[0]
    agent_id = (query.get("agent_id") or [""])[0]
    if not parts.netloc or not org_id or not agent_id:
        return ""
    scheme = "ws" if parts.scheme in ("http", "ws") else "wss"
    prefix = parts.path.rstrip("/").removesuffix("/answer")
    return (
        f"{scheme}://{parts.netloc}{prefix}/xlogix/stream/"
        f"{quote(org_id, safe='')}/{quote(agent_id, safe='')}"
    )


async def create_application(
    client: "XlogixClient", app_name: str, answer_url: str
) -> Dict[str, Any]:
    del client, app_name
    stream_url = answer_url_to_stream(answer_url)
    if not stream_url:
        return fail("xlogix needs an answer URL with org_id and agent_id")
    return success(
        "xlogix application stub created",
        app_id=XLOGIX_STUB_APP_ID,
        answer_url=stream_url,
        hangup_url="",
    )


async def delete_application(client: "XlogixClient", application_id: str) -> Dict[str, Any]:
    del client, application_id
    return success("xlogix application delete is a no-op")


async def update_application_name(
    client: "XlogixClient", application_id: str, app_name: str
) -> Dict[str, Any]:
    del client, application_id, app_name
    return success("xlogix application rename is a no-op")


async def link_number(
    client: "XlogixClient",
    phone_number: str,
    application_id: str,
    *,
    stream_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Send the number's calls to the agent's WebSocket."""
    del application_id
    if not stream_url:
        return fail("xlogix attach requires agent telephony.answer_url (WSS)")
    try:
        await client.request(
            "PUT", "numbers", phone_number, "route", json={"stream_url": stream_url}
        )
    except XlogixApiError as exc:
        return fail(exc.message, phone_number=phone_number)
    return success("xlogix number routed to the agent", phone_number=phone_number)


async def unlink_number(client: "XlogixClient", phone_number: str) -> Dict[str, Any]:
    try:
        await client.request("DELETE", "numbers", phone_number, "route")
    except XlogixApiError as exc:
        if exc.status_code != 404:  # 404: the number is gone, so nothing is routed
            return fail(exc.message, phone_number=phone_number)
    return success("xlogix number route removed", phone_number=phone_number)


async def list_numbers(client: "XlogixClient") -> Dict[str, Any]:
    try:
        rows = await client.request("GET", "numbers")
    except XlogixApiError as exc:
        return fail(exc.message)
    return success("xlogix numbers", numbers=[row["number"] for row in rows])


async def initiate_call(client: "XlogixClient") -> Dict[str, Any]:
    del client
    return fail("xlogix outbound calls are not supported yet")
