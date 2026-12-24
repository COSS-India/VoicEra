"""xlogix provider: partner API client, frame serializer and signed media session."""

from __future__ import annotations

import base64
import json
import time
from typing import Any
from xml.etree import ElementTree

import httpx
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from pipecat.frames.frames import (
    EndFrame,
    InputAudioRawFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
)
from starlette.websockets import WebSocketDisconnect

from apps.telephony.providers.xlogix import XlogixApiError, XlogixClient, XlogixDistributor
from apps.telephony.providers.xlogix import api as api_mod
from apps.telephony.providers.xlogix.config import XlogixConfig
from apps.telephony.providers.xlogix.serializers import XlogixFrameSerializer
from apps.telephony.providers.xlogix.stream_session import (
    XlogixStreamDeps,
    run_xlogix_stream_session,
    sign,
)
from apps.telephony.providers.xlogix.xml import build_answer_stream_xml

BASE = "https://pbx.example.com/partner/v1"
NUMBER = "+918012345678"
ANSWER = "https://voice.example.com/answer?agent_id=agent-1&org_id=org1"
STREAM = "wss://voice.example.com/xlogix/stream/org1/agent-1"


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch):
    """Answers every request with ``reply`` and keeps what was asked."""

    class Server:
        reply = httpx.Response(200, json={})
        requests: list[httpx.Request] = []

        def __call__(self, request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return self.reply

    fake = Server()
    fake.requests = []
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        api_mod.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(fake), **kw),
    )
    return fake


def _client() -> XlogixClient:
    return XlogixClient("XA1", "tok", BASE + "/")


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


# --- Client ---


@pytest.mark.asyncio
async def test_application_stub_keeps_the_answer_webhook() -> None:
    result = await _client().create_application("agent-1", ANSWER)
    assert result["status"] == "success" and result["app_id"]
    assert "answer_url" not in result and "hangup_url" not in result


@pytest.mark.parametrize("query", ["", "?call_id=log-1"])
def test_answer_xml_points_at_the_signed_stream(query: str) -> None:
    xml = build_answer_stream_xml(f"wss://voice.example.com/agent/org1/agent-1{query}")
    assert ElementTree.fromstring(xml).findtext("Stream") == STREAM
    with pytest.raises(ValueError):
        build_answer_stream_xml("wss://voice.example.com/other")


@pytest.mark.asyncio
async def test_link_and_unlink_set_the_number_route(server) -> None:
    linked = await _client().link_number(NUMBER, "xlogix-app", stream_url=ANSWER)
    assert linked["status"] == "success"
    request = server.requests[0]
    assert (request.method, str(request.url)) == (
        "PUT",
        f"{BASE}/accounts/XA1/numbers/{NUMBER}/route",
    )
    assert request.headers["Authorization"] == _basic("XA1", "tok")
    assert json.loads(request.content) == {"answer_url": ANSWER}

    server.reply = httpx.Response(204)
    assert (await _client().unlink_number(NUMBER))["status"] == "success"
    assert server.requests[1].method == "DELETE"


@pytest.mark.asyncio
async def test_link_needs_a_stream_url(server) -> None:
    assert (await _client().link_number(NUMBER, "xlogix-app"))["status"] == "fail"
    assert server.requests == []


@pytest.mark.asyncio
async def test_refusals_carry_the_reason(server) -> None:
    server.reply = httpx.Response(409, json={"detail": "calls_ready is false"})
    result = await _client().link_number(NUMBER, "xlogix-app", stream_url=ANSWER)
    assert result["status"] == "fail" and "calls_ready is false" in result["message"]

    server.reply = httpx.Response(422, json={"detail": [{"msg": "bad extension"}]})
    with pytest.raises(XlogixApiError, match="bad extension") as error:
        await _client().add_extension("1", "x")
    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_unlink_of_a_deleted_number_succeeds(server) -> None:
    server.reply = httpx.Response(404, json={"detail": "no such number in this account"})
    assert (await _client().unlink_number(NUMBER))["status"] == "success"
    server.reply = httpx.Response(502, json={"detail": "try again"})
    assert (await _client().unlink_number(NUMBER))["status"] == "fail"


@pytest.mark.asyncio
async def test_list_numbers(server) -> None:
    server.reply = httpx.Response(200, json=[{"number": NUMBER, "answer_url": None}])
    assert (await _client().list_numbers())["numbers"] == [NUMBER]


@pytest.mark.asyncio
async def test_outbound_is_refused_without_a_request(server) -> None:
    result = await _client().initiate_call(from_number=NUMBER, to_number=NUMBER, answer_url="x")
    assert result["status"] == "fail"
    assert server.requests == []


@pytest.mark.asyncio
async def test_distributor_repeats_the_id_to_delete(server) -> None:
    server.reply = httpx.Response(204)
    await XlogixDistributor(BASE, "XD1", "dt").delete_account("XA1")
    assert str(server.requests[0].url) == f"{BASE}/accounts/XA1?confirm=XA1"
    assert server.requests[0].headers["Authorization"] == _basic("XD1", "dt")


@pytest.mark.asyncio
async def test_base_url_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XLOGIX_BASE_URL", BASE)
    assert XlogixConfig(auth_id="XA1", auth_token="tok").base_url == BASE
    monkeypatch.delenv("XLOGIX_BASE_URL")
    base_url = XlogixConfig(auth_id="XA1", auth_token="tok").base_url
    result = await XlogixClient("XA1", "tok", base_url).list_numbers()
    assert result["status"] == "fail" and "XLOGIX_BASE_URL" in result["message"]


# --- Serializer ---


@pytest.mark.asyncio
async def test_serializer_both_ways() -> None:
    serializer = XlogixFrameSerializer()
    frame = await serializer.deserialize(b"\x01\x00" * 320)
    assert isinstance(frame, InputAudioRawFrame)
    assert (frame.sample_rate, frame.num_channels, len(frame.audio)) == (16000, 1, 640)

    sent = json.loads(
        await serializer.serialize(
            OutputAudioRawFrame(audio=b"\x02\x00" * 640, sample_rate=16000, num_channels=1)
        )
    )
    assert sent["type"] == "playAudio"
    assert sent["data"]["sampleRate"] == 16000
    assert base64.b64decode(sent["data"]["audioContent"]) == b"\x02\x00" * 640
    assert json.loads(await serializer.serialize(InterruptionFrame())) == {"type": "killAudio"}
    assert await serializer.serialize(EndFrame()) is None


@pytest.mark.asyncio
async def test_serializer_control_messages() -> None:
    serializer = XlogixFrameSerializer()
    assert isinstance(
        await serializer.deserialize('{"type": "stop", "reason": "hangup"}'), EndFrame
    )
    for ignored in ('{"type": "error", "code": "X"}', '{"type": "new"}', "[]", "not json", b""):
        assert await serializer.deserialize(ignored) is None


# --- Media session ---


class BackendDown(Exception):
    pass


@pytest.fixture
def media():
    """A runtime with one xlogix agent in org1. ``calls`` is what reached the bot."""
    state: dict[str, Any] = {"calls": [], "inbound": [], "provider": "xlogix", "register": True}

    async def get_agent(agent_id: str, org_id: str) -> dict[str, Any]:
        if (org_id, agent_id) != ("org1", "agent-1"):
            raise BackendDown("no agent")
        return {"agent_id": agent_id, "telephony": {"provider": state["provider"]}}

    async def get_provider_auth(provider: str, org_id: str) -> dict[str, Any]:
        if org_id != "org1":
            raise BackendDown("no auth")
        return {"auth_id": "XA1", "auth_token": "tok"}

    async def create_inbound_call(*args: Any, **kwargs: Any) -> dict[str, Any]:
        state["inbound"].append((args, kwargs))
        if not state["register"]:
            raise BackendDown("down")
        return {"call_id": "log-1"}

    async def run_bot(websocket: WebSocket, **kwargs: Any) -> None:
        state["calls"].append(kwargs)
        await websocket.send_text("bot")

    deps = XlogixStreamDeps(
        get_agent=get_agent,
        get_provider_auth=get_provider_auth,
        create_inbound_call=create_inbound_call,
        run_bot=run_bot,
        telephony_provider=lambda agent: agent["telephony"]["provider"],
        backend_error_type=BackendDown,
    )
    app = FastAPI()

    @app.websocket("/xlogix/stream/{org_id}/{agent_id}")
    async def stream(websocket: WebSocket, org_id: str, agent_id: str) -> None:
        await run_xlogix_stream_session(websocket, deps, org_id=org_id, agent_id=agent_id)

    state["client"] = TestClient(app)
    return state


def _headers(token: str = "tok", call_id: str = "call-1", age: int = 0) -> dict[str, str]:
    timestamp = str(int(time.time()) - age)
    return {
        "X-Xlogix-Call-Id": call_id,
        "X-Xlogix-Timestamp": timestamp,
        "X-Xlogix-Signature": sign(token, timestamp, call_id),
    }


def _start(call_id: str = "call-1") -> dict[str, Any]:
    return {"type": "start", "call_id": call_id, "caller": "+919847000000", "destination": NUMBER}


def test_signature_matches_the_published_example() -> None:
    # Fixed value: both sides must keep computing the same signature.
    assert sign("xpt_example", "1700000000", "abc") == (
        "08a53eb1609bfe9fc9073e82bebd3e867e6cb1b50c2133c541bd5c0a8082b5a1"
    )


@pytest.mark.parametrize("registered", [True, False])
def test_signed_call_reaches_the_agent(media, registered: bool) -> None:
    media["register"] = registered
    with media["client"].websocket_connect("/xlogix/stream/org1/agent-1", headers=_headers()) as ws:
        ws.send_json(_start())
        assert ws.receive_text() == "bot"
    args, kwargs = media["inbound"][0]
    assert args == ("org1", "agent-1")
    assert kwargs == {
        "provider_call_sid": "call-1",
        "from_number": "+919847000000",
        "to_number": NUMBER,
    }
    call = media["calls"][0]
    assert (call["org_id"], call["provider"], call["call_sid"]) == ("org1", "xlogix", "call-1")
    assert call["call_id"] == ("log-1" if registered else None)


@pytest.mark.parametrize(
    ("path", "headers"),
    [
        ("org1/agent-1", {}),
        ("org1/agent-1", _headers(token="wrong")),
        ("org1/agent-1", _headers(age=3600)),
        ("org1/agent-1", {**_headers(), "X-Xlogix-Call-Id": "call-2"}),
        ("org1/agent-1", {**_headers(), "X-Xlogix-Timestamp": "soon"}),
        ("org2/agent-1", _headers()),
        ("org1/agent-2", _headers()),
    ],
)
def test_other_connections_are_refused(media, path: str, headers: dict[str, str]) -> None:
    with pytest.raises(WebSocketDisconnect):
        with media["client"].websocket_connect(f"/xlogix/stream/{path}", headers=headers):
            pass
    assert media["calls"] == [] and media["inbound"] == []


def test_agent_of_another_provider_is_refused(media) -> None:
    media["provider"] = "plivo"
    with pytest.raises(WebSocketDisconnect):
        with media["client"].websocket_connect(
            "/xlogix/stream/org1/agent-1", headers=_headers()
        ):
            pass


@pytest.mark.parametrize("first", [_start("call-2"), {"type": "playAudio"}, [], b"\x00\x00"])
def test_first_message_must_start_the_signed_call(media, first: Any) -> None:
    with media["client"].websocket_connect("/xlogix/stream/org1/agent-1", headers=_headers()) as ws:
        ws.send_bytes(first) if isinstance(first, bytes) else ws.send_json(first)
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()
    assert media["calls"] == []
