"""Helpers, fakes, and mock servers for place_call tests."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import socket
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import yaml
from pipecat.frames.frames import OutputAudioRawFrame
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget, tone
from apps.evals.caller.client import FRAME_SAMPLES, CallConnection
from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import AllowList, EvalConfig
from apps.evals.common.safety import InstanceSlots
from apps.evals.common.storage import EvalStore
from apps.evals.contracts import Run, Scenario, Target, TestCall
from apps.evals.tests.common.test_storage import (
    BUCKET,
    FIXTURES,
    FakeDb,
    FakeS3,
    sample,
)
from apps.evals.tests.common.test_target_client import (
    CALL_ID,
    FIX,
    TARGET,
    TOKEN,
    FakeBackend,
    make_config,
)

RUN_ID = "run_001"
RATE = 16000
SILENT_FRAME = b"\x00" * (FRAME_SAMPLES * 2)
EXPECTED_FILES = {"caller_track.wav", "bot_track.wav", "frames.jsonl"}
WAV_FILES = {"caller_track.wav", "bot_track.wav"}
GREETING_TIMEOUT_S = 0.3


def unused_ws_base() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"ws://127.0.0.1:{port}"


def ws_base(mock: MockTarget) -> str:
    assert mock._port is not None
    return f"ws://127.0.0.1:{mock._port}"


def load_scenario(**updates: Any) -> Scenario:
    base = yaml.safe_load((FIXTURES / "scenario.yaml").read_text(encoding="utf-8"))
    scenario = Scenario.model_validate(base)
    return scenario.model_copy(update=updates) if updates else scenario


def fixture_json(name: str) -> dict[str, Any]:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


@dataclass
class FakeApi:
    """MockTransport handler serving target API fixtures and recording requests."""

    agent_status: int = 200
    agent_patch: dict[str, Any] = field(default_factory=dict)
    register_status: int = 201
    call_status: int = 200
    call_patch: dict[str, Any] = field(default_factory=dict)
    call_id: str | None = CALL_ID
    requests: list[httpx.Request] = field(default_factory=list, init=False)
    registered_ids: list[str] = field(default_factory=list, init=False)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "GET" and path.startswith("/api/v1/agents/"):
            return self._agent_response()
        if request.method == "POST" and path == "/api/v1/calls/web":
            return self._register_response()
        if request.method == "GET" and path.startswith("/api/v1/calls/"):
            return self._call_response(path.rsplit("/", 1)[-1])
        return httpx.Response(404)

    def _agent_response(self) -> httpx.Response:
        if self.agent_status != 200:
            return httpx.Response(self.agent_status, text=f"err {TOKEN}")
        return httpx.Response(200, json=fixture_json("agent.json") | self.agent_patch)

    def _register_response(self) -> httpx.Response:
        if self.register_status >= 400:
            return httpx.Response(self.register_status, text="register failed")
        cid = self.call_id or str(uuid.uuid4())
        self.registered_ids.append(cid)
        return httpx.Response(self.register_status, json={"call_id": cid})

    def _call_response(self, call_id: str) -> httpx.Response:
        if self.call_status != 200:
            return httpx.Response(self.call_status, text="call failed")
        body = fixture_json("call.json") | {"call_id": call_id} | self.call_patch
        return httpx.Response(200, json=body)


class SilentCaller:
    """Sends silent frames for a fixed count or until closed, then returns reason."""

    def __init__(
        self,
        *,
        frames: int | None = 8,
        reason: str = "scenario_end",
        started: asyncio.Event | None = None,
    ) -> None:
        self._frames = frames
        self._reason = reason
        self._started = started
        self.sent_times: list[float] = []

    async def talk(self, connection: CallConnection, recorder: Recorder) -> str:
        if self._started is not None:
            self._started.set()
        count = 0
        while self._frames is None or count < self._frames:
            t = await connection.send_frame(SILENT_FRAME)
            recorder.sent(SILENT_FRAME, t, speech=False)
            self.sent_times.append(t)
            count += 1
        return self._reason


class RaisingCaller:
    """Sends a few silent frames and raises an error of its own."""

    def __init__(self, error: Exception, *, after_frames: int = 4) -> None:
        self._error = error
        self._after_frames = after_frames

    async def talk(self, connection: CallConnection, recorder: Recorder) -> str:
        for _ in range(self._after_frames):
            t = await connection.send_frame(SILENT_FRAME)
            recorder.sent(SILENT_FRAME, t, speech=False)
        raise self._error


class HangingCaller:
    """Waits forever until cancelled, recording cancellation."""

    def __init__(self) -> None:
        self.cancelled = False

    async def talk(self, connection: CallConnection, recorder: Recorder) -> str:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return "scenario_end"


class SlowS3(FakeS3):
    """FakeS3 whose put_object blocks the thread to test event-loop offload."""

    def __init__(self, delay_s: float) -> None:
        super().__init__()
        self._delay_s = delay_s

    def put_object(self, **kw: Any) -> None:
        time.sleep(self._delay_s)
        super().put_object(**kw)


class FailingS3(FakeS3):
    """FakeS3 whose put_object raises on all keys or a matching suffix."""

    def __init__(self, fail_suffix: str | None = None) -> None:
        super().__init__()
        self._fail_suffix = fail_suffix

    def put_object(self, **kw: Any) -> None:
        if self._fail_suffix is None or str(kw["Key"]).endswith(self._fail_suffix):
            raise OSError("s3 unavailable")
        super().put_object(**kw)


class TrackingMockTarget(MockTarget):
    """MockTarget that records peak concurrent connections and optional connect hook."""

    def __init__(
        self,
        *,
        behaviour: MockBehaviour,
        on_connect_hook: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(behaviour=behaviour)
        self._on_connect_hook = on_connect_hook
        self.active = 0
        self.max_active = 0

    async def _handle(self, ws: ServerConnection) -> None:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        if self._on_connect_hook is not None:
            self._on_connect_hook()
        try:
            await super()._handle(ws)
        finally:
            self.active -= 1


@dataclass(frozen=True)
class SetupOpts:
    api: FakeApi | None = None
    s3: FakeS3 | None = None
    slots: InstanceSlots | None = None
    target: Target | None = None
    run_targets: list[Target] | None = None
    max_calls_per_run: int = 50
    max_parallel_calls: int = 50
    greeting_timeout_s: float = GREETING_TIMEOUT_S


@dataclass(frozen=True)
class ValidCase:
    kind: str
    want_reason: str
    want_error: str | None = None
    frames: int | None = None
    caller_reason: str = "scenario_end"
    max_duration_s: float = 10.0


@dataclass(frozen=True)
class InvalidCase:
    kind: str
    connected: bool
    want_error: str | re.Pattern[str]
    want_call_id: str | None = CALL_ID


def make_target(ws_url: str, **updates: Any) -> Target:
    return TARGET.model_copy(update={"runtime_ws_base": ws_url} | updates)


def make_eval_config(target: Target, opts: SetupOpts) -> EvalConfig:
    base = make_config([target])
    target_api = base.limits.target_api.model_copy(update={"retry_delays_s": []})
    limits = base.limits.model_copy(
        update={
            "max_calls_per_run": opts.max_calls_per_run,
            "max_parallel_calls": opts.max_parallel_calls,
            "target_api": target_api,
        }
    )
    calls = base.thresholds.calls.model_copy(
        update={"greeting_timeout_s": opts.greeting_timeout_s}
    )
    thresholds = base.thresholds.model_copy(update={"calls": calls})
    return EvalConfig(
        limits=limits,
        thresholds=thresholds,
        allowlist=AllowList(entries=[target]),
        version=base.version,
    )


def make_setup(
    ws_url: str, opts: SetupOpts | None = None
) -> tuple[Target, CallSetup, FakeApi]:
    cfg = opts or SetupOpts()
    target = cfg.target or make_target(ws_url)
    config = make_eval_config(target, cfg)
    store = EvalStore(FakeDb(), cfg.s3 or FakeS3(), BUCKET)
    targets = cfg.run_targets if cfg.run_targets is not None else [target]
    run = sample(
        Run,
        "run.json",
        run_id=RUN_ID,
        status="running",
        targets=[t.model_dump() for t in targets],
        allow_production=False,
    )
    store.save_run(run)
    used_api = cfg.api or FakeApi()
    setup = CallSetup(
        store=store,
        config=config,
        slots=cfg.slots or InstanceSlots(cfg.max_parallel_calls),
        backend=FakeBackend(),
        transport=httpx.MockTransport(used_api),
    )
    return target, setup, used_api


async def wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    return predicate()


@asynccontextmanager
async def raw_ws(
    handler: Callable[[ServerConnection], Awaitable[None]],
) -> AsyncIterator[str]:
    server = await serve(handler, "127.0.0.1", 0, max_queue=None)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"ws://127.0.0.1:{port}"
    finally:
        server.close()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(server.wait_closed(), timeout=1.0)


async def send_greeting(ws: ServerConnection) -> None:
    payload = await ProtobufFrameSerializer().serialize(
        OutputAudioRawFrame(tone(0.08, RATE), RATE, 1)
    )
    assert payload is not None
    await ws.send(payload)


def make_close_handler(
    *, greet: bool, code: int | None
) -> Callable[[ServerConnection], Awaitable[None]]:
    async def handler(ws: ServerConnection) -> None:
        with contextlib.suppress(ConnectionClosed):
            if greet:
                await send_greeting(ws)
                await asyncio.sleep(0.05)
            if code is None:
                assert ws.transport is not None
                ws.transport.abort()
                return
            await ws.close(code)

    return handler


@asynccontextmanager
async def valid_case_server(kind: str) -> AsyncIterator[str]:
    if kind == "close_1011":
        async with raw_ws(make_close_handler(greet=True, code=1011)) as base:
            yield base
        return
    if kind == "drop_tcp":
        async with raw_ws(make_close_handler(greet=True, code=None)) as base:
            yield base
        return
    hang_up = 4 if kind == "bot_ended" else None
    async with MockTarget(
        hang_up_after=hang_up, behaviour=MockBehaviour(greeting=tone(0.1))
    ) as mock:
        yield ws_base(mock)


@asynccontextmanager
async def invalid_case_server(kind: str) -> AsyncIterator[tuple[str, list[Any]]]:
    if kind in ("close_1000_early", "close_1011_early"):
        code = 1000 if kind == "close_1000_early" else 1011
        async with raw_ws(make_close_handler(greet=False, code=code)) as base:
            yield base, []
        return
    if kind == "connect_refused":
        yield unused_ws_base(), []
        return
    behaviours = {
        "all_zero": MockBehaviour(greeting=b"\x00" * 3200),
        "caller_raises": MockBehaviour(greeting=tone(0.1)),
        "nonsense_reason": MockBehaviour(greeting=tone(0.1)),
        "farmer_gave_up": MockBehaviour(greeting=tone(0.1)),
        "wrong_rate": MockBehaviour(greeting=tone(0.1, rate=8000), rate=8000),
    }
    async with MockTarget(behaviour=behaviours.get(kind, MockBehaviour())) as mock:
        yield ws_base(mock), mock.calls


def invalid_case_api(kind: str) -> FakeApi:
    if kind == "register_500":
        return FakeApi(register_status=500)
    if kind == "call_check_500":
        return FakeApi(call_status=500)
    if kind == "call_check_404":
        return FakeApi(call_status=404)
    if kind == "wrong_agent":
        return FakeApi(call_patch={"agent_id": "other_agent"})
    if kind == "not_web":
        return FakeApi(call_patch={"call_type": "telephony"})
    return FakeApi()


def invalid_case_caller(kind: str) -> Any:
    if kind == "talk_early":
        return SilentCaller(frames=1, reason="scenario_end")
    if kind == "nonsense_reason":
        return SilentCaller(frames=6, reason="nonsense")
    if kind == "farmer_gave_up":
        return SilentCaller(frames=6, reason="farmer_gave_up")
    if kind == "caller_raises":
        return RaisingCaller(RuntimeError("caller boom"))
    return SilentCaller(frames=None)


def assert_saved_files(
    store: EvalStore, call: TestCall, *, simulated: bool = False
) -> None:
    """Require all expected files to exist and be readable, with non-empty WAVs."""
    expected = EXPECTED_FILES | {"simulated_texts"} if simulated else EXPECTED_FILES
    assert set(call.files) == expected
    for name, uri in call.files.items():
        data = store.get_file(uri)
        if name in WAV_FILES:
            assert len(data) > 0
