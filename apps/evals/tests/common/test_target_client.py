"""TargetClient: paths, auth header, retries, refusals, and that the token never leaks."""

from __future__ import annotations

import httpx
import pytest
from loguru import logger

from apps.evals.common import target_client as tc
from apps.evals.common.config import AllowEntry, AllowList, EvalConfig, load_config
from apps.evals.common.target_client import (
    TargetApiError,
    TargetAuthError,
    TargetClient,
    TargetRefusedError,
)
from apps.evals.contracts import Target
from apps.runtime.services.backend import BackendError

pytestmark = pytest.mark.asyncio

TOKEN = "tok-SECRET-123"
BASE = "https://api.staging.example.com"
TARGET = Target(
    target_id="staging-agent",
    label="Staging agent",
    runtime_ws_base="wss://runtime.staging.example.com",
    api_base_url=BASE + "/",
    org_id="org_123",
    agent_id="agent_456",
    token_ref="voicera_target",
)


def make_config() -> EvalConfig:
    base = load_config()
    entry = AllowEntry(
        runtime_host="runtime.staging.example.com",
        api_host="api.staging.example.com",
        agent_id="agent_456",
        production=False,
    )
    return EvalConfig(
        limits=base.limits,
        thresholds=base.thresholds,
        allowlist=AllowList(entries=[entry]),
        version=base.version,
    )


class FakeBackend:
    def __init__(self, auth: dict | Exception | None = None) -> None:
        self.auth = {"token": TOKEN} if auth is None else auth
        self.calls: list[tuple[str, str]] = []

    async def get_provider_auth(self, provider: str, org_id: str) -> dict:
        self.calls.append((provider, org_id))
        if isinstance(self.auth, Exception):
            raise self.auth
        return self.auth


class Recorder:
    """MockTransport handler: plays queued responses/errors, records requests."""

    def __init__(self, *queue: httpx.Response | Exception) -> None:
        self.queue = list(queue)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(tc.asyncio, "sleep", fake_sleep)
    return sleeps


@pytest.fixture
def logs():
    lines: list[str] = []
    sink = logger.add(lines.append, level="DEBUG")
    yield lines
    logger.remove(sink)


async def open_client(rec: Recorder) -> TargetClient:
    return await TargetClient.open(
        TARGET,
        make_config(),
        backend=FakeBackend(),
        transport=httpx.MockTransport(rec),
    )


def assert_no_token(*things: object) -> None:
    for thing in things:
        assert TOKEN not in str(thing)
        assert TOKEN not in repr(thing)


async def test_401_is_auth_error(logs: list[str]) -> None:
    rec = Recorder(httpx.Response(401, text=f"bad {TOKEN}"))
    async with await open_client(rec) as client:
        with pytest.raises(
            TargetAuthError, match="expired or invalid; save a new one"
        ) as e:
            await client.get_agent()
    assert len(rec.requests) == 1
    assert_no_token(e.value, client, *logs)


async def test_gives_up_after_retries(env: list[float], logs: list[str]) -> None:
    rec = Recorder(httpx.Response(503, text=TOKEN))
    async with await open_client(rec) as client:
        with pytest.raises(
            TargetApiError, match="GET /agents/agent_456 failed: 503"
        ) as e:
            await client.get_agent()
    assert len(rec.requests) == 4
    assert env == [0.5, 1, 2]
    assert len(logs) == 3
    assert_no_token(e.value, *logs)


async def test_transport_error_exhausted(logs: list[str]) -> None:
    rec = Recorder(httpx.ConnectError(f"boom {TOKEN}"))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="ConnectError") as e:
            await client.get_call("c")
    assert len(rec.requests) == 4
    assert_no_token(e.value, *logs)


async def test_4xx_not_retried() -> None:
    rec = Recorder(httpx.Response(422, text=TOKEN))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="422") as e:
            await client.get_agent()
    assert len(rec.requests) == 1
    assert_no_token(e.value)


async def test_redirect_is_error_and_not_followed() -> None:
    rec = Recorder(
        httpx.Response(302, headers={"Location": "https://evil.example.org/x"})
    )
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="302"):
            await client.get_agent()
    assert [r.url.host for r in rec.requests] == ["api.staging.example.com"]


async def test_unlisted_target_refused_before_token_read() -> None:
    backend = FakeBackend()
    config = make_config()
    config = EvalConfig(
        limits=config.limits,
        thresholds=config.thresholds,
        allowlist=AllowList(entries=[]),
        version=config.version,
    )
    with pytest.raises(TargetRefusedError, match="staging-agent.*allowlist.yaml"):
        await TargetClient.open(TARGET, config, backend=backend)
    assert backend.calls == []


@pytest.mark.parametrize("value", [None, "", "  "])
async def test_missing_org_id(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("EVAL_ORG_ID")
    else:
        monkeypatch.setenv("EVAL_ORG_ID", value)
    backend = FakeBackend()
    with pytest.raises(TargetApiError, match="EVAL_ORG_ID is not set"):
        await TargetClient.open(TARGET, make_config(), backend=backend)
    assert backend.calls == []


async def test_token_read_from_provider_auth_of_eval_org() -> None:
    backend = FakeBackend()
    client = await TargetClient.open(TARGET, make_config(), backend=backend)
    await client.aclose()
    assert backend.calls == [("voicera_target", "eval_org")]


@pytest.mark.parametrize("auth", [{}, {"token": ""}, {"token": None}, {"other": TOKEN}])
async def test_missing_token(auth: dict) -> None:
    with pytest.raises(TargetApiError, match="has no token") as e:
        await TargetClient.open(TARGET, make_config(), backend=FakeBackend(auth))
    assert_no_token(e.value)


async def test_backend_error_text_not_echoed() -> None:
    backend = FakeBackend(BackendError(f"secret detail {TOKEN}"))
    with pytest.raises(TargetApiError, match="voicera_target.*eval_org") as e:
        await TargetClient.open(TARGET, make_config(), backend=backend)
    assert "secret detail" not in str(e.value)
    assert e.value.__cause__ is None
    assert e.value.__suppress_context__


async def test_repr_hides_token() -> None:
    client = await open_client(Recorder(httpx.Response(200)))
    assert repr(client) == "TargetClient(target_id='staging-agent')"
    assert_no_token(client)
    await client.aclose()
