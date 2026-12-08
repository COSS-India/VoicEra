"""BE-8: runtime safeguards for sandbox shared-number (platform) calls.

- the 3-minute cap is always armed on platform calls, with a closing line
  spoken before it;
- provider-side recording is skipped on platform calls;
- a failing agent pipeline plays a provider-TTS apology and hangs up.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pipecat.frames.frames import TTSSpeakFrame

from apps.runtime.services import platform_fallback
from apps.runtime.services.pipecat import lifecycle as lifecycle_module
from apps.runtime.services.pipecat.duration_guard import (
    MAX_DURATION_END_REASON,
    configured_call_duration_seconds,
)
from apps.runtime.services.pipecat.lifecycle import SessionContext, run_with_lifecycle

# ---------------------------------------------------------------------------
# Duration cap
# ---------------------------------------------------------------------------


def test_platform_cap_is_armed_even_with_rate_limiting_off(monkeypatch):
    monkeypatch.delenv("RATE_LIMIT_ENABLED", raising=False)
    monkeypatch.delenv("SANDBOX_CALL_TIME_LIMIT_SECONDS", raising=False)
    assert configured_call_duration_seconds({}, "org-1") is None
    assert configured_call_duration_seconds({}, "org-1", platform_call=True) == 180


def test_platform_cap_ignores_exempt_list_and_longer_agent_timeout(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_EXEMPT_ORG_IDS", "org-1")
    behaviour = {"call_timeout_seconds": 900}
    assert configured_call_duration_seconds(behaviour, "org-1", platform_call=True) == 180


def test_platform_cap_keeps_a_shorter_agent_timeout(monkeypatch):
    behaviour = {"call_timeout_seconds": 60}
    assert configured_call_duration_seconds(behaviour, "org-1", platform_call=True) == 60


def test_platform_cap_follows_env(monkeypatch):
    monkeypatch.setenv("SANDBOX_CALL_TIME_LIMIT_SECONDS", "120")
    assert configured_call_duration_seconds({}, None, platform_call=True) == 120


# ---------------------------------------------------------------------------
# Closing line before the cap
# ---------------------------------------------------------------------------


class _Worker:
    def __init__(self) -> None:
        self.frames: list[Any] = []

    async def queue_frame(self, frame: Any) -> None:
        self.frames.append(frame)


class _Runner:
    def __init__(self, handle_sigint: bool = False) -> None:
        self.ended_reason: str | None = None
        self._shutdown = asyncio.Event()

    async def add_workers(self, *workers: Any) -> None:
        pass

    async def run(self) -> None:
        await self._shutdown.wait()

    async def end(self, reason: str | None = None) -> None:
        self.ended_reason = reason
        self._shutdown.set()


@pytest.fixture
def _backend(monkeypatch):
    monkeypatch.setattr(lifecycle_module, "WorkerRunner", _Runner)
    update_call = AsyncMock()
    monkeypatch.setattr(lifecycle_module.backend_client, "update_call", update_call)
    monkeypatch.setattr(
        lifecycle_module.backend_client, "notify_campaign_call_status", AsyncMock()
    )
    return update_call


def _ctx(**overrides: Any) -> SessionContext:
    values: dict[str, Any] = dict(
        org_id="org-1",
        call_id="call-1",
        session_label="test",
        finalize_call=True,
        agent_id="agent-1",
        sample_rate=8000,
        max_duration_seconds=0.15,
        closing_warning_seconds=0.1,
        closing_message="Wrapping up soon.",
    )
    values.update(overrides)
    return SessionContext(**values)


@pytest.mark.asyncio
async def test_closing_line_is_spoken_before_the_cap(_backend):
    worker = _Worker()
    await run_with_lifecycle(worker, _ctx())

    assert len(worker.frames) == 1
    assert isinstance(worker.frames[0], TTSSpeakFrame)
    assert worker.frames[0].text == "Wrapping up soon."
    assert _backend.await_args.args[2]["end_reason"] == MAX_DURATION_END_REASON


@pytest.mark.asyncio
async def test_no_closing_line_without_a_message(_backend):
    worker = _Worker()
    await run_with_lifecycle(worker, _ctx(closing_message=None))
    assert worker.frames == []


@pytest.mark.asyncio
async def test_no_closing_line_when_call_is_shorter_than_the_warning(_backend):
    worker = _Worker()
    await run_with_lifecycle(worker, _ctx(max_duration_seconds=0.05, closing_warning_seconds=1))
    assert worker.frames == []


# ---------------------------------------------------------------------------
# Provider recording is skipped on platform calls
# ---------------------------------------------------------------------------


def _platform_log(**overrides: Any) -> dict[str, Any]:
    log = {
        "call_id": "call-p1",
        "agent_id": "agent-1",
        "call_type": "outbound",
        "platform_telephony": True,
        "telephony_provider": "plivo",
    }
    log.update(overrides)
    return log


def _telephony_agent() -> dict[str, Any]:
    return {
        "agent_id": "agent-1",
        "org_id": "org-1",
        "agent_category": "telephony",
        "telephony": {"provider": "plivo"},
    }


@pytest.mark.parametrize("platform", [True, False])
@patch("apps.runtime.routes.telephony.asyncio.create_task")
@patch("apps.runtime.routes.telephony._start_provider_recording")
@patch("apps.runtime.routes.telephony.backend_client.update_call", new_callable=AsyncMock)
@patch("apps.runtime.routes.telephony.backend_client.get_call", new_callable=AsyncMock)
@patch("apps.runtime.routes.telephony.backend_client.get_agent", new_callable=AsyncMock)
def test_answer_records_only_non_platform_calls(
    get_agent_mock: AsyncMock,
    get_call_mock: AsyncMock,
    update_call: AsyncMock,
    start_recording: Any,
    create_task: Any,
    platform: bool,
    client: TestClient,
) -> None:
    get_agent_mock.return_value = _telephony_agent()
    get_call_mock.return_value = _platform_log(platform_telephony=platform)

    response = client.post(
        "/answer",
        params={"agent_id": "agent-1", "org_id": "org-1", "call_id": "call-p1"},
        data={"event": "answer", "CallUUID": "sid-1"},
    )

    assert response.status_code == 200
    assert start_recording.called is (not platform)
    # Platform calls stamp the answer time, which phone time is billed from.
    if platform:
        update_call.assert_awaited_once()
        call_id, org_id, patch_body = update_call.await_args.args
        assert (call_id, org_id) == ("call-p1", "org-1")
        assert set(patch_body) == {"answered_at_utc"}
    else:
        update_call.assert_not_awaited()


@patch("apps.runtime.routes.telephony.backend_client.update_call", new_callable=AsyncMock)
@patch("apps.runtime.routes.telephony.backend_client.get_call", new_callable=AsyncMock)
@patch("apps.runtime.routes.telephony.backend_client.get_agent", new_callable=AsyncMock)
def test_answer_still_streams_when_answer_stamp_fails(
    get_agent_mock: AsyncMock,
    get_call_mock: AsyncMock,
    update_call: AsyncMock,
    client: TestClient,
) -> None:
    get_agent_mock.return_value = _telephony_agent()
    get_call_mock.return_value = _platform_log()
    update_call.side_effect = RuntimeError("backend down")

    response = client.post(
        "/answer",
        params={"agent_id": "agent-1", "org_id": "org-1", "call_id": "call-p1"},
        data={"event": "answer"},
    )
    assert response.status_code == 200
    assert "<Stream" in response.text


# ---------------------------------------------------------------------------
# Fallback message when the agent pipeline fails
# ---------------------------------------------------------------------------

_START = {"event": "start", "start": {"callSid": "sid-1", "streamSid": "st-1"}}


@pytest.mark.parametrize("platform", [True, False])
@patch("apps.runtime.routes.agent.play_fallback_and_hangup", new_callable=AsyncMock)
@patch("apps.runtime.routes.agent.run_telephony_bot", new_callable=AsyncMock)
@patch("apps.runtime.routes.agent.backend_client.update_call", new_callable=AsyncMock)
@patch("apps.runtime.routes.agent.backend_client.get_call", new_callable=AsyncMock)
@patch("apps.runtime.routes.agent.backend_client.get_agent", new_callable=AsyncMock)
def test_pipeline_failure_plays_fallback_on_platform_calls_only(
    get_agent_mock: AsyncMock,
    get_call_mock: AsyncMock,
    _update_call: AsyncMock,
    run_bot: AsyncMock,
    fallback: AsyncMock,
    platform: bool,
    client: TestClient,
) -> None:
    get_agent_mock.return_value = _telephony_agent()
    get_call_mock.return_value = _platform_log(platform_telephony=platform)
    run_bot.side_effect = RuntimeError("TTS key invalid")

    with client.websocket_connect("/agent/org-1/agent-1?call_id=call-p1") as websocket:
        websocket.send_json(_START)
        try:
            websocket.receive_text()
        except Exception:
            pass

    assert run_bot.await_args.kwargs["platform_call"] is platform
    if platform:
        fallback.assert_awaited_once_with("org-1", "plivo", "sid-1")
    else:
        fallback.assert_not_awaited()


@pytest.mark.asyncio
async def test_fallback_speaks_then_hangs_up(monkeypatch):
    calls: list[tuple[str, str]] = []

    class _Client:
        async def speak_on_call(self, sid: str, text: str) -> bool:
            calls.append(("speak", sid))
            return True

        async def hangup_call(self, sid: str) -> bool:
            calls.append(("hangup", sid))
            return True

    monkeypatch.setattr(
        platform_fallback.backend_client,
        "get_provider_auth",
        AsyncMock(return_value={"auth_id": "a", "auth_token": "t"}),
    )
    monkeypatch.setattr(platform_fallback, "build_config", lambda *a, **k: object())
    monkeypatch.setattr(platform_fallback, "create_client", lambda cfg: _Client())
    monkeypatch.setattr(platform_fallback, "_speech_seconds", lambda text: 0)

    await platform_fallback.play_fallback_and_hangup("org-1", "plivo", "sid-9")

    assert calls == [("speak", "sid-9"), ("hangup", "sid-9")]


@pytest.mark.asyncio
async def test_fallback_never_raises(monkeypatch):
    monkeypatch.setattr(
        platform_fallback.backend_client,
        "get_provider_auth",
        AsyncMock(side_effect=RuntimeError("backend down")),
    )
    await platform_fallback.play_fallback_and_hangup("org-1", "plivo", "sid-9")
    await platform_fallback.play_fallback_and_hangup("org-1", "plivo", "unknown")
