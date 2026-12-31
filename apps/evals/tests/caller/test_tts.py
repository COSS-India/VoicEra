"""Tests for Sarvam TTS used to speak scripted scenario text turns."""

from __future__ import annotations

import base64
import io
import json
import wave
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from loguru import logger

from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.scripted import ScriptedCaller
from apps.evals.caller.tts import SpeechFailed, open_tts
from apps.evals.common import storage as st
from apps.evals.contracts import Scenario
from apps.evals.tests.caller.place_call_helpers import (
    RUN_ID,
    load_scenario,
    make_setup,
)
from apps.evals.tests.caller.voice import voice
from apps.evals.tests.common.test_target_client import FakeBackend
from apps.providers.cloud.sarvam.catalog import TTS_ENDPOINT
from apps.runtime.services.backend import BackendError

pytestmark = pytest.mark.asyncio

KEY = "sarvam-SECRET-key-999"
TEXT = "नमस्कार शेतकरी भाऊ"
RATE = 16000


def _wav(pcm: bytes, fmt: tuple[int, int, int] = (1, 2, RATE)) -> bytes:
    channels, width, rate = fmt
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(width)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _sarvam_ok(wav: bytes) -> httpx.Response:
    encoded = base64.b64encode(wav).decode("ascii")
    return httpx.Response(200, json={"audios": [encoded]})


def _setup(
    handler: Any, backend: FakeBackend | None = None
) -> tuple[CallSetup, FakeBackend]:
    _, base, _ = make_setup("ws://127.0.0.1:9")
    used_backend = backend if backend is not None else FakeBackend({"api_key": KEY})
    setup = replace(
        base,
        backend=used_backend,
        transport=httpx.MockTransport(handler),
    )
    return setup, used_backend


def _extcalls(setup: CallSetup) -> list[dict[str, Any]]:
    return list(setup.store.db[st.EXTCALLS].docs.values())


def _assert_no_leak(
    exc: BaseException, logs: list[str], records: list[dict[str, Any]]
) -> None:
    blobs = (str(exc), "\n".join(logs), str(records))
    for secret in (KEY, TEXT):
        for blob in blobs:
            assert secret not in blob


@pytest.fixture(autouse=True)
def _org_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


@pytest.fixture
def logs() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lines.append, level="DEBUG")
    yield lines
    logger.remove(sink)


@pytest.mark.parametrize("language", ["mr", "mr-IN"], ids=["short", "full"])
async def test_success_request_and_pcm(language: str) -> None:
    pcm = b"\x01\x02\x03\x04" * 80
    wav = _wav(pcm)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _sarvam_ok(wav)

    setup, _ = _setup(handler)
    settings = setup.config.thresholds.caller
    speak = await open_tts(settings, language, setup=setup, run_id=RUN_ID)
    assert await speak(TEXT) == pcm

    assert len(requests) == 1
    req = requests[0]
    assert req.method == "POST"
    assert str(req.url) == TTS_ENDPOINT
    assert req.headers["api-subscription-key"] == KEY
    assert set(req.extensions["timeout"].values()) == {30.0}
    body = json.loads(req.content)
    assert body["text"] == TEXT
    assert body["model"] == settings.tts_model
    assert body["speaker"] == settings.tts_voice
    assert body["target_language_code"] == "mr-IN"
    assert body["speech_sample_rate"] == RATE


@pytest.mark.parametrize("run_id", [RUN_ID, None], ids=["with-run", "no-run"])
async def test_external_call_record(run_id: str | None) -> None:
    wav = _wav(b"\x01\x02" * 40)
    setup, _ = _setup(lambda _: _sarvam_ok(wav))
    speak = await open_tts(
        setup.config.thresholds.caller, "mr", setup=setup, run_id=run_id
    )
    await speak(TEXT)

    (rec,) = _extcalls(setup)
    assert rec["service"] == "sarvam"
    assert rec["data_type"] == "tts_text"
    assert rec["bytes_out"] == len(TEXT.encode("utf-8"))
    assert rec["bytes_in"] == len(wav)
    assert rec["status"] == "200"
    assert rec["run_id"] == run_id
    assert KEY not in str(rec) and TEXT not in str(rec)


@pytest.mark.parametrize(
    ("org", "auth"),
    [
        (None, {"api_key": KEY}),
        ("", {"api_key": KEY}),
        ("  ", {"api_key": KEY}),
        ("eval_org", BackendError(f"secret {KEY}")),
        ("eval_org", {}),
        ("eval_org", {"api_key": ""}),
        ("eval_org", {"api_key": None}),
        ("eval_org", {"other": KEY}),
    ],
    ids=[
        "org-unset",
        "org-empty",
        "org-blank",
        "backend-error",
        "auth-empty",
        "key-empty",
        "key-none",
        "wrong-key-field",
    ],
)
async def test_open_failures_do_not_leak(
    monkeypatch: pytest.MonkeyPatch,
    logs: list[str],
    org: str | None,
    auth: Any,
) -> None:
    if org is None:
        monkeypatch.delenv("EVAL_ORG_ID", raising=False)
    else:
        monkeypatch.setenv("EVAL_ORG_ID", org)
    setup, _ = _setup(lambda _: _sarvam_ok(_wav(b"\x00\x00")), FakeBackend(auth))
    with pytest.raises(SpeechFailed) as exc:
        await open_tts(setup.config.thresholds.caller, "mr", setup=setup, run_id=RUN_ID)
    _assert_no_leak(exc.value, logs, _extcalls(setup))


@pytest.mark.parametrize(
    "outcome",
    [
        httpx.Response(401, text=f"denied {KEY} {TEXT}"),
        httpx.Response(500, text=f"boom {KEY} {TEXT}"),
        httpx.ReadTimeout(f"slow {KEY} {TEXT}"),
        httpx.Response(200, text=f"not json {KEY} {TEXT}"),
        httpx.Response(200, json={"audios": []}),
        httpx.Response(200, json={"audios": ["!!!not-base64!!!"]}),
        httpx.Response(
            200, json={"audios": [base64.b64encode(b"not a wav").decode("ascii")]}
        ),
    ],
    ids=[
        "http-401",
        "http-500",
        "timeout",
        "non-json",
        "empty-audios",
        "bad-base64",
        "not-wav",
    ],
)
async def test_request_failures_do_not_leak(
    logs: list[str], outcome: httpx.Response | Exception
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    setup, _ = _setup(handler)
    speak = await open_tts(
        setup.config.thresholds.caller, "mr", setup=setup, run_id=RUN_ID
    )
    with pytest.raises(SpeechFailed) as exc:
        await speak(TEXT)
    records = _extcalls(setup)
    assert len(records) == 1
    _assert_no_leak(exc.value, logs, records)


@pytest.mark.parametrize(
    "fmt",
    [(1, 2, 8000), (2, 2, RATE), (1, 1, RATE)],
    ids=["wrong-rate", "stereo", "8-bit"],
)
async def test_wrong_wav_formats_fail(
    logs: list[str], fmt: tuple[int, int, int]
) -> None:
    wav = _wav(b"\x01\x02" * 80, fmt=fmt)
    setup, _ = _setup(lambda _: _sarvam_ok(wav))
    speak = await open_tts(
        setup.config.thresholds.caller, "mr", setup=setup, run_id=RUN_ID
    )
    with pytest.raises(SpeechFailed) as exc:
        await speak(TEXT)
    _assert_no_leak(exc.value, logs, _extcalls(setup))


async def test_key_read_once_for_several_texts() -> None:
    wav = _wav(b"\x01\x02" * 40)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _sarvam_ok(wav)

    setup, backend = _setup(handler)
    speak = await open_tts(
        setup.config.thresholds.caller, "mr", setup=setup, run_id=RUN_ID
    )
    for line in ("पहिले वाक्य", "दुसरे वाक्य", "तिसरे वाक्य"):
        assert await speak(line) == b"\x01\x02" * 40

    assert backend.calls == [("sarvam", "eval_org")]
    assert len(requests) == 3
    assert all(r.headers["api-subscription-key"] == KEY for r in requests)
    assert len(_extcalls(setup)) == 3


async def test_scripted_caller_prepare_end_to_end(tmp_path: Path) -> None:
    wav = _wav(voice(0.4))
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _sarvam_ok(wav)

    setup, _ = _setup(handler)
    settings = setup.config.thresholds.caller
    data = load_scenario().model_dump()
    data["turns"] = [{"text": TEXT, "start": "after_bot_stops"}]
    scenario = Scenario.model_validate(data)

    tts = await open_tts(settings, scenario.language, setup=setup, run_id=RUN_ID)
    caller = await ScriptedCaller.prepare(
        scenario, audio_root=tmp_path, settings=settings, tts=tts
    )
    assert len(requests) == 1
    assert len(caller._lines) == 1
    line = caller._lines[0]
    assert line.frames
    assert 0 <= line.first <= line.last < len(line.frames)
