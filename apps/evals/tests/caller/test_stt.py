"""Tests for shared service POST helper and Sarvam speech-to-text."""

from __future__ import annotations

import asyncio
import io
import time
import wave
from collections.abc import Iterator
from dataclasses import replace
from email.parser import BytesParser
from email.policy import default
from typing import Any

import httpx
import pytest
from loguru import logger

from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.services import Request, ServiceFailed, post
from apps.evals.caller.stt import open_stt
from apps.evals.common import storage as st
from apps.evals.tests.caller.place_call_helpers import RUN_ID, make_setup
from apps.evals.tests.common.test_target_client import FakeBackend
from apps.runtime.constants import websocket_sample_rate

pytestmark = pytest.mark.asyncio

KEY = "sarvam-SECRET-key-777"
SECRET_TEXT = "गुप्त-वाक्य-999"
STT_URL = "https://api.sarvam.ai/speech-to-text"
LABEL = "Sarvam speech-to-text"


def _sim_settings(**overrides: Any) -> Any:
    from apps.evals.common.config import SimulatedCallerSettings

    base: dict[str, Any] = {
        "stt_model": "saaras:v4", "llm_provider": "openai", "llm_model": "gpt-6-luna",
        "llm_reasoning_effort": "none", "llm_temperature": 0.7, "no_answer_s": 10.0,
    }
    return SimulatedCallerSettings(**(base | overrides))


def _setup(handler: Any, backend: FakeBackend | None = None) -> tuple[CallSetup, FakeBackend]:
    _, base, _ = make_setup("ws://127.0.0.1:9")
    used = backend if backend is not None else FakeBackend({"api_key": KEY})
    return replace(base, backend=used, transport=httpx.MockTransport(handler)), used


def _extcalls(setup: CallSetup) -> list[dict[str, Any]]:
    return list(setup.store.db[st.EXTCALLS].docs.values())


def _assert_no_leak(
    exc: BaseException, logs: list[str], records: list[dict[str, Any]], *extra: str
) -> None:
    for secret in (KEY, SECRET_TEXT, *extra):
        for blob in (str(exc), "\n".join(logs), str(records)):
            assert secret not in blob


def _parse_multipart(req: httpx.Request) -> tuple[dict[str, str], list[bytes]]:
    raw = f"Content-Type: {req.headers['content-type']}\r\n\r\n".encode() + req.content
    msg = BytesParser(policy=default).parsebytes(raw)
    fields: dict[str, str] = {}
    files: list[bytes] = []
    for part in msg.iter_parts():
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes)
        if part.get_filename() is not None:
            files.append(payload)
        else:
            name = part.get_param("name", header="content-disposition")
            assert isinstance(name, str)
            fields[name] = payload.decode("utf-8")
    return fields, files


def _read_wav(wav: bytes) -> tuple[int, int, int, bytes]:
    with wave.open(io.BytesIO(wav), "rb") as wf:
        return wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.readframes(wf.getnframes())


def _sample_req() -> Request:
    return Request(
        service="sarvam", data_type="bot_audio", label=LABEL, url=STT_URL,
        headers={"api-subscription-key": KEY}, bytes_out=128, body={"json": {"text": SECRET_TEXT}},
    )


@pytest.fixture(autouse=True)
def _org_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


@pytest.fixture
def logs() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lines.append, level="DEBUG")
    yield lines
    logger.remove(sink)


@pytest.mark.parametrize("run_id", [RUN_ID, None], ids=["with-run", "no-run"])
async def test_post_records_extcall_on_success(run_id: str | None) -> None:
    resp = httpx.Response(200, json={"transcript": SECRET_TEXT})
    setup, _ = _setup(lambda _: resp)
    assert await post(setup, run_id, _sample_req()) == {"transcript": SECRET_TEXT}
    (rec,) = _extcalls(setup)
    assert (rec["service"], rec["data_type"], rec["bytes_out"], rec["bytes_in"], rec["status"], rec["run_id"]) == (
        "sarvam", "bot_audio", 128, len(resp.content), "200", run_id,
    )
    assert KEY not in str(rec) and SECRET_TEXT not in str(rec)


@pytest.mark.parametrize(
    "first",
    [httpx.Response(429, text=f"slow {KEY}"), httpx.Response(503, text=f"down {KEY}"), httpx.ConnectError(f"refused {KEY}")],
    ids=["429", "503", "connect-error"],
)
async def test_post_retries_transient_once_and_succeeds(first: httpx.Response | Exception) -> None:
    times: list[float] = []

    def handler(_: httpx.Request) -> httpx.Response:
        times.append(time.monotonic())
        if len(times) == 1:
            if isinstance(first, Exception):
                raise first
            return first
        return httpx.Response(200, json={"ok": True})

    setup, _ = _setup(handler)
    assert await post(setup, RUN_ID, _sample_req()) == {"ok": True}
    assert len(times) == 2 and times[1] - times[0] >= 0.9
    records = _extcalls(setup)
    assert len(records) == 2 and records[-1]["status"] == "200"


@pytest.mark.parametrize(
    ("outcome", "expected_msg", "expected_attempts"),
    [
        (httpx.Response(429, text=f"limit {KEY} {SECRET_TEXT}"), f"{LABEL} failed: HTTP 429", 2),
        (httpx.Response(503, text=f"boom {KEY} {SECRET_TEXT}"), f"{LABEL} failed: HTTP 503", 2),
        (httpx.ConnectError(f"err {KEY} {SECRET_TEXT}"), f"{LABEL} failed: ConnectError", 2),
        (httpx.Response(400, text=f"bad {KEY} {SECRET_TEXT}"), f"{LABEL} failed: HTTP 400", 1),
        (httpx.Response(401, text=f"deny {KEY} {SECRET_TEXT}"), f"{LABEL} failed: HTTP 401", 1),
        (httpx.Response(200, text=f"not-json {KEY} {SECRET_TEXT}"), None, 1),
        (httpx.Response(200, json=[KEY, SECRET_TEXT]), None, 1),
    ],
    ids=["429", "503", "connect-error", "400", "401", "non-json-200", "non-object-200"],
)
async def test_post_failures_retry_policy_and_no_leak(
    logs: list[str], outcome: httpx.Response | Exception, expected_msg: str | None, expected_attempts: int
) -> None:
    attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    setup, _ = _setup(handler)
    with pytest.raises(ServiceFailed) as exc:
        await post(setup, RUN_ID, _sample_req())
    records = _extcalls(setup)
    assert attempts == expected_attempts and len(records) == expected_attempts
    if expected_msg is not None:
        assert str(exc.value) == expected_msg
    _assert_no_leak(exc.value, logs, records, "not-json")


@pytest.mark.parametrize("language", ["mr", "mr-IN"], ids=["short", "full"])
async def test_stt_request_wav_and_transcript(language: str) -> None:
    pcm = b"\x11\x22\x33\x44" * 200
    requests: list[httpx.Request] = []
    setup, _ = _setup(lambda r: (requests.append(r), httpx.Response(200, json={"transcript": "  नमस्कार शेतकरी  "}))[1])
    settings = _sim_settings()
    stt = await open_stt(settings, language, setup=setup, run_id=RUN_ID)
    assert await stt(pcm) == "नमस्कार शेतकरी"
    (req,) = requests
    assert req.method == "POST" and str(req.url) == STT_URL and req.headers["api-subscription-key"] == KEY
    fields, (wav_bytes,) = _parse_multipart(req)
    assert fields == {"model": settings.stt_model, "language_code": "mr-IN", "mode": "transcribe"}
    assert _read_wav(wav_bytes) == (1, 2, websocket_sample_rate(), pcm)
    (rec,) = _extcalls(setup)
    assert (rec["service"], rec["data_type"], rec["status"]) == ("sarvam", "bot_audio", "200")


async def test_stt_empty_audio_skips_request() -> None:
    requests: list[httpx.Request] = []
    setup, _ = _setup(lambda r: (requests.append(r), httpx.Response(200, json={"transcript": "x"}))[1])
    stt = await open_stt(_sim_settings(), "mr", setup=setup, run_id=RUN_ID)
    assert await stt(b"") == "" and requests == [] and _extcalls(setup) == []


@pytest.mark.parametrize("payload", [{}, {"transcript": None}, {"transcript": 42}], ids=["missing", "none", "int"])
async def test_stt_bad_transcript_fails(logs: list[str], payload: dict[str, Any]) -> None:
    setup, _ = _setup(lambda _: httpx.Response(200, json=payload))
    stt = await open_stt(_sim_settings(), "mr", setup=setup, run_id=RUN_ID)
    with pytest.raises(ServiceFailed) as exc:
        await stt(b"\x01\x02" * 40)
    _assert_no_leak(exc.value, logs, _extcalls(setup))


async def test_stt_long_audio_splits_at_quiet_gap_and_joins_in_order() -> None:
    rate = websocket_sample_rate()
    loud, quiet = b"\x00\x30" * rate, b"\x00\x00" * (rate // 2)  # 0.5 s gap at 25.0..25.5 s
    pcm = loud * 25 + quiet + loud * 8  # 33.5 s total (> 28 s)
    sent_pcms: list[bytes] = []

    async def handler(req: httpx.Request) -> httpx.Response:
        _, files = _parse_multipart(req)
        idx = len(sent_pcms)
        sent_pcms.append(_read_wav(files[0])[3])
        if idx == 0:
            await asyncio.sleep(0.05)
            return httpx.Response(200, json={"transcript": "पहिले"})
        return httpx.Response(200, json={"transcript": "दुसरे"})

    setup, _ = _setup(handler)
    stt = await open_stt(_sim_settings(), "mr", setup=setup, run_id=RUN_ID)
    assert await stt(pcm) == "पहिले दुसरे"
    assert len(sent_pcms) == 2 and all(len(c) <= 28 * rate * 2 for c in sent_pcms)
    assert b"".join(sent_pcms) == pcm
    assert 25.0 <= len(sent_pcms[0]) / (rate * 2) <= 25.5
