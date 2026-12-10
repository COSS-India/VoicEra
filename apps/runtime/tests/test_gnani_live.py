"""Exercise a Gnani voice turn over the browser WebSocket of a running VoicEra stack."""

import asyncio
import json
import os
import wave
from collections.abc import Iterator
from io import BytesIO

import httpx
import pytest
from pipecat.frames.protobufs import frames_pb2
from websockets.asyncio.client import ClientConnection, connect

from apps.runtime.constants import voice_server_ws_base

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_GNANI_INTEGRATION") != "1",
    reason="Opt in to live Gnani API calls with RUN_GNANI_INTEGRATION=1",
)


@pytest.fixture(scope="module")
def api() -> Iterator[httpx.Client]:
    base = os.getenv("API_BASE_URL", "http://localhost:8000/api/v1")
    with httpx.Client(base_url=base, timeout=45) as client:
        token = client.post(
            "/users/bot/token",
            headers={"X-API-Key": os.environ["INTERNAL_API_KEY"]},
            json={"org_id": os.environ["TEST_ORG_ID"]},
        )
        token.raise_for_status()
        client.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
        yield client


async def _send_question(ws: ClientConnection, wav: bytes) -> None:
    with wave.open(BytesIO(wav)) as source:
        rate = source.getframerate()
        assert (source.getnchannels(), source.getsampwidth()) == (1, 2)
        # Trailing silence gives the recognizer and the runtime VAD a turn boundary.
        pcm = source.readframes(source.getnframes()) + bytes(rate * 2)
    size = rate // 50 * 2  # 20 ms of mono PCM16 per frame
    loop = asyncio.get_running_loop()
    start = loop.time()
    for offset in range(0, len(pcm), size):
        frame = frames_pb2.Frame()
        frame.audio.audio = pcm[offset : offset + size]
        frame.audio.sample_rate = rate
        frame.audio.num_channels = 1
        await ws.send(frame.SerializeToString())
        await asyncio.sleep(max(0, start + (offset + size) / (2 * rate) - loop.time()))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language", "version", "question", "heard", "answer"),
    [
        ("en", "2.5", "What color is a ripe banana?", "banana", "yellow"),
        ("hi", "3.0", "भारत की राजधानी क्या है?", "राजधानी", "दिल्ली"),
    ],
)
async def test_browser_voice_turn(
    api: httpx.Client, language: str, version: str, question: str, heard: str, answer: str
) -> None:
    stt = {
        "provider": "gnani",
        "model": f"prisma-v{version}",
        "language": "indic-auto" if version == "3.0" else language,
    }
    tts = {"provider": "gnani", "model": f"timbre-v{version}", "language": language}
    preview = api.post(
        "/tts/preview", json={"tts_config": tts, "language": language, "text": question}
    )
    preview.raise_for_status()
    stack = {"stt_config": stt, "tts_config": tts, "llm_config": {"provider": "gnani"}}
    agent = api.post(
        "/agents",
        json={
            "name": f"Gnani integration test {language}",
            "agent_category": "websocket",
            "config": {
                "prompts": {
                    "system_prompt": "Answer briefly in the language of the question.",
                    "greeting_message": "Hello." if language == "en" else "नमस्ते।",
                },
                "language": {"primary": language},
                "models": {language: stack},
            },
        },
    )
    agent.raise_for_status()
    agent_id = agent.json()["agent_id"]
    try:
        base = voice_server_ws_base() or "ws://localhost:7860"
        url = f"{base}/agent/{os.environ['TEST_ORG_ID']}/{agent_id}"
        async with asyncio.timeout(60), connect(url) as ws:
            ready = frames_pb2.Frame()
            ready.message.data = json.dumps(
                {
                    "label": "rtvi-ai",
                    "id": "test",
                    "type": "client-ready",
                    "data": {"version": "2.0.0"},
                }
            )
            await ws.send(ready.SerializeToString())
            sent = False
            transcript, spoken = [], []
            audio = bytearray()
            while True:
                frame = frames_pb2.Frame.FromString(await ws.recv())
                if frame.HasField("audio") and transcript:
                    audio.extend(frame.audio.audio)
                if not frame.HasField("message"):
                    continue
                message = json.loads(frame.message.data)
                event, data = message["type"], message.get("data") or {}
                if event == "error":
                    pytest.fail(str(data))
                if event == "user-transcription" and data["final"]:
                    transcript.append(data["text"])
                if event == "bot-tts-text" and transcript:
                    spoken.append(data["text"])
                if event == "bot-stopped-speaking":
                    if sent and transcript:
                        break
                    if not sent:
                        sent = True
                        await _send_question(ws, preview.content)

            assert heard in " ".join(transcript).casefold()
            assert answer in " ".join(spoken).casefold()
            assert len(audio) >= 8000 and any(audio)
    finally:
        api.delete(f"/agents/{agent_id}").raise_for_status()
