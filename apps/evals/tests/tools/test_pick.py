"""Agent and call auto-pick for the hands-on tools: no AGENT_ID or CALL_ID needed."""

from __future__ import annotations

import pytest

from apps.evals.tools._pick import NoWebsocketAgent, pick_call, pick_websocket_agent

WS1 = {"agent_id": "a1", "agent_category": "websocket", "name": "Newest"}
WS2 = {"agent_id": "a2", "agent_category": "websocket", "name": "Older"}
TEL = {"agent_id": "t1", "agent_category": "telephony", "name": "Phone"}


def test_picks_first_websocket_agent_api_lists_newest_first() -> None:
    assert pick_websocket_agent([TEL, WS1, WS2]) is WS1


def test_ignores_non_websocket_agents() -> None:
    assert pick_websocket_agent([TEL, WS2]) is WS2


def test_no_websocket_agent_gives_clear_error() -> None:
    with pytest.raises(NoWebsocketAgent, match="No websocket agent"):
        pick_websocket_agent([TEL])
    with pytest.raises(NoWebsocketAgent):
        pick_websocket_agent([])


def test_explicit_agent_id_wins() -> None:
    assert pick_websocket_agent([WS1, WS2], prefer="a2") is WS2


def test_explicit_agent_id_must_be_websocket() -> None:
    with pytest.raises(NoWebsocketAgent, match="t1"):
        pick_websocket_agent([WS1, TEL], prefer="t1")


def test_explicit_agent_id_unknown_is_an_error_not_a_silent_fallback() -> None:
    with pytest.raises(NoWebsocketAgent, match="zzz"):
        pick_websocket_agent([WS1], prefer="zzz")


def test_prefer_empty_string_means_no_preference() -> None:
    assert pick_websocket_agent([WS1, WS2], prefer="") is WS1


def test_pick_call_first_completed() -> None:
    calls = [
        {"call_id": "c1", "status": "in_progress"},
        {"call_id": "c2", "status": "completed"},
        {"call_id": "c3", "status": "completed"},
    ]
    assert pick_call(calls) == "c2"


def test_pick_call_none_when_nothing_completed() -> None:
    assert pick_call([{"call_id": "c1", "status": "in_progress"}]) is None
    assert pick_call([]) is None


# --- resolve_agent_and_call: the HTTP part both scripts share ---------------

import httpx  # noqa: E402

from apps.evals.tools._pick import resolve_agent_and_call  # noqa: E402

pytestmark_async = pytest.mark.asyncio
ORG = "org1"
CID = "33333333-3333-3333-3333-333333333333"


def api_client(agents, calls=None, call_agent="a2", missing_agent=False):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        seen.append(p + ("?" + request.url.query.decode() if request.url.query else ""))
        if p == "/api/v1/agents":
            return httpx.Response(200, json=agents)
        if p.startswith("/api/v1/agents/"):
            if missing_agent:
                return httpx.Response(404)
            return httpx.Response(200, json={"agent_id": p.rsplit("/", 1)[-1]})
        if p == f"/api/v1/calls/org/{ORG}":
            return httpx.Response(200, json={"calls": calls or []})
        if p.startswith("/api/v1/calls/"):
            return httpx.Response(200, json={"agent_id": call_agent})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        base_url="http://x/api/v1", transport=httpx.MockTransport(handler)
    )
    return client, seen


@pytest.mark.asyncio
async def test_resolve_nothing_given_picks_agent_and_latest_call() -> None:
    api, seen = api_client([TEL, WS1], calls=[{"call_id": "c9", "status": "completed"}])
    async with api:
        assert await resolve_agent_and_call(api, ORG, None, None) == ("a1", "c9")
    assert any("agent_id=a1" in s and "status=completed" in s for s in seen)


@pytest.mark.asyncio
async def test_resolve_no_completed_call_gives_none() -> None:
    api, _ = api_client([WS1], calls=[])
    async with api:
        assert await resolve_agent_and_call(api, ORG, None, None) == ("a1", None)


@pytest.mark.asyncio
async def test_resolve_call_id_gives_its_agent() -> None:
    api, _ = api_client([WS1, WS2], call_agent="a2")
    async with api:
        assert await resolve_agent_and_call(api, ORG, CID, None) == ("a2", CID)


@pytest.mark.asyncio
async def test_resolve_stale_call_agent_falls_back_to_newest_websocket() -> None:
    api, _ = api_client([WS1], call_agent="gone", missing_agent=True)
    async with api:
        assert await resolve_agent_and_call(api, ORG, CID, None) == ("a1", CID)


@pytest.mark.asyncio
async def test_resolve_explicit_agent_wins_over_call_agent() -> None:
    api, _ = api_client([WS1, WS2], call_agent="a1")
    async with api:
        assert await resolve_agent_and_call(api, ORG, CID, "a2") == ("a2", CID)


@pytest.mark.asyncio
async def test_resolve_no_websocket_agent_raises() -> None:
    api, _ = api_client([TEL])
    async with api:
        with pytest.raises(NoWebsocketAgent):
            await resolve_agent_and_call(api, ORG, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["../x", "abc", "a/b", "c1"])
async def test_resolve_rejects_non_uuid_call_id_before_any_request(bad) -> None:
    api, seen = api_client([WS1])
    async with api:
        with pytest.raises(ValueError, match="UUID"):
            await resolve_agent_and_call(api, ORG, bad, None)
    assert seen == []


# --- store_target_token: the stored token must never be left behind ---------

import json

from apps.evals.tools._pick import TokenAlreadyStored, store_target_token  # noqa: E402


def token_api(target_id="staging", existing=False, post_error=None):
    seen: list[tuple[str, str]] = []
    bodies: list[dict] = []
    name = f"voicera_target.{target_id}"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path == f"/api/v1/auth/{name}":
            if request.method == "GET":
                return httpx.Response(200 if existing else 404)
            return httpx.Response(204)
        if request.method == "POST" and request.url.path == "/api/v1/auth":
            bodies.append(json.loads(request.content))
            if post_error:
                raise post_error
            return httpx.Response(201)
        return httpx.Response(404)

    return (
        httpx.AsyncClient(
            base_url="http://x/api/v1", transport=httpx.MockTransport(handler)
        ),
        seen,
        bodies,
    )


@pytest.mark.asyncio
async def test_store_token_posts_when_none_exists() -> None:
    api, seen, bodies = token_api("staging")
    async with api:
        await store_target_token(api, "tok", "staging")
    assert ("GET", "/api/v1/auth/voicera_target.staging") in seen
    assert ("POST", "/api/v1/auth") in seen
    assert bodies == [{"provider": "voicera_target.staging", "auth": {"token": "tok"}}]
    assert ("DELETE", "/api/v1/auth/voicera_target.staging") not in seen


@pytest.mark.asyncio
async def test_store_token_refuses_to_overwrite() -> None:
    api, seen, _ = token_api("staging", existing=True)
    async with api:
        with pytest.raises(TokenAlreadyStored, match=r"voicera_target\.staging"):
            await store_target_token(api, "tok", "staging")
    assert ("POST", "/api/v1/auth") not in seen


@pytest.mark.asyncio
async def test_store_token_removed_if_the_post_times_out() -> None:
    api, seen, _ = token_api("staging", post_error=httpx.ReadTimeout("slow"))
    async with api:
        with pytest.raises(httpx.ReadTimeout):
            await store_target_token(api, "tok", "staging")
    assert ("DELETE", "/api/v1/auth/voicera_target.staging") in seen


@pytest.mark.asyncio
async def test_store_token_for_target_a_does_not_touch_target_b() -> None:
    seen: list[tuple[str, str, str | None]] = []
    responses = {
        ("GET", "/api/v1/auth/voicera_target.b"): 200,
        ("GET", "/api/v1/auth/voicera_target.a"): 404,
        ("DELETE", "/api/v1/auth/voicera_target.a"): 204,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        provider = (
            json.loads(request.content).get("provider") if request.content else None
        )
        seen.append((request.method, request.url.path, provider))
        if request.method == "POST":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(responses.get((request.method, request.url.path), 404))

    api = httpx.AsyncClient(
        base_url="http://x/api/v1", transport=httpx.MockTransport(handler)
    )
    async with api:
        with pytest.raises(httpx.ReadTimeout):
            await store_target_token(api, "tok", "a")
    assert seen == [
        ("GET", "/api/v1/auth/voicera_target.a", None),
        ("POST", "/api/v1/auth", "voicera_target.a"),
        ("DELETE", "/api/v1/auth/voicera_target.a", None),
    ]
    assert all("voicera_target.b" not in str(item) for item in seen)


@pytest.mark.asyncio
async def test_store_token_failed_cleanup_does_not_hide_the_real_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404)
        if request.method == "DELETE":
            raise httpx.ConnectError("down")
        raise httpx.ReadTimeout("slow")

    api = httpx.AsyncClient(
        base_url="http://x/api/v1", transport=httpx.MockTransport(handler)
    )
    async with api:
        with pytest.raises(httpx.ReadTimeout):
            await store_target_token(api, "tok", "staging")


@pytest.mark.asyncio
async def test_store_token_unexpected_check_status_stops_before_post() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        return httpx.Response(500)

    api = httpx.AsyncClient(
        base_url="http://x/api/v1", transport=httpx.MockTransport(handler)
    )
    async with api:
        with pytest.raises(httpx.HTTPStatusError):
            await store_target_token(api, "tok", "staging")
    assert seen == ["GET"]
