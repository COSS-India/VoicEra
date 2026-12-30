"""Place one test call against a target agent."""

from __future__ import annotations

import asyncio
import contextlib
import time
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, get_args, runtime_checkable
from urllib.parse import quote

import httpx
from loguru import logger
from pipecat.frames.frames import Frame, InputAudioRawFrame

from apps.evals.caller.client import (
    CLOSE_TIMEOUT_S,
    CallClosed,
    CallConnection,
    CannotPlayLine,
    ConnectFailed,
)
from apps.evals.caller.recorder import Recorder
from apps.evals.caller.services import ServiceFailed
from apps.evals.common.config import EvalConfig
from apps.evals.common.safety import CallLimiter, InstanceSlots, TargetRefusedError
from apps.evals.common.storage import EvalStore
from apps.evals.common.target_client import (
    TargetApiError,
    TargetAuthError,
    TargetClient,
)
from apps.evals.contracts import ConditionTag, Scenario, Target, TestCall
from apps.runtime.constants import websocket_sample_rate

EndReason = Literal[
    "scenario_end", "caller_ended", "max_turns", "bot_ended", "timeout", "error"
]
CallStatus = Literal["valid", "invalid"]

_END_REASONS = frozenset(get_args(EndReason))
_CALLER_END_REASONS = frozenset({"scenario_end", "caller_ended", "max_turns"})
_CONTENT_TYPES = {
    "caller_track.wav": "audio/wav",
    "bot_track.wav": "audio/wav",
    "frames.jsonl": "application/x-ndjson",
    "simulated_texts": "application/x-ndjson",
}


class Caller(Protocol):
    """Decides what is said in one call (scripted or simulated)."""

    async def talk(self, connection: CallConnection, recorder: Recorder) -> str: ...


@runtime_checkable
class SimulatedTexts(Protocol):
    """Metadata and turn texts exposed by a simulated caller."""

    @property
    def about(self) -> dict[str, Any]: ...

    def texts(self) -> bytes: ...


@dataclass(frozen=True)
class CallSetup:
    """What place_call needs from the run engine: one per process or run."""

    store: EvalStore
    config: EvalConfig
    slots: InstanceSlots
    backend: Any = None  # passed to TargetClient.open
    transport: httpx.AsyncBaseTransport | None = None  # passed to TargetClient.open


@dataclass(frozen=True)
class _Outcome:
    end_reason: EndReason
    status: CallStatus
    error: str | None = None


@dataclass(frozen=True)
class _Timeouts:
    greeting_s: float
    max_call_s: float


@dataclass
class _CallState:
    call_ref: str
    run_id: str
    target_id: str
    condition: ConditionTag
    concurrency_level: int | None
    call_id: str | None = None
    connected: bool = False
    recorder: Recorder | None = None
    simulated: dict[str, Any] | None = None


def _exc_summary(exc: BaseException) -> str:
    """Format failure class and last frame without exception text or variables (S1-R9)."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = (
        f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "unknown"
    )
    return f"{type(exc).__name__} at {where}"


def _log_failure(call_ref: str, exc: BaseException) -> None:
    """Log failure class and last frame without exception text or variables (S1-R9)."""
    logger.warning(f"call {call_ref} failed: {_exc_summary(exc)}")


def _error_text(exc: BaseException, call_id: str | None) -> str:
    """Build safe error text for a call failure (X-R19)."""
    if isinstance(exc, ConnectFailed):
        return "could not connect"
    if isinstance(exc, (CannotPlayLine, ServiceFailed)):
        return str(exc)
    if isinstance(exc, TargetApiError):
        text = str(exc)
        return text.replace(call_id, "{call_id}") if call_id else text
    return _exc_summary(exc)


def _ws_url(target: Target, call_id: str) -> str:
    """Build the target agent WebSocket URL (S1-R2)."""
    base = target.runtime_ws_base.rstrip("/")
    org = quote(target.org_id, safe="")
    agent = quote(target.agent_id, safe="")
    return f"{base}/agent/{org}/{agent}?call_id={quote(call_id, safe='')}"


def _classify_talk_reason(reason: str) -> _Outcome:
    """Map caller end reason after greeting to an outcome (S1-R7, S1-R8)."""
    if reason in _CALLER_END_REASONS:
        return _Outcome(reason, "valid")
    if reason in _END_REASONS:
        return _Outcome("error", "invalid", f"caller reported {reason}")
    return _Outcome("error", "invalid", "caller returned an unknown end reason")


def _classify_close(close_code: int | None, *, greeted: bool) -> _Outcome:
    """Map connection close to an outcome (S1-R7, S1-R8)."""
    if not greeted:
        return _Outcome(
            "error", "invalid", f"closed before the greeting, code {close_code}"
        )
    if close_code == 1000:
        return _Outcome("bot_ended", "valid")
    return _Outcome("error", "valid", f"connection closed, code {close_code}")


def _classify_non_talk_end(
    conn: CallConnection,
    greeted: asyncio.Event,
    greeting_limit_s: float,
) -> _Outcome:
    """Map close, greeting timeout, or call-length timeout to an outcome (S1-R7, S1-R8)."""
    if conn.closed.is_set():
        return _classify_close(conn.close_code, greeted=greeted.is_set())
    if not greeted.is_set():
        return _Outcome(
            "error", "invalid", f"no greeting within {greeting_limit_s:g} s"
        )
    return _Outcome("timeout", "valid")


async def _verify_call(client: TargetClient, call_id: str) -> None:
    """Confirm the registered call is a web call for the target agent (S1-R1, S1-R2)."""
    record = await client.get_call(call_id)
    if record.get("call_type") != "web":
        raise TargetApiError("registered call is not a web call")
    if record.get("agent_id") != client.target.agent_id:
        raise TargetApiError("registered call agent_id does not match target")


def _consume_task_exception(task: asyncio.Task[Any]) -> None:
    if not task.cancelled():
        task.exception()


async def _cancel_tasks(tasks: list[asyncio.Task[Any]]) -> None:
    """Cancel and await unfinished tasks up to CLOSE_TIMEOUT_S (S1-R7)."""
    pending = [task for task in tasks if not task.done()]
    if not pending:
        return
    for task in pending:
        task.add_done_callback(_consume_task_exception)
        task.cancel()
    _, still_running = await asyncio.wait(pending, timeout=CLOSE_TIMEOUT_S)
    if still_running:
        logger.warning(
            f"{len(still_running)} cancelled call task(s) still running after {CLOSE_TIMEOUT_S}s"
        )


async def _finish_talk(
    conn: CallConnection, talk_task: asyncio.Task[str], greeted: asyncio.Event
) -> _Outcome:
    """Resolve a finished talk task, treating CallClosed as connection closed (S1-R7)."""
    if talk_task.cancelled():
        return _Outcome("error", "invalid", "caller task was cancelled")
    try:
        reason = talk_task.result()
    except CallClosed:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(conn.closed.wait(), timeout=CLOSE_TIMEOUT_S)
        return _classify_close(conn.close_code, greeted=greeted.is_set())
    if not greeted.is_set():
        return _Outcome("error", "invalid", "caller finished before the greeting")
    return _classify_talk_reason(reason)


def _call_active(
    greeted: asyncio.Event,
    talk_task: asyncio.Task[str],
    closed_task: asyncio.Task[bool],
) -> bool:
    """Return True when greeted and neither talk nor close has finished."""
    if not greeted.is_set():
        return False
    if talk_task.done():
        return False
    return not closed_task.done()


async def _wait_for_end(
    conn: CallConnection,
    talk_task: asyncio.Task[str],
    greeted: asyncio.Event,
    timeouts: _Timeouts,
) -> _Outcome:
    """Wait for talk, close, greeting deadline or call-length deadline (S1-R7, S1-R8)."""
    greeting_limit_s = min(timeouts.greeting_s, timeouts.max_call_s)
    deadline = time.monotonic() + timeouts.max_call_s
    closed_task = asyncio.create_task(conn.closed.wait())
    greeted_task = asyncio.create_task(greeted.wait())
    try:
        if not greeted.is_set():
            await asyncio.wait(
                [talk_task, closed_task, greeted_task],
                timeout=max(0.0, greeting_limit_s),
                return_when=asyncio.FIRST_COMPLETED,
            )
        if _call_active(greeted, talk_task, closed_task):
            await asyncio.wait(
                [talk_task, closed_task],
                timeout=max(0.0, deadline - time.monotonic()),
                return_when=asyncio.FIRST_COMPLETED,
            )
        if talk_task.done():
            return await _finish_talk(conn, talk_task, greeted)
        return _classify_non_talk_end(conn, greeted, greeting_limit_s)
    finally:
        await _cancel_tasks([talk_task, closed_task, greeted_task])


async def _connect_and_talk(
    url: str, state: _CallState, caller: Caller, timeouts: _Timeouts
) -> _Outcome:
    """Open the WebSocket, track greeting, and wait for the call to end (S1-R7, S1-R8)."""
    rate = websocket_sample_rate()
    recorder = Recorder(rate=rate, start=time.monotonic())
    state.recorder = recorder
    greeted = asyncio.Event()

    def on_frame(frame: Frame, t: float) -> None:
        recorder.received(frame, t)
        if isinstance(frame, InputAudioRawFrame) and any(frame.audio):
            greeted.set()

    async with CallConnection(url, rate=rate, on_frame=on_frame) as conn:
        state.connected = True
        talk_task = asyncio.create_task(caller.talk(conn, recorder))
        return await _wait_for_end(conn, talk_task, greeted, timeouts)


async def _execute_call(
    state: _CallState, caller: Caller, setup: CallSetup, timeouts: _Timeouts
) -> _Outcome:
    """Open target client, register web call, connect and run (S1-R1, S1-R2, S1-R7)."""
    async with await TargetClient.open(
        state.target_id,
        setup.config,
        store=setup.store,
        run_id=state.run_id,
        backend=setup.backend,
        transport=setup.transport,
    ) as client:
        state.target_id = client.target.target_id
        state.call_id = await client.register_web_call()
        await _verify_call(client, state.call_id)
        return await _connect_and_talk(
            _ws_url(client.target, state.call_id), state, caller, timeouts
        )


async def _upload_files(
    store: EvalStore, run_id: str, call_ref: str, blobs: dict[str, bytes]
) -> tuple[dict[str, str], str | None]:
    """Upload recorded tracks and frame log off the event loop (S1-R9)."""
    files: dict[str, str] = {}
    errors: list[str] = []
    for name, data in blobs.items():
        try:
            files[name] = await asyncio.to_thread(
                store.put_file, run_id, call_ref, name, data, _CONTENT_TYPES[name]
            )
        except Exception as exc:  # noqa: BLE001
            _log_failure(call_ref, exc)
            errors.append(f"recording not saved: {type(exc).__name__}")
    return files, (errors[0] if errors else None)


async def _maybe_upload(
    state: _CallState, caller: Caller, setup: CallSetup
) -> tuple[dict[str, str], str | None]:
    """Upload recorded files when the call connected and has a recorder."""
    if not state.connected or state.recorder is None:
        return {}, None
    blobs = state.recorder.close()
    if isinstance(caller, SimulatedTexts):
        blobs["simulated_texts"] = caller.texts()
    return await _upload_files(setup.store, state.run_id, state.call_ref, blobs)


def _with_upload_error(outcome: _Outcome, upload_error: str | None) -> _Outcome:
    """Attach the first upload error and mark status invalid when uploads fail."""
    if upload_error is None:
        return outcome
    error = f"{outcome.error}; {upload_error}" if outcome.error else upload_error
    return _Outcome(outcome.end_reason, "invalid", error)


def _build_record(
    state: _CallState,
    scenario: Scenario,
    outcome: _Outcome,
    files: dict[str, str],
) -> TestCall:
    """Assemble the TestCall record for storage."""
    return TestCall(
        call_ref=state.call_ref,
        call_id=state.call_id,
        run_id=state.run_id,
        scenario_id=scenario.id,
        scenario_version=str(scenario.version),
        target_id=state.target_id,
        caller_mode=scenario.caller_mode,
        condition=state.condition,
        concurrency_level=state.concurrency_level,
        status=outcome.status,
        end_reason=outcome.end_reason,
        error=outcome.error,
        files=files,
        simulated=state.simulated,
    )


async def place_call(
    scenario: Scenario,
    target: Target,
    run_id: str,
    condition: ConditionTag,
    concurrency_level: int | None,
    *,
    caller: Caller,
    setup: CallSetup,
) -> TestCall:
    """Place one test call, upload recordings, and save TestCall (S1-R1, S1-R2, S1-R7, S1-R8, S1-R9)."""
    limiter = CallLimiter(run_id, setup.store, setup.config.limits, setup.slots)
    async with limiter.call():
        state = _CallState(
            call_ref=uuid.uuid4().hex,
            run_id=run_id,
            target_id=target.target_id,
            condition=condition,
            concurrency_level=concurrency_level,
        )
        timeouts = _Timeouts(
            greeting_s=setup.config.thresholds.calls.greeting_timeout_s,
            max_call_s=limiter.max_call_s(scenario),
        )
        try:
            outcome = await _execute_call(state, caller, setup, timeouts)
        except (TargetRefusedError, TargetAuthError):
            raise
        except Exception as exc:  # noqa: BLE001
            _log_failure(state.call_ref, exc)
            outcome = _Outcome("error", "invalid", _error_text(exc, state.call_id))

        files, upload_error = await _maybe_upload(state, caller, setup)
        outcome = _with_upload_error(outcome, upload_error)

        state.simulated = caller.about if isinstance(caller, SimulatedTexts) else None
        record = _build_record(state, scenario, outcome, files)
        await asyncio.to_thread(setup.store.save_call, record)
        return record
