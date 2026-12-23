#!/usr/bin/env python3
"""Instant stand-ins for STT, TTS and the LLM, to load-test the runtime alone.

Speaks the same protocols the runtime uses, on one port:

  WS   /v1/asr/ws            Indic Nemotron streaming STT: "ready" on connect,
                             interim text once a stream has had ~0.5 s of speech
                             (MinWords needs a few words to start a turn), a
                             final ~STT_FINAL_MS after each flush_eos
  WS   /v1/realtime          OpenAI Realtime transcription (Bodhan indic-transcribe-
                             realtime): session.created/updated, a delta after ~0.5 s
                             of speech, completed ~STT_FINAL_MS after each commit
  POST /v1/audio/speech      OpenAI speech: raw 24 kHz PCM, x-sample-rate header,
                             first audio after TTS_TTFB_MS, then faster than real time.
                             A streamed WAV instead for model IndicSpeak-v2 (Bodhan)
  POST /v1/chat/completions  OpenAI chat, streamed (SSE) or not; a fixed short reply
  GET  /v1/models, /health

Nothing is transcribed, synthesised or generated, so the models can never be the
bottleneck: whatever limits the calls is the runtime, the API, or the network.

    python mock_models.py --port 8000 --procs 8
"""

import argparse
import asyncio
import audioop
import base64
import itertools
import json
import math
import multiprocessing as mp
import os
import struct
import time
import uuid

from aiohttp import WSMsgType, web

STT_FINAL_MS = float(os.getenv("STT_FINAL_MS", "120"))
TTS_TTFB_MS = float(os.getenv("TTS_TTFB_MS", "80"))
TTS_RTF = float(os.getenv("TTS_RTF", "0.25"))  # seconds of work per second of audio
LLM_TTFT_MS = float(os.getenv("LLM_TTFT_MS", "150"))
LLM_TOKEN_MS = float(os.getenv("LLM_TOKEN_MS", "15"))
SPEECH_RMS = 300  # 16-bit RMS above which a chunk is speech

TTS_RATE = 24000
_TONE = b"".join(
    struct.pack("<h", int(3000 * math.sin(2 * math.pi * 180 * i / TTS_RATE)))
    for i in range(TTS_RATE)
)  # 1 s of a quiet tone, reused

FINALS = itertools.cycle(
    [
        "hi I wanted to know the status of my application",
        "can you tell me which documents I need to submit",
        "okay and how long does the whole process usually take",
        "is there any fee I have to pay for this",
        "what happens if I miss the deadline",
        "can I do this online or do I have to visit the office",
        "alright thank you that is very helpful",
    ]
)
COUNTS = {"stt_streams": 0, "stt_open": 0, "stt_finals": 0, "tts": 0, "llm": 0}
WAV_MODELS = {"IndicSpeak-v2"}
# Seconds of speech in each committed/flushed turn, as STT received it. Compared
# across caller frame sizes it shows whether turn edges get clipped.
TURN_SPEECH_MS: list[int] = []  # Bodhan answers with a streamed WAV, not bare PCM

REPLY = (
    "Sure, I can help with that. Your application is being processed, "
    "and you should hear back within five working days."
)


# ---------------------------------------------------------------- STT
async def asr_ws(request):
    ws = web.WebSocketResponse(max_msg_size=0, heartbeat=None)
    await ws.prepare(request)
    sid = str(uuid.uuid4())
    lang = request.query.get("language", "en")
    COUNTS["stt_streams"] += 1
    COUNTS["stt_open"] += 1
    await ws.send_json(
        {
            "session_id": sid,
            "status": "ready",
            "language": lang,
            "model_chunk_ms": 160,
            "wire_chunk_ms": 160,
            "expected_sample_rate": 16000,
        }
    )
    speech_s, interim_sent, text = 0.0, False, next(FINALS)
    async for msg in ws:
        if msg.type == WSMsgType.BINARY:
            if audioop.rms(msg.data, 2) > SPEECH_RMS:
                speech_s += len(msg.data) / 32000
                if speech_s > 0.5 and not interim_sent:
                    interim_sent = True
                    await ws.send_json(
                        {"session_id": sid, "text": " ".join(text.split()[:4]), "is_final": False}
                    )
        elif msg.type == WSMsgType.TEXT:
            try:
                d = json.loads(msg.data)
            except Exception:
                continue
            act = d.get("action")
            if act in ("flush_eos", "eos"):
                t0 = time.perf_counter()
                await asyncio.sleep(STT_FINAL_MS / 1000)
                final = text if speech_s > 0.3 else ""
                await ws.send_json(
                    {
                        "session_id": sid,
                        "text": final,
                        "is_final": True,
                        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                        "language": lang,
                    }
                )
                TURN_SPEECH_MS.append(round(speech_s * 1000))
                speech_s, interim_sent, text = 0.0, False, next(FINALS)
                COUNTS["stt_finals"] += 1
            elif act == "hello":
                await ws.send_json(
                    {"session_id": sid, "status": "hello_ack", "expected_sample_rate": 16000}
                )
            elif act == "set_language":
                lang = d.get("language", lang)
                await ws.send_json(
                    {"session_id": sid, "status": "language_updated", "language": lang}
                )
            elif act == "reset":
                await ws.send_json({"session_id": sid, "status": "session_reset"})
        elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
            break
    COUNTS["stt_open"] -= 1
    return ws


async def realtime_ws(request):
    """OpenAI Realtime transcription, as Bodhan serves it (no server VAD)."""
    ws = web.WebSocketResponse(max_msg_size=0, heartbeat=None)
    await ws.prepare(request)
    COUNTS["stt_streams"] += 1
    COUNTS["stt_open"] += 1
    await ws.send_json({"type": "session.created", "session": {"id": str(uuid.uuid4())}})
    speech_s, delta_sent, text, n = 0.0, False, next(FINALS), 0
    configured = False
    async for msg in ws:
        if msg.type != WSMsgType.TEXT:
            if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break
            continue
        try:
            d = json.loads(msg.data)
        except Exception:
            continue
        kind = d.get("type")
        if kind in ("input_audio_buffer.append", "input_audio_buffer.commit") and not configured:
            # Bodhan refuses audio before the session carries a language.
            await ws.send_json(
                {
                    "type": "error",
                    "error": {
                        "type": "invalid_request_error",
                        "code": "invalid_value",
                        "message": "send session.update with "
                        "audio.input.transcription.language before audio",
                    },
                }
            )
            await ws.close()
            break
        if kind == "input_audio_buffer.append":
            pcm = base64.b64decode(d.get("audio", ""))
            if pcm and audioop.rms(pcm, 2) > SPEECH_RMS:
                speech_s += len(pcm) / 48000  # 24 kHz, 16-bit
                if speech_s > 0.5 and not delta_sent:
                    delta_sent = True
                    await ws.send_json(
                        {
                            "type": "conversation.item.input_audio_transcription.delta",
                            "item_id": f"item_{n}",
                            "delta": " ".join(text.split()[:4]),
                        }
                    )
        elif kind == "input_audio_buffer.commit":
            item = f"item_{n}"
            await ws.send_json({"type": "input_audio_buffer.committed", "item_id": item})
            await asyncio.sleep(STT_FINAL_MS / 1000)
            await ws.send_json(
                {
                    "type": "conversation.item.input_audio_transcription.completed",
                    "item_id": item,
                    "transcript": text if speech_s > 0.3 else "",
                }
            )
            COUNTS["stt_finals"] += 1
            TURN_SPEECH_MS.append(round(speech_s * 1000))
            speech_s, delta_sent, text, n = 0.0, False, next(FINALS), n + 1
        elif kind == "input_audio_buffer.clear":
            speech_s, delta_sent = 0.0, False
        elif kind == "session.update":
            configured = True
            await ws.send_json({"type": "session.updated", "session": d.get("session", {})})
    COUNTS["stt_open"] -= 1
    return ws


def _wav_header(rate: int) -> bytes:
    """A streaming WAV header: real fmt chunk, unknown (max) sizes."""
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    return (
        b"RIFF"
        + struct.pack("<I", 0xFFFFFFFF)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<I", 16)
        + fmt
        + b"data"
        + struct.pack("<I", 0xFFFFFFFF)
    )


# ---------------------------------------------------------------- TTS
async def speech(request):
    COUNTS["tts"] += 1
    body = await request.json()
    words = max(1, len(str(body.get("input", "")).split()))
    secs = max(0.6, words * 0.33)
    total = int(secs * TTS_RATE) * 2
    wav = body.get("model") in WAV_MODELS
    headers = (
        {"Content-Type": "audio/wav"}
        if wav
        else {"Content-Type": "audio/pcm", "x-sample-rate": str(TTS_RATE)}
    )
    resp = web.StreamResponse(status=200, headers=headers)
    await resp.prepare(request)
    await asyncio.sleep(TTS_TTFB_MS / 1000)
    if wav:
        await resp.write(_wav_header(TTS_RATE))
    chunk = TTS_RATE // 10 * 2  # 100 ms of audio per write
    sent = 0
    while sent < total:
        n = min(chunk, total - sent)
        off = sent % len(_TONE)
        piece = (_TONE[off:] + _TONE)[:n]
        await resp.write(piece)
        sent += n
        await asyncio.sleep(0.1 * TTS_RTF)
    await resp.write_eof()
    return resp


# ---------------------------------------------------------------- LLM
async def chat(request):
    COUNTS["llm"] += 1
    body = await request.json()
    model = body.get("model", "mock")
    cid = "chatcmpl-" + uuid.uuid4().hex[:12]
    words = REPLY.split(" ")
    usage = {
        "prompt_tokens": 500,
        "completion_tokens": len(words) + 4,
        "total_tokens": 504 + len(words),
    }
    if not body.get("stream"):
        await asyncio.sleep(LLM_TTFT_MS / 1000 + LLM_TOKEN_MS * len(words) / 1000)
        return web.json_response(
            {
                "id": cid,
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": REPLY},
                        "finish_reason": "stop",
                    }
                ],
                "usage": usage,
            }
        )
    resp = web.StreamResponse(
        status=200, headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    )
    await resp.prepare(request)

    async def ev(delta, finish=None):
        c = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        await resp.write(f"data: {json.dumps(c)}\n\n".encode())

    await asyncio.sleep(LLM_TTFT_MS / 1000)
    await ev({"role": "assistant", "content": ""})
    for i, w in enumerate(words):
        await ev({"content": (" " if i else "") + w})
        await asyncio.sleep(LLM_TOKEN_MS / 1000)
    await ev({}, "stop")
    if (body.get("stream_options") or {}).get("include_usage"):
        await resp.write(
            (
                "data: "
                + json.dumps(
                    {
                        "id": cid,
                        "object": "chat.completion.chunk",
                        "created": int(time.time()),
                        "model": model,
                        "choices": [],
                        "usage": usage,
                    }
                )
                + "\n\n"
            ).encode()
        )
    await resp.write(b"data: [DONE]\n\n")
    await resp.write_eof()
    return resp


async def models(_):
    return web.json_response(
        {
            "object": "list",
            "data": [
                {"id": m, "object": "model", "owned_by": "mock"}
                for m in ("maya2-native", "indic-nemotron", "gemma-4-26b-a4b")
            ],
        }
    )


async def health(_):
    return web.json_response({"status": "ok", "mock": True})


async def _report(app):
    async def loop():
        while True:
            await asyncio.sleep(30)
            turns = sorted(TURN_SPEECH_MS)
            TURN_SPEECH_MS.clear()
            speech = ""
            if turns:
                q = [turns[int((len(turns) - 1) * f)] for f in (0.1, 0.5, 0.9)]
                speech = f" turn_speech_ms n={len(turns)} p10={q[0]} p50={q[1]} p90={q[2]}"
            print(
                f"[mock pid {os.getpid()}] "
                + " ".join(f"{k}={v}" for k, v in COUNTS.items())
                + speech,
                flush=True,
            )

    app["reporter"] = asyncio.create_task(loop())


def make_app():
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.on_startup.append(_report)
    app.add_routes(
        [
            web.get("/v1/asr/ws", asr_ws),
            web.get("/v1/realtime", realtime_ws),
            web.post("/v1/audio/speech", speech),
            web.post("/v1/chat/completions", chat),
            web.get("/v1/models", models),
            web.get("/models", models),
            web.get("/health", health),
            web.get("/v1/health", health),
        ]
    )
    return app


def serve(port):
    web.run_app(make_app(), host="0.0.0.0", port=port, reuse_port=True, print=None, access_log=None)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument(
        "--procs", type=int, default=8, help="processes sharing the port (SO_REUSEPORT)"
    )
    a = ap.parse_args()
    print(
        f"mock models on :{a.port} with {a.procs} processes | stt final {STT_FINAL_MS:.0f} ms, "
        f"tts ttfb {TTS_TTFB_MS:.0f} ms rtf {TTS_RTF}, llm ttft {LLM_TTFT_MS:.0f} ms",
        flush=True,
    )
    procs = [mp.Process(target=serve, args=(a.port,), daemon=True) for _ in range(a.procs)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
