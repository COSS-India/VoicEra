"""Target helper tools: check CALL_ID on target before registering a web call."""

from __future__ import annotations

import httpx
import pytest

from apps.evals.common.target_client import TargetApiError, TargetClient
from apps.evals.tests.common.test_target_client import (
    CALL_ID,
    TARGET,
    FakeBackend,
    FakeStore,
    make_config,
)
from apps.evals.tools import target_local, target_staging

pytestmark = pytest.mark.asyncio

UNKNOWN_CALL_ID = "11111111-1111-1111-1111-111111111111"
NEW_CALL_ID = "22222222-2222-2222-2222-222222222222"


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


async def make_client() -> tuple[TargetClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        p = request.url.path
        if request.method == "GET" and p == f"/api/v1/agents/{TARGET.agent_id}":
            return httpx.Response(
                200,
                json={
                    "agent_id": TARGET.agent_id,
                    "agent_category": "websocket",
                    "org_id": TARGET.org_id,
                },
            )
        if request.method == "POST" and p == "/api/v1/calls/web":
            return httpx.Response(201, json={"call_id": NEW_CALL_ID})
        if request.method == "GET" and p in (
            f"/api/v1/calls/{CALL_ID}",
            f"/api/v1/calls/{NEW_CALL_ID}",
        ):
            return httpx.Response(
                200, json={"call_id": p.rsplit("/", 1)[-1], "status": "completed"}
            )
        if request.method == "GET" and p == f"/api/v1/calls/{CALL_ID}/transcript":
            return httpx.Response(200, text="hello")
        if request.method == "GET" and p == f"/api/v1/calls/{CALL_ID}/metrics":
            return httpx.Response(200, json={"turns": 1})
        if request.method == "GET" and p == f"/api/v1/calls/{CALL_ID}/recording":
            return httpx.Response(200, content=b"RIFF")
        return httpx.Response(404)

    client = await TargetClient.open(
        TARGET.target_id,
        make_config(),
        store=FakeStore(),
        backend=FakeBackend(),
        transport=httpx.MockTransport(handler),
    )
    return client, requests


@pytest.mark.parametrize("tool", [target_local, target_staging])
async def test_unknown_call_stops_before_web_call(tool) -> None:
    client, requests = await make_client()
    async with client:
        with pytest.raises(TargetApiError, match="not found on"):
            await tool.exercise(client, UNKNOWN_CALL_ID)
    assert all(
        not (r.method == "POST" and r.url.path == "/api/v1/calls/web") for r in requests
    )


@pytest.mark.parametrize("tool", [target_local, target_staging])
async def test_malformed_call_id_makes_no_request(tool) -> None:
    client, requests = await make_client()
    async with client:
        with pytest.raises(ValueError):
            await tool.exercise(client, "../x")
    assert [r.url.path for r in requests] == [f"/api/v1/agents/{TARGET.agent_id}"]


@pytest.mark.parametrize("tool", [target_local, target_staging])
async def test_known_call_checked_first_then_web_call(
    tool, capsys: pytest.CaptureFixture[str]
) -> None:
    client, requests = await make_client()
    async with client:
        await tool.exercise(client, CALL_ID)
    assert (requests[1].method, requests[1].url.path) == (
        "GET",
        f"/api/v1/calls/{CALL_ID}",
    )
    assert any(
        r.method == "POST" and r.url.path == "/api/v1/calls/web" for r in requests[2:]
    )
    assert "3b. call found" in capsys.readouterr().out


@pytest.mark.parametrize("tool", [target_local, target_staging])
async def test_no_call_id_still_registers_web_call(tool) -> None:
    client, requests = await make_client()
    async with client:
        await tool.exercise(client, None)
    assert any(
        r.method == "POST" and r.url.path == "/api/v1/calls/web" for r in requests
    )
    assert not any(r.url.path == f"/api/v1/calls/{CALL_ID}" for r in requests)
