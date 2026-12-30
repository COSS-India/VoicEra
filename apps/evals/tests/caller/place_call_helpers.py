"""Helpers, fakes, and mock servers for place_call tests."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
import yaml

from apps.evals.calibration.mock_target import MockTarget
from apps.evals.caller.client import FRAME_SAMPLES, CallConnection
from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import AllowList, EvalConfig
from apps.evals.common.safety import InstanceSlots
from apps.evals.common.storage import EvalStore
from apps.evals.contracts import Run, Scenario, Target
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
SILENT_FRAME = b"\x00" * (FRAME_SAMPLES * 2)
GREETING_TIMEOUT_S = 0.3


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
