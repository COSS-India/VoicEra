"""TargetClient: paths, auth header, retries, refusals, and that the token never leaks."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from loguru import logger

from apps.evals.common import target_client as tc
from apps.evals.common.config import AllowList, EvalConfig, load_config
from apps.evals.common.target_client import (
    TargetApiError,
    TargetAuthError,
    TargetClient,
    TargetRefusedError,
)
from apps.evals.contracts import Run, Target
from apps.evals.tests.common.test_storage import sample
from apps.runtime.services.backend import BackendError

pytestmark = pytest.mark.asyncio

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "target_api"
TOKEN = "tok-SECRET-123"
BASE = "https://api.staging.example.com"
CALL_ID = "550e8400-e29b-41d4-a716-446655440000"
TARGET = Target(
    target_id="staging-agent",
    label="Staging agent",
    runtime_ws_base="wss://runtime.staging.example.com",
    api_base_url=BASE + "/",
    org_id="org_123",
    agent_id="agent_456",
    production=False,
)


def make_config(entries: list[Target] | None = None) -> EvalConfig:
    base = load_config()
    return EvalConfig(
        limits=base.limits,
        thresholds=base.thresholds,
        allowlist=AllowList(entries=[TARGET] if entries is None else entries),
        version=base.version,
    )


def _run(
    *targets: Target, run_id: str = "run_1", allow_production: bool = False
) -> Run:
    return sample(
        Run,
        "run.json",
        run_id=run_id,
        targets=[t.model_dump() for t in targets],
        allow_production=allow_production,
        status="running",
    )


class FakeBackend:
    def __init__(self, auth: dict | Exception | None = None) -> None:
        self.auth = {"token": TOKEN} if auth is None else auth
        self.calls: list[tuple[str, str]] = []

    async def get_provider_auth_internal(self, provider: str, org_id: str) -> dict:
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


class FakeStore:
    def __init__(self, runs: dict[str, Run] | None = None) -> None:
        self.entries: list[dict] = []
        self.runs: dict[str, Run] = dict(runs) if runs else {}

    def get_run(self, run_id: str) -> Run | None:
        return self.runs.get(run_id)

    def log_external_call(self, **entry) -> None:
        self.entries.append(entry)


async def open_client(
    rec: Recorder, *, store: FakeStore | None = None, run_id: str | None = None
) -> TargetClient:
    # Absorb open()'s initial GET /agents check so existing tests see only their own calls.
    opened = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal opened
        if not opened:
            opened = True
            return json_response("agent.json")
        return rec(request)

    used_store = store if store is not None else FakeStore()
    client = await TargetClient.open(
        TARGET.target_id,
        make_config(),
        store=used_store,
        run_id=run_id,
        backend=FakeBackend(),
        transport=httpx.MockTransport(handler),
    )
    used_store.entries.clear()
    return client


def json_response(name: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status, json=json.loads((FIX / name).read_text(encoding="utf-8"))
    )


def assert_no_token(*things: object) -> None:
    for thing in things:
        assert TOKEN not in str(thing)
        assert TOKEN not in repr(thing)


def track_aclose(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    closed: list[int] = []
    orig = TargetClient.aclose

    async def spy(self: TargetClient) -> None:
        closed.append(1)
        await orig(self)

    monkeypatch.setattr(TargetClient, "aclose", spy)
    return closed


async def test_open_fetches_and_checks_agent() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return json_response("agent.json")

    store = FakeStore()
    async with await TargetClient.open(
        TARGET.target_id,
        make_config(),
        store=store,
        backend=FakeBackend(),
        transport=httpx.MockTransport(handler),
    ) as client:
        assert client.agent["agent_category"] == "websocket"
    assert len(requests) == 1
    assert (requests[0].method, str(requests[0].url)) == (
        "GET",
        f"{BASE}/api/v1/agents/agent_456",
    )
    assert requests[0].headers["Authorization"] == f"Bearer {TOKEN}"
    assert [e["data_type"] for e in store.entries] == ["agent_record"]


async def test_register_web_call() -> None:
    rec = Recorder(httpx.Response(201, json={"call_id": CALL_ID}))
    async with await open_client(rec) as client:
        assert await client.register_web_call() == CALL_ID
    req = rec.requests[0]
    assert (req.method, req.url.path) == ("POST", "/api/v1/calls/web")
    assert json.loads(req.content) == {"agent_id": "agent_456"}
    assert req.headers["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("bad", ["call_789", "../x", 7, None, ["a"]])
async def test_register_rejects_non_uuid_call_id(bad) -> None:
    rec = Recorder(httpx.Response(201, json={"call_id": bad}))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="no call_id"):
            await client.register_web_call()


async def test_get_call() -> None:
    rec = Recorder(json_response("call.json"))
    async with await open_client(rec) as client:
        assert (await client.get_call(CALL_ID))["status"] == "completed"
    assert rec.requests[0].url.path == f"/api/v1/calls/{CALL_ID}"
    assert rec.requests[0].headers["Authorization"] == f"Bearer {TOKEN}"


async def test_get_transcript_metrics_recording() -> None:
    text = (FIX / "transcript.txt").read_text(encoding="utf-8")
    rec = Recorder(
        httpx.Response(200, text=text),
        json_response("metrics.json"),
        httpx.Response(200, content=b"RIFFaudio"),
    )
    async with await open_client(rec) as client:
        assert await client.get_transcript(CALL_ID) == text
        assert (await client.get_metrics(CALL_ID))["call_id"] == "call_789"
        assert await client.get_recording(CALL_ID) == b"RIFFaudio"
    assert [r.url.path for r in rec.requests] == [
        f"/api/v1/calls/{CALL_ID}/transcript",
        f"/api/v1/calls/{CALL_ID}/metrics",
        f"/api/v1/calls/{CALL_ID}/recording",
    ]
    assert all(r.headers["Authorization"] == f"Bearer {TOKEN}" for r in rec.requests)


async def test_404_is_none_for_optional_and_error_for_required() -> None:
    rec = Recorder(httpx.Response(404))
    async with await open_client(rec) as client:
        assert await client.get_transcript(CALL_ID) is None
        assert await client.get_metrics(CALL_ID) is None
        assert await client.get_recording(CALL_ID) is None
        with pytest.raises(TargetApiError, match="404"):
            await client.get_agent()
        with pytest.raises(TargetApiError, match="404"):
            await client.get_call(CALL_ID)


async def test_401_is_auth_error(logs: list[str]) -> None:
    rec = Recorder(httpx.Response(401, text=f"bad {TOKEN}"))
    async with await open_client(rec) as client:
        with pytest.raises(
            TargetAuthError, match="expired or invalid; save a new one"
        ) as e:
            await client.get_agent()
    assert len(rec.requests) == 1
    assert_no_token(e.value, client, *logs)


async def test_retries_5xx_then_succeeds(env: list[float]) -> None:
    rec = Recorder(httpx.Response(503), json_response("agent.json"))
    async with await open_client(rec) as client:
        assert (await client.get_agent())["agent_id"] == "agent_456"
    assert len(rec.requests) == 2
    assert env == [0.5]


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


async def test_transport_error_retried_without_leak(logs: list[str]) -> None:
    rec = Recorder(httpx.ReadTimeout(f"timeout {TOKEN}"), json_response("call.json"))
    async with await open_client(rec) as client:
        await client.get_call(CALL_ID)
    assert len(rec.requests) == 2
    assert "ReadTimeout" in logs[0]
    assert_no_token(*logs)


async def test_transport_error_exhausted(logs: list[str]) -> None:
    rec = Recorder(httpx.ConnectError(f"boom {TOKEN}"))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="ConnectError") as e:
            await client.get_call(CALL_ID)
    assert len(rec.requests) == 4
    assert_no_token(e.value, *logs)


async def test_4xx_not_retried() -> None:
    rec = Recorder(httpx.Response(422, text=TOKEN))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="422") as e:
            await client.get_agent()
    assert len(rec.requests) == 1
    assert_no_token(e.value)


async def test_register_500_not_retried() -> None:
    rec = Recorder(httpx.Response(500))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="POST /calls/web failed: 500"):
            await client.register_web_call()
    assert len(rec.requests) == 1


async def test_register_read_timeout_not_retried() -> None:
    rec = Recorder(httpx.ReadTimeout("slow"))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="ReadTimeout"):
            await client.register_web_call()
    assert len(rec.requests) == 1


async def test_register_connect_error_retried() -> None:
    rec = Recorder(
        httpx.ConnectError("refused"), httpx.Response(201, json={"call_id": CALL_ID})
    )
    async with await open_client(rec) as client:
        assert await client.register_web_call() == CALL_ID
    assert len(rec.requests) == 2


async def test_register_without_call_id() -> None:
    rec = Recorder(httpx.Response(201, json={"other": 1}))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="no call_id"):
            await client.register_web_call()


async def test_redirect_is_error_and_not_followed() -> None:
    rec = Recorder(
        httpx.Response(302, headers={"Location": "https://evil.example.org/x"})
    )
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="302"):
            await client.get_agent()
    assert [r.url.host for r in rec.requests] == ["api.staging.example.com"]


async def test_unlisted_target_refused_before_token_read() -> None:
    backend, store = FakeBackend(), FakeStore()
    config = make_config()
    config = EvalConfig(
        limits=config.limits,
        thresholds=config.thresholds,
        allowlist=AllowList(entries=[]),
        version=config.version,
    )
    with pytest.raises(TargetRefusedError, match="staging-agent.*allowlist.yaml"):
        await TargetClient.open(TARGET.target_id, config, store=store, backend=backend)
    assert backend.calls == [] and store.entries == []


async def test_unknown_target_id_refused_before_token_read() -> None:
    backend, store = FakeBackend(), FakeStore()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return json_response("agent.json")

    with pytest.raises(TargetRefusedError, match="nope.*allowlist.yaml"):
        await TargetClient.open(
            "nope",
            make_config(),
            store=store,
            backend=backend,
            transport=httpx.MockTransport(handler),
        )
    assert backend.calls == [] and store.entries == [] and requests == []


async def test_production_target_refused_before_token_read() -> None:
    backend, store = FakeBackend(), FakeStore()
    base = make_config()
    entry = base.allowlist.entries[0].model_copy(update={"production": True})
    config = EvalConfig(
        limits=base.limits,
        thresholds=base.thresholds,
        allowlist=AllowList(entries=[entry]),
        version=base.version,
    )
    with pytest.raises(
        TargetRefusedError, match="production target.*allow_production on the run"
    ):
        await TargetClient.open(TARGET.target_id, config, store=store, backend=backend)
    assert backend.calls == [] and store.entries == []
    async with await TargetClient.open(
        TARGET.target_id,
        config,
        allow_production=True,
        store=store,
        backend=backend,
        transport=httpx.MockTransport(lambda _: json_response("agent.json")),
    ) as client:
        assert client.target.production is True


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
        await TargetClient.open(
            TARGET.target_id, make_config(), store=FakeStore(), backend=backend
        )
    assert backend.calls == []


async def test_token_read_from_provider_auth_of_eval_org() -> None:
    backend = FakeBackend()
    client = await TargetClient.open(
        TARGET.target_id,
        make_config(),
        store=FakeStore(),
        backend=backend,
        transport=httpx.MockTransport(lambda _: json_response("agent.json")),
    )
    await client.aclose()
    assert backend.calls == [("voicera_target.staging-agent", "eval_org")]


@pytest.mark.parametrize("auth", [{}, {"token": ""}, {"token": None}, {"other": TOKEN}])
async def test_missing_token(auth: dict) -> None:
    with pytest.raises(TargetApiError, match="has no token") as e:
        await TargetClient.open(
            TARGET.target_id, make_config(), store=FakeStore(), backend=FakeBackend(auth)
        )
    assert_no_token(e.value)


async def test_backend_error_text_not_echoed() -> None:
    backend = FakeBackend(BackendError(f"secret detail {TOKEN}"))
    with pytest.raises(
        TargetApiError, match=r"voicera_target\.staging-agent.*eval_org"
    ) as e:
        await TargetClient.open(
            TARGET.target_id, make_config(), store=FakeStore(), backend=backend
        )
    assert "secret detail" not in str(e.value)
    assert e.value.__cause__ is None
    assert e.value.__suppress_context__


async def test_repr_hides_token() -> None:
    client = await open_client(Recorder(httpx.Response(200)))
    assert repr(client) == "TargetClient(target_id='staging-agent')"
    assert_no_token(client)
    await client.aclose()


@pytest.mark.parametrize(
    ("patch", "match"),
    [
        ({"agent_category": "telephony"}, "'telephony'"),
        ({"org_id": "other"}, "different org"),
        ({"agent_id": "agent_999"}, "Agent id does not match"),
    ],
)
async def test_open_refuses_bad_agent(
    monkeypatch: pytest.MonkeyPatch, patch: dict[str, str], match: str
) -> None:
    closed = track_aclose(monkeypatch)
    body = {**json.loads((FIX / "agent.json").read_text(encoding="utf-8")), **patch}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    with pytest.raises(TargetRefusedError, match=match):
        await TargetClient.open(
            TARGET.target_id,
            make_config(),
            store=FakeStore(),
            backend=FakeBackend(),
            transport=transport,
        )
    assert len(closed) == 1


@pytest.mark.parametrize(("status", "want_calls"), [(404, 1), (503, 4)])
async def test_open_agent_fetch_error_closes_client(
    monkeypatch: pytest.MonkeyPatch, status: int, want_calls: int
) -> None:
    closed = track_aclose(monkeypatch)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status)

    with pytest.raises(TargetApiError, match=str(status)):
        await TargetClient.open(
            TARGET.target_id,
            make_config(),
            store=FakeStore(),
            backend=FakeBackend(),
            transport=httpx.MockTransport(handler),
        )
    assert len(seen) == want_calls
    assert len(closed) == 1


@pytest.mark.parametrize(
    ("method", "args"),
    [("get_agent", ()), ("get_call", (CALL_ID,)), ("get_metrics", (CALL_ID,))],
)
async def test_non_json_200_raises_target_api_error(
    method: str, args: tuple[str, ...]
) -> None:
    body = "<html><body>secret proxy error</body></html>"
    rec = Recorder(
        httpx.Response(200, text=body, headers={"content-type": "text/html"})
    )
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="bad JSON") as e:
            await getattr(client, method)(*args)
    assert "secret proxy error" not in str(e.value)


async def test_extcall_log_per_method_sizes_and_no_leak() -> None:
    transcript = "PLANTED_TRANSCRIPT_BODY_XYZ"
    resps = [
        json_response("agent.json"),
        httpx.Response(201, json={"call_id": CALL_ID}),
        json_response("call.json"),
        httpx.Response(200, text=transcript),
        json_response("metrics.json"),
        httpx.Response(200, content=b"RIFFaudio"),
    ]
    rec = Recorder(*resps)
    store = FakeStore(runs={"run_42": _run(TARGET, run_id="run_42")})
    async with await open_client(rec, store=store, run_id="run_42") as c:
        await c.get_agent()
        await c.register_web_call()
        await c.get_call(CALL_ID)
        await c.get_transcript(CALL_ID)
        await c.get_metrics(CALL_ID)
        await c.get_recording(CALL_ID)
    want = "agent_record call_registration call_record transcript metrics recording"
    es = store.entries
    assert [e["data_type"] for e in es] == want.split()
    assert [e["bytes_out"] for e in es] == [len(r.content) for r in rec.requests]
    assert [e["bytes_in"] for e in es] == [len(r.content) for r in resps]
    assert all(e["service"] == "target_api" and e["run_id"] == "run_42" for e in es)
    assert TOKEN not in str(es) and transcript not in str(es)


async def test_extcall_log_retries_timeout_401_and_null_run_id() -> None:
    rec = Recorder(
        httpx.Response(503),
        httpx.Response(503),
        json_response("agent.json"),
        httpx.ReadTimeout("slow"),
        httpx.Response(401, text=TOKEN),
    )
    store = FakeStore()
    async with await open_client(rec, store=store) as c:
        await c.get_agent()
        with pytest.raises(TargetApiError):
            await c.register_web_call()
        with pytest.raises(TargetAuthError):
            await c.get_agent()
    want = ["503", "503", "200", "ReadTimeout", "401"]
    assert [e["status"] for e in store.entries] == want
    assert all(e["run_id"] is None for e in store.entries)
    assert TOKEN not in str(store.entries)


@pytest.mark.parametrize(
    "bad_id",
    ["../x", "a/b", "", "x?y", "0" * 24, CALL_ID + "/", CALL_ID + "\n"],
)
@pytest.mark.parametrize(
    "method", ["get_call", "get_transcript", "get_metrics", "get_recording"]
)
async def test_bad_call_id_rejected_before_request(bad_id: str, method: str) -> None:
    rec, store = Recorder(httpx.Response(200, json={})), FakeStore()
    async with await open_client(rec, store=store) as client:
        with pytest.raises(ValueError) as exc:
            await getattr(client, method)(bad_id)
    assert rec.requests == []
    assert store.entries == []
    if bad_id:
        assert bad_id not in str(exc.value)


async def test_uppercase_uuid_accepted_unchanged() -> None:
    upper = CALL_ID.upper()
    rec = Recorder(json_response("call.json"))
    async with await open_client(rec) as client:
        await client.get_call(upper)
    assert rec.requests[0].url.path == f"/api/v1/calls/{upper}"


async def test_require_call_returns_call_on_200() -> None:
    rec = Recorder(json_response("call.json"))
    async with await open_client(rec) as client:
        call = await client.require_call(CALL_ID)
    assert call["status"] == "completed"
    assert rec.requests[0].url.path == f"/api/v1/calls/{CALL_ID}"


async def test_require_call_404_gives_target_message() -> None:
    rec = Recorder(httpx.Response(404))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError) as exc:
            await client.require_call(CALL_ID)
    assert str(exc.value) == (
        f"Call {CALL_ID} not found on {TARGET.target_id}; "
        "use a call made in that stack's dashboard"
    )


async def test_require_call_bad_id_raises_without_request() -> None:
    rec = Recorder(httpx.Response(200, json={}))
    async with await open_client(rec) as client:
        with pytest.raises(ValueError):
            await client.require_call("../x")
    assert rec.requests == []


async def test_require_call_401_unchanged() -> None:
    rec = Recorder(httpx.Response(401))
    async with await open_client(rec) as client:
        with pytest.raises(TargetAuthError):
            await client.require_call(CALL_ID)


async def test_register_404_is_an_api_error() -> None:
    rec = Recorder(httpx.Response(404))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="404"):
            await client.register_web_call()


async def test_require_call_passes_through_non_404_errors() -> None:
    rec = Recorder(httpx.Response(403))
    async with await open_client(rec) as client:
        with pytest.raises(TargetApiError, match="403") as exc:
            await client.require_call(CALL_ID)
    assert "not found" not in str(exc.value)


async def test_open_with_run_refuses_production_without_run_confirmation() -> None:
    prod = TARGET.model_copy(update={"production": True})
    run = _run(prod, run_id="run_1", allow_production=False)
    backend = FakeBackend()
    with pytest.raises(TargetRefusedError, match="allow_production on the run"):
        await TargetClient.open(
            prod.target_id,
            make_config([prod]),
            store=FakeStore(runs={"run_1": run}),
            run_id="run_1",
            backend=backend,
        )
    assert backend.calls == []


async def test_open_with_run_uses_run_confirmation() -> None:
    prod = TARGET.model_copy(update={"production": True})
    run = _run(prod, run_id="run_1", allow_production=True)
    async with await TargetClient.open(
        prod.target_id,
        make_config([prod]),
        store=FakeStore(runs={"run_1": run}),
        run_id="run_1",
        backend=FakeBackend(),
        transport=httpx.MockTransport(lambda _: json_response("agent.json")),
    ) as client:
        assert client.target.production is True


async def test_open_with_unknown_run_refused() -> None:
    backend = FakeBackend()
    with pytest.raises(TargetRefusedError, match="not found"):
        await TargetClient.open(
            TARGET.target_id,
            make_config(),
            store=FakeStore(),
            run_id="missing",
            backend=backend,
        )
    assert backend.calls == []


async def test_open_with_target_not_in_run_refused() -> None:
    other = TARGET.model_copy(update={"target_id": "other-agent"})
    run = _run(other, run_id="run_1")
    backend = FakeBackend()
    with pytest.raises(TargetRefusedError, match="not in run"):
        await TargetClient.open(
            TARGET.target_id,
            make_config(),
            store=FakeStore(runs={"run_1": run}),
            run_id="run_1",
            backend=backend,
        )
    assert backend.calls == []


async def test_open_with_run_refuses_changed_allowlist() -> None:
    changed = TARGET.model_copy(update={"agent_id": "agent_999"})
    run = _run(TARGET, run_id="run_1")
    backend = FakeBackend()
    with pytest.raises(TargetRefusedError, match="allow-list changed since run"):
        await TargetClient.open(
            TARGET.target_id,
            make_config([changed]),
            store=FakeStore(runs={"run_1": run}),
            run_id="run_1",
            backend=backend,
        )
    assert backend.calls == []


async def test_open_allow_production_with_run_id_is_value_error() -> None:
    run = _run(TARGET, run_id="run_1", allow_production=True)
    backend = FakeBackend()
    with pytest.raises(ValueError):
        await TargetClient.open(
            TARGET.target_id,
            make_config(),
            allow_production=True,
            store=FakeStore(runs={"run_1": run}),
            run_id="run_1",
            backend=backend,
        )
    assert backend.calls == []
