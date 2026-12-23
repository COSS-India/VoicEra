"""Pick the agent and call for the hands-on tools, so nobody has to look up an ID."""

from __future__ import annotations

import httpx


class NoWebsocketAgent(ValueError):
    """No usable websocket agent in the org."""


def pick_websocket_agent(agents: list[dict], prefer: str | None = None) -> dict:
    """`prefer` (an agent ID) wins; otherwise the first websocket agent.

    GET /agents lists newest first, so the first websocket agent is the newest.
    """
    ws = [a for a in agents if a.get("agent_category") == "websocket"]
    if prefer:
        for agent in ws:
            if agent.get("agent_id") == prefer:
                return agent
        raise NoWebsocketAgent(f"Agent {prefer} is not a websocket agent in this org")
    if not ws:
        raise NoWebsocketAgent(
            "No websocket agent in this org; create one in the dashboard first."
        )
    return ws[0]


def pick_call(calls: list[dict]) -> str | None:
    """ID of the first completed call (the API lists newest first), or None."""
    for call in calls:
        if call.get("status") == "completed":
            return call["call_id"]
    return None


async def _json(api: httpx.AsyncClient, path: str, **params) -> object:
    r = await api.get(path, params=params or None)
    r.raise_for_status()
    return r.json()


async def resolve_agent_and_call(
    api: httpx.AsyncClient, org_id: str, call_id: str | None, agent_id: str | None
) -> tuple[str, str | None]:
    """Work out (agent_id, call_id) from whatever the user gave, possibly nothing.

    `api` is logged in to the target, base URL ending in /api/v1.
    Agent: explicit AGENT_ID, else the agent of CALL_ID if it still exists,
    else the newest websocket agent. Call: CALL_ID, else the agent's latest
    completed call, else None.
    """
    if call_id:
        from apps.evals.common.target_client import _check_call_id

        _check_call_id(call_id)
    agents = await _json(api, "/agents")
    if agent_id:
        agent_id = pick_websocket_agent(agents, prefer=agent_id)["agent_id"]
    else:
        if call_id:
            call_agent = (await _json(api, f"/calls/{call_id}")).get("agent_id")
            if call_agent and (await api.get(f"/agents/{call_agent}")).status_code == 200:
                agent_id = call_agent
        agent_id = agent_id or pick_websocket_agent(agents)["agent_id"]
    if call_id is None:
        listing = await _json(
            api, f"/calls/org/{org_id}", agent_id=agent_id, status="completed", limit=10
        )
        call_id = pick_call(listing["calls"])
    return agent_id, call_id


class TokenAlreadyStored(Exception):
    """`voicera_target.<target_id>` is already saved in this org; storing would overwrite it."""


async def store_target_token(
    api: httpx.AsyncClient, token: str, target_id: str
) -> None:
    """Save `token` as provider auth `voicera_target.<target_id>`; remove it again if anything fails.

    `api` is logged in to the eval instance, base URL ending in /api/v1.
    """
    from apps.evals.common.target_client import token_ref_for

    name = token_ref_for(target_id)
    check = await api.get(f"/auth/{name}")
    print(f"1a. existing {name} ->", check.status_code)
    if check.status_code == 200:
        raise TokenAlreadyStored(
            f"{name} is already saved in this org; these tools would overwrite it. "
            "Remove it in the dashboard or use another org."
        )
    if check.status_code != 404:
        check.raise_for_status()
    try:
        r = await api.post("/auth", json={"provider": name, "auth": {"token": token}})
        print(f"1. store {name} ->", r.status_code)
        r.raise_for_status()
    except BaseException:
        try:
            await api.delete(f"/auth/{name}")
        except httpx.HTTPError:
            pass
        raise
