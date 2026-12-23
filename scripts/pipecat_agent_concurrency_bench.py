#!/usr/bin/env python3
"""Parallel Pipecat protobuf WebSocket load test (full runtime pipeline).

Each session: register web call → connect → client-ready → hear greeting →
send Hindi user audio (real-time PCM) → measure RTVI latencies.

Requires: pipecat-ai, websockets, httpx (same as apps/runtime).

Example:
  python scripts/pipecat_agent_concurrency_bench.py \\
    --runtime-ws ws://127.0.0.1:7860 \\
    --api http://127.0.0.1:8000/api/v1 \\
    --org 004827 --agent 0dd56adf-cb6b-4b01-aabb-343b923198e8 \\
    --parallel 10
"""
from __future__ import annotations

import argparse
import array
import asyncio
import contextlib
import json
import os
import statistics
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

try:
    import websockets
    from pipecat.frames.frames import (
        InputAudioRawFrame,
        InputTransportMessageFrame,
        OutputAudioRawFrame,
    )
    from pipecat.processors.frameworks.rtvi import models as RTVI
    from pipecat.serializers.protobuf import MessageFrame, ProtobufFrameSerializer
except ImportError as exc:
    raise SystemExit(
        "Install runtime deps: pip install pipecat-ai[websocket] websockets httpx"
    ) from exc

SAMPLE_RATE = 16000
CHUNK_S = 0.16
CHUNK_BYTES = int(SAMPLE_RATE * CHUNK_S) * 2
USER_PHRASE = "मुझे एक छोटी सी कहानी सुनाइए।"
DEFAULT_GATEWAY = "http://127.0.0.1:8100"


@dataclass
class PipelineTurnMetrics:
    """Same fields as dashboard Telemetry (call-metrics.ts)."""

    turn_number: int
    duration_secs: float | None = None
    was_interrupted: bool | None = None
    stt_ms: float | None = None
    llm_ttfb_ms: float | None = None
    tts_ms: float | None = None


@dataclass
class SessionMetrics:
    session_id: int
    call_id: str | None = None
    ok: bool = False
    error: str | None = None
    t0: float = 0.0
    bot_ready_s: float | None = None
    greeting_audio_s: float | None = None
    user_audio_start_s: float | None = None
    user_audio_end_s: float | None = None
    stt_final_s: float | None = None
    llm_first_s: float | None = None
    tts_first_audio_s: float | None = None
    bot_done_s: float | None = None
    stt_text: str | None = None
    pipeline_user_turn: PipelineTurnMetrics | None = None
    events: list[str] = field(default_factory=list)


def _entry_stage(entry: dict[str, Any]) -> str | None:
    stage = entry.get("stage")
    if stage in ("stt", "llm", "tts"):
        return stage
    proc = str(entry.get("processor") or "").split("#", 1)[0].upper()
    if proc.endswith("TTSSERVICE") or proc.endswith("TTS"):
        return "tts"
    if proc.endswith("STTSERVICE") or proc.endswith("STT"):
        return "stt"
    if proc.endswith("LLMSERVICE") or proc.endswith("LLM") or "LLM" in proc:
        return "llm"
    return None


def _ms_from_breakdown(breakdown: dict[str, Any], kind: str) -> float | None:
    for entry in breakdown.get("ttfb") or []:
        if not isinstance(entry, dict):
            continue
        if _entry_stage(entry) == kind:
            secs = entry.get("duration_secs")
            if isinstance(secs, (int, float)):
                return float(secs) * 1000.0
    return None


def parse_pipeline_metrics(payload: dict[str, Any]) -> list[PipelineTurnMetrics]:
    """Mirror frontend normalizeCallMetrics — user turns only for latency stats."""
    by_turn: dict[int, PipelineTurnMetrics] = {}
    for rec in payload.get("turns") or []:
        if not isinstance(rec, dict):
            continue
        n = int(rec.get("turn_number") or 0)
        if not n:
            continue
        t = by_turn.get(n) or PipelineTurnMetrics(turn_number=n)
        if "duration_secs" in rec:
            t.duration_secs = float(rec["duration_secs"])
        if "was_interrupted" in rec:
            t.was_interrupted = bool(rec["was_interrupted"])
        by_turn[n] = t

    breakdowns = (payload.get("latencies") or {}).get("breakdowns") or []
    for i, breakdown in enumerate(breakdowns):
        if not isinstance(breakdown, dict):
            continue
        n = i + 1
        t = by_turn.get(n) or PipelineTurnMetrics(turn_number=n)
        if breakdown.get("user_turn_start_time") is None:
            by_turn[n] = t
            continue
        t.stt_ms = _ms_from_breakdown(breakdown, "stt")
        t.llm_ttfb_ms = _ms_from_breakdown(breakdown, "llm")
        t.tts_ms = _ms_from_breakdown(breakdown, "tts")
        by_turn[n] = t

    user_turns = [
        t
        for t in sorted(by_turn.values(), key=lambda x: x.turn_number)
        if (payload.get("latencies") or {}).get("breakdowns")
        and t.turn_number - 1 < len(breakdowns)
        and isinstance(breakdowns[t.turn_number - 1], dict)
        and breakdowns[t.turn_number - 1].get("user_turn_start_time") is not None
    ]
    return user_turns


async def fetch_call_metrics(
    api: str, token: str, call_id: str, *, timeout_s: float = 20.0
) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout_s
    url = f"{api.rstrip('/')}/calls/{call_id}/metrics"
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=30) as client:
        while time.monotonic() < deadline:
            r = await client.get(url, headers=headers)
            if r.status_code == 200:
                return r.json()
            if r.status_code != 404:
                r.raise_for_status()
            await asyncio.sleep(0.4)
    return None


async def fetch_internal_token(api: str, org: str, internal_key: str) -> str:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{api.rstrip('/')}/users/bot/token",
            headers={"X-API-Key": internal_key},
            json={"org_id": org},
        )
        r.raise_for_status()
        return r.json()["access_token"]


async def register_web_call(
    api: str, token: str, agent_id: str
) -> str:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{api.rstrip('/')}/calls/web",
            headers={"Authorization": f"Bearer {token}"},
            json={"agent_id": agent_id},
        )
        r.raise_for_status()
        return str(r.json()["call_id"])


async def load_user_pcm(gateway: str, phrase: str) -> tuple[bytes, list[bytes]]:
    """Synthesize user phrase via gateway TTS (24 kHz → 16 kHz mic)."""
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.post(
            f"{gateway.rstrip('/')}/v1/audio/speech",
            json={
                "model": os.getenv("BENCH_USER_TTS_MODEL", "sanotts"),
                "input": phrase,
                "voice": os.getenv("BENCH_USER_TTS_VOICE", "hi-nano"),
                "response_format": "pcm",
                "language": os.getenv("BENCH_USER_TTS_LANGUAGE", "hi"),
            },
        )
        r.raise_for_status()
        pcm24 = r.content
    arr = array.array("h")
    arr.frombytes(pcm24[: len(pcm24) - len(pcm24) % 2])
    out = array.array("h")
    step = 24000 / SAMPLE_RATE
    pos = 0.0
    while int(pos) < len(arr):
        out.append(arr[int(pos)])
        pos += step
    pcm = out.tobytes()
    pcm += bytes((-len(pcm)) % CHUNK_BYTES)
    chunks = [pcm[i : i + CHUNK_BYTES] for i in range(0, len(pcm), CHUNK_BYTES)]
    return pcm, chunks


class ProtobufWsClient:
    def __init__(self) -> None:
        self._ser = ProtobufFrameSerializer()

    async def send_rtvi(self, ws, payload: dict) -> None:
        data = await self._ser.serialize(MessageFrame(data=json.dumps(payload)))
        if data is None:
            raise RuntimeError(f"cannot serialize RTVI message type={payload.get('type')}")
        await ws.send(data)

    async def send_audio_chunk(self, ws, chunk: bytes) -> None:
        # Protobuf serializer only encodes OutputAudioRawFrame on the wire.
        frame = OutputAudioRawFrame(
            audio=chunk, sample_rate=SAMPLE_RATE, num_channels=1
        )
        data = await self._ser.serialize(frame)
        if data:
            await ws.send(data)

    async def recv_frame(self, raw: bytes) -> Any:
        return await self._ser.deserialize(raw)


async def run_session(
    session_id: int,
    *,
    runtime_ws: str,
    api: str,
    token: str,
    agent_id: str,
    org_id: str,
    user_chunks: list[bytes],
    user_pcm_duration_s: float,
    session_timeout_s: float,
) -> SessionMetrics:
    m = SessionMetrics(session_id=session_id)
    m.t0 = time.monotonic()
    client = ProtobufWsClient()
    ws = None
    try:
        m.call_id = await register_web_call(api, token, agent_id)
        uri = (
            f"{runtime_ws.rstrip('/')}/agent/{org_id}/{agent_id}?call_id={m.call_id}"
        )

        bot_ready = asyncio.Event()
        greeting_done = asyncio.Event()
        user_sent = False
        user_turn_done = False
        saw_greeting_audio = False
        saw_user_stt_final = False
        saw_llm = False
        saw_response_audio = False

        async with websockets.connect(
            uri, max_size=8 * 1024 * 1024, open_timeout=60, ping_interval=20
        ) as ws:

            async def reader() -> None:
                nonlocal saw_greeting_audio, saw_user_stt_final, saw_llm, saw_response_audio
                async for raw in ws:
                    if not isinstance(raw, bytes):
                        continue
                    frame = await client.recv_frame(raw)
                    if frame is None:
                        continue
                    if isinstance(frame, (InputAudioRawFrame, OutputAudioRawFrame)):
                        now = time.monotonic() - m.t0
                        if not saw_greeting_audio and not user_sent:
                            m.greeting_audio_s = now
                            saw_greeting_audio = True
                            m.events.append(f"greeting_audio@{now:.2f}s")
                        elif user_turn_done and m.tts_first_audio_s is None:
                            m.tts_first_audio_s = now
                            saw_response_audio = True
                            m.events.append(f"tts_audio@{now:.2f}s")
                    if isinstance(frame, InputTransportMessageFrame):
                        msg = frame.message
                        if not isinstance(msg, dict):
                            continue
                        typ = str(msg.get("type") or "")
                        if typ == "bot-ready":
                            m.bot_ready_s = time.monotonic() - m.t0
                            bot_ready.set()
                            m.events.append(f"bot-ready@{m.bot_ready_s:.2f}s")
                        elif typ == "user-transcription":
                            data = msg.get("data") or {}
                            if data.get("final"):
                                if user_sent and m.stt_final_s is None:
                                    m.stt_final_s = time.monotonic() - m.t0
                                    m.stt_text = str(data.get("text") or "")
                                    saw_user_stt_final = True
                                    m.events.append(f"stt_final@{m.stt_final_s:.2f}s")
                        elif typ in ("bot-llm-text", "bot-tts-text"):
                            if user_turn_done and m.llm_first_s is None:
                                m.llm_first_s = time.monotonic() - m.t0
                                saw_llm = True
                                m.events.append(f"llm_text@{m.llm_first_s:.2f}s")
                        elif typ == "bot-tts-started":
                            if user_turn_done and m.tts_first_audio_s is None:
                                m.tts_first_audio_s = time.monotonic() - m.t0
                                saw_response_audio = True
                                m.events.append(
                                    f"tts_started@{m.tts_first_audio_s:.2f}s"
                                )
                        elif typ == "bot-stopped-speaking":
                            now = time.monotonic() - m.t0
                            if not user_sent:
                                greeting_done.set()
                                m.events.append(f"greeting_done@{now:.2f}s")
                            elif m.bot_done_s is None:
                                m.bot_done_s = now
                                m.events.append(f"bot_done@{m.bot_done_s:.2f}s")
                        elif typ == "error":
                            m.events.append(f"error:{msg}")

            read_task = asyncio.create_task(reader())

            ready_id = str(uuid.uuid4())
            await client.send_rtvi(
                ws,
                RTVI.Message(
                    type="client-ready",
                    id=ready_id,
                    data=RTVI.ClientReadyData(
                        version=RTVI.PROTOCOL_VERSION,
                        about=RTVI.AboutClientData(library="voicera-bench"),
                    ).model_dump(),
                ).model_dump(),
            )
            await asyncio.wait_for(bot_ready.wait(), timeout=90)

            # Wait until the greeting finishes so user audio is a real turn,
            # not a barge-in that drops pipeline TTFB on the metrics document.
            try:
                await asyncio.wait_for(greeting_done.wait(), timeout=30)
            except TimeoutError:
                await asyncio.sleep(1.0)
            await asyncio.sleep(0.2)

            m.user_audio_start_s = time.monotonic() - m.t0
            user_sent = True
            t_speech = time.monotonic()
            for i, ch in enumerate(user_chunks):
                target = t_speech + (i + 1) * CHUNK_S
                delay = target - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                await client.send_audio_chunk(ws, ch)
            m.user_audio_end_s = time.monotonic() - m.t0
            user_turn_done = True

            deadline = time.monotonic() + session_timeout_s
            # Wait until the bot finishes speaking (dashboard turn duration / interrupted flag).
            while time.monotonic() < deadline:
                if (
                    saw_user_stt_final
                    and saw_llm
                    and saw_response_audio
                    and m.bot_done_s is not None
                ):
                    break
                await asyncio.sleep(0.1)
            await asyncio.sleep(0.5)

            # Closing the WS finalizes the call and flushes CallMetrics (PUT).
            read_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await read_task

        if m.call_id:
            doc = await fetch_call_metrics(api, token, m.call_id)
            if doc:
                user_turns = parse_pipeline_metrics(doc)
                m.pipeline_user_turn = user_turns[-1] if user_turns else None

        m.ok = (
            m.bot_ready_s is not None
            and m.user_audio_end_s is not None
            and m.pipeline_user_turn is not None
            and m.pipeline_user_turn.stt_ms is not None
            and m.pipeline_user_turn.llm_ttfb_ms is not None
            and m.pipeline_user_turn.tts_ms is not None
        )
    except Exception as exc:
        m.error = f"{type(exc).__name__}: {exc}"[:240]
    return m


def _delta(m: SessionMetrics, end: float | None, start: float | None) -> float | None:
    if end is None or start is None:
        return None
    return round(end - start, 3)


def summarize_row(m: SessionMetrics) -> dict:
    pt = m.pipeline_user_turn
    return {
        "id": m.session_id,
        "call_id": (m.call_id or "")[:8],
        "ok": m.ok,
        "error": m.error,
        "turn": pt.turn_number if pt else None,
        "duration_s": pt.duration_secs if pt else None,
        "interrupted": pt.was_interrupted if pt else None,
        "stt_ms": round(pt.stt_ms, 1) if pt and pt.stt_ms is not None else None,
        "llm_ttfb_ms": round(pt.llm_ttfb_ms, 1)
        if pt and pt.llm_ttfb_ms is not None
        else None,
        "tts_1st_chunk_ms": round(pt.tts_ms, 1) if pt and pt.tts_ms is not None else None,
        "stt_snip": (m.stt_text or "")[:60],
    }


def _pstats(vals: list[float]) -> str:
    if not vals:
        return "n/a"
    ordered = sorted(vals)
    p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
    return (
        f"p50={statistics.median(vals):.0f}ms "
        f"p95={p95:.0f}ms max={max(vals):.0f}ms"
    )


def print_report(results: list[SessionMetrics]) -> None:
    ok = [r for r in results if r.ok]
    fail = [r for r in results if not r.ok]
    print(
        "\n=== Per session (pipeline TTFB — matches dashboard Telemetry) ===\n"
        "Turn | Duration (s) | Interrupted | STT (ms) | LLM TTFB (ms) | TTS 1st chunk (ms)"
    )
    for r in results:
        row = summarize_row(r)
        print(row)
    print(f"\nOK {len(ok)} / {len(results)}  failed {len(fail)}")
    if fail:
        for r in fail:
            print(f"  fail #{r.session_id}: {r.error} call_id={r.call_id}")

    def col(attr: str) -> list[float]:
        vals: list[float] = []
        for r in ok:
            pt = r.pipeline_user_turn
            if not pt:
                continue
            v = getattr(pt, attr, None)
            if isinstance(v, (int, float)):
                vals.append(float(v))
        return vals

    print("\n=== Aggregates (user turns with pipeline breakdown) ===")
    for attr, label in (
        ("stt_ms", "STT"),
        ("llm_ttfb_ms", "LLM TTFB"),
        ("tts_ms", "TTS 1st chunk"),
    ):
        vals = col(attr)
        if vals:
            print(f"{label}: {_pstats(vals)}")


async def main_async() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default=os.getenv("API_BASE_URL", "http://127.0.0.1:8000/api/v1"))
    p.add_argument("--gateway", default=os.getenv("GATEWAY_URL", DEFAULT_GATEWAY))
    p.add_argument("--runtime-ws", default=os.getenv("RUNTIME_WS", "ws://127.0.0.1:7860"))
    p.add_argument("--org", default=os.getenv("ORG_ID", "004827"))
    p.add_argument(
        "--agent",
        default=os.getenv(
            "AGENT_ID", "0dd56adf-cb6b-4b01-aabb-343b923198e8"
        ),
    )
    p.add_argument("--parallel", type=int, default=int(os.getenv("PARALLEL", "10")))
    p.add_argument("--internal-key", default=os.getenv("INTERNAL_API_KEY", ""))
    p.add_argument("--session-timeout", type=float, default=120.0)
    p.add_argument("--phrase", default=USER_PHRASE)
    args = p.parse_args()

    key = args.internal_key.strip()
    if not key:
        keyfile = os.path.expanduser("~/voice_era_repos/VoicEra/.env")
        if os.path.isfile(keyfile):
            for line in open(keyfile, encoding="utf-8"):
                if line.startswith("INTERNAL_API_KEY="):
                    key = line.split("=", 1)[1].strip().strip('"')
                    break
    if not key:
        print("Set INTERNAL_API_KEY", file=sys.stderr)
        return 2

    _, chunks = await load_user_pcm(args.gateway, args.phrase)
    user_dur = len(chunks) * CHUNK_S
    print(
        f"User clip: {user_dur:.2f}s  parallel={args.parallel}  agent={args.agent[:8]}…"
    )

    token = await fetch_internal_token(args.api, args.org, key)

    # Sequential warm-up (1 session)
    print("Warm-up: 1 session…")
    warm = await run_session(
        0,
        runtime_ws=args.runtime_ws,
        api=args.api,
        token=token,
        agent_id=args.agent,
        org_id=args.org,
        user_chunks=chunks,
        user_pcm_duration_s=user_dur,
        session_timeout_s=args.session_timeout,
    )
    print(summarize_row(warm))
    if not warm.ok:
        print("Warm-up failed; aborting.", warm.error)
        return 1

    print(f"\nLaunching {args.parallel} parallel sessions…")
    t0 = time.monotonic()
    results = await asyncio.gather(
        *[
            run_session(
                i + 1,
                runtime_ws=args.runtime_ws,
                api=args.api,
                token=token,
                agent_id=args.agent,
                org_id=args.org,
                user_chunks=chunks,
                user_pcm_duration_s=user_dur,
                session_timeout_s=args.session_timeout,
            )
            for i in range(args.parallel)
        ]
    )
    wall = time.monotonic() - t0
    print(f"Wall time for parallel batch: {wall:.1f}s")
    print_report(list(results))
    ok_count = sum(1 for r in results if r.ok)
    return 0 if ok_count >= args.parallel else 1


def main() -> None:
    raise SystemExit(asyncio.run(main_async()))


if __name__ == "__main__":
    main()