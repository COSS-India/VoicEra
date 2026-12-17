#!/usr/bin/env python3
"""Replay 8 kHz call WAVs through a websocket agent and export per-turn results.

Designed for the Amul / Gujarati eval corpus (Kanav replay packs). Run inside the
runtime image on the compose network — see scripts/run-replay-eval.sh.
"""

from __future__ import annotations

import argparse
import asyncio
import audioop
import csv
import json
import os
import re
import sys
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import websockets
from loguru import logger
from pipecat.frames.frames import OutputAudioRawFrame
from pipecat.serializers.protobuf import ProtobufFrameSerializer

WEBSOCKET_SAMPLE_RATE = int(os.environ.get("WEBSOCKET_SAMPLE_RATE", "16000"))
CHUNK_MS = int(os.environ.get("REPLAY_CHUNK_MS", "20"))
TRAIL_SILENCE_S = float(os.environ.get("REPLAY_TRAIL_SILENCE_S", "2"))
GREETING_WAIT_S = float(os.environ.get("REPLAY_GREETING_WAIT_S", "6"))
POST_CLOSE_WAIT_S = float(os.environ.get("REPLAY_POST_CLOSE_WAIT_S", "3"))
CALL_TIMEOUT_S = float(os.environ.get("REPLAY_CALL_TIMEOUT_S", "900"))
TURN_BOT_WAIT_MIN_S = float(os.environ.get("REPLAY_TURN_BOT_WAIT_MIN_S", "12"))
TURN_BOT_WAIT_FACTOR = float(os.environ.get("REPLAY_TURN_BOT_WAIT_FACTOR", "6"))


@dataclass
class TurnClip:
    call_id: str
    turn: str
    duration_s: float
    path: Path


@dataclass
class TurnRow:
    replay_id: str
    voicera_call_id: str
    turn: str
    stt_text: str = ""
    llm_reply_text: str = ""
    stt_ttfb_ms: float | None = None
    llm_ttfb_ms: float | None = None
    tts_ttfb_ms: float | None = None
    user_speech_end_ts: float | None = None
    notes: str = ""


@dataclass
class CallResult:
    replay_id: str
    voicera_call_id: str
    duration_s: float
    ok: bool
    error: str = ""
    turns: list[TurnRow] = field(default_factory=list)


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def api_base() -> str:
    return _env("API_BASE_URL", "http://localhost:8000/api/v1").rstrip("/")


def ws_base() -> str:
    return _env("RUNTIME_WS_BASE", "ws://localhost:7860").rstrip("/")


async def mint_token(client: httpx.AsyncClient, org_id: str) -> str:
    key = _env("INTERNAL_API_KEY")
    if not key:
        raise RuntimeError("INTERNAL_API_KEY is required")
    r = await client.post(
        f"{api_base()}/users/bot/token",
        headers={"X-API-Key": key},
        json={"org_id": org_id},
    )
    r.raise_for_status()
    return r.json()["access_token"]


async def resolve_agent(
    client: httpx.AsyncClient, token: str, org_id: str, agent_name: str
) -> str:
    preset = _env("AGENT_ID")
    if preset:
        return preset
    r = await client.get(
        f"{api_base()}/agents",
        headers={"Authorization": f"Bearer {token}"},
    )
    r.raise_for_status()
    payload = r.json()
    items = payload if isinstance(payload, list) else payload.get("items", payload)
    for agent in items:
        if str(agent.get("name", "")).strip().lower() == agent_name.lower():
            return str(agent["agent_id"])
    raise RuntimeError(f"Agent not found: {agent_name!r}")


async def register_web_call(
    client: httpx.AsyncClient, token: str, agent_id: str
) -> str:
    r = await client.post(
        f"{api_base()}/calls/web",
        headers={"Authorization": f"Bearer {token}"},
        json={"agent_id": agent_id},
    )
    r.raise_for_status()
    return str(r.json()["call_id"])


def load_wav_pcm16_16k(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        rate = wf.getframerate()
        width = wf.getsampwidth()
        if width != 2:
            raise ValueError(f"{path}: expected 16-bit PCM, got width={width}")
        raw = wf.readframes(wf.getnframes())
    if channels > 1:
        raw = audioop.tomono(raw, width, 0.5, 0.5)
    if rate != WEBSOCKET_SAMPLE_RATE:
        raw, _ = audioop.ratecv(
            raw, width, 1, rate, WEBSOCKET_SAMPLE_RATE, None
        )
    return raw


async def drain_incoming(
    ws: websockets.WebSocketClientProtocol,
    stop: asyncio.Event,
    *,
    bot_done: asyncio.Event | None = None,
) -> None:
    """Drain server frames; optionally pulse ``bot_done`` on bot-tts-stopped."""
    serializer = ProtobufFrameSerializer()
    try:
        async for message in ws:
            if stop.is_set():
                break
            if isinstance(message, bytes):
                try:
                    frame = await serializer.deserialize(message)
                except Exception:
                    continue
                if bot_done is None:
                    continue
                msg = getattr(frame, "message", None) or getattr(frame, "data", None)
                if isinstance(msg, dict):
                    kind = str(msg.get("type") or "")
                elif isinstance(msg, str):
                    try:
                        payload = json.loads(msg)
                        kind = str(payload.get("type") or "")
                    except json.JSONDecodeError:
                        kind = ""
                else:
                    kind = ""
                if kind in {"bot-tts-stopped", "bot-stopped-speaking"}:
                    bot_done.set()
    except websockets.ConnectionClosed:
        pass


async def send_pcm_stream(
    ws: websockets.WebSocketClientProtocol,
    pcm: bytes,
    *,
    rate: float = 1.0,
) -> None:
    serializer = ProtobufFrameSerializer()
    bytes_per_sample = 2
    chunk_samples = max(1, int(WEBSOCKET_SAMPLE_RATE * CHUNK_MS / 1000))
    chunk_bytes = chunk_samples * bytes_per_sample
    interval = (CHUNK_MS / 1000.0) / max(rate, 0.05)
    offset = 0
    t0 = time.monotonic()
    while offset < len(pcm):
        block = pcm[offset : offset + chunk_bytes]
        if not block:
            break
        frame = OutputAudioRawFrame(
            audio=block,
            sample_rate=WEBSOCKET_SAMPLE_RATE,
            num_channels=1,
        )
        payload = await serializer.serialize(frame)
        if payload:
            await ws.send(payload)
        offset += chunk_bytes
        target = t0 + (offset / chunk_bytes) * interval
        delay = target - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)


async def send_silence(ws: websockets.WebSocketClientProtocol, seconds: float) -> None:
    bytes_per_sample = 2
    chunk_samples = max(1, int(WEBSOCKET_SAMPLE_RATE * CHUNK_MS / 1000))
    chunk_bytes = chunk_samples * bytes_per_sample
    silence_chunk = b"\x00" * chunk_bytes
    n_chunks = int(seconds * 1000 / CHUNK_MS)
    serializer = ProtobufFrameSerializer()
    for _ in range(n_chunks):
        frame = OutputAudioRawFrame(
            audio=silence_chunk,
            sample_rate=WEBSOCKET_SAMPLE_RATE,
            num_channels=1,
        )
        payload = await serializer.serialize(frame)
        if payload:
            await ws.send(payload)
        await asyncio.sleep(CHUNK_MS / 1000.0)


def turn_bot_wait_seconds(clip_duration_s: float) -> float:
    return max(TURN_BOT_WAIT_MIN_S, clip_duration_s * TURN_BOT_WAIT_FACTOR)


async def replay_call_turns(
    *,
    clips: list[TurnClip],
    replay_id: str,
    org_id: str,
    agent_id: str,
    playback_rate: float,
) -> CallResult:
    duration_s = sum(c.duration_s for c in clips)
    turn_labels = [c.turn for c in clips]
    result = CallResult(
        replay_id=replay_id,
        voicera_call_id="",
        duration_s=duration_s,
        ok=False,
    )

    async with httpx.AsyncClient(timeout=120.0) as client:
        token = await mint_token(client, org_id)
        call_id = await register_web_call(client, token, agent_id)
        result.voicera_call_id = call_id

    ws_url = f"{ws_base()}/agent/{org_id}/{agent_id}?call_id={call_id}"
    logger.info(
        "Replay {} ({} clips) → call_id={}",
        replay_id,
        len(clips),
        call_id,
    )

    stop_drain = asyncio.Event()
    try:
        async with websockets.connect(
            ws_url,
            max_size=None,
            open_timeout=60,
            close_timeout=30,
        ) as ws:
            drain_task = asyncio.create_task(drain_incoming(ws, stop_drain))
            await asyncio.sleep(GREETING_WAIT_S)
            for clip in clips:
                pcm = load_wav_pcm16_16k(clip.path)
                await send_pcm_stream(ws, pcm, rate=playback_rate)
                await send_silence(ws, TRAIL_SILENCE_S)
                wait_s = turn_bot_wait_seconds(clip.duration_s)
                logger.debug("Waiting {:.1f}s after {}", wait_s, clip.turn)
                await asyncio.sleep(wait_s)
            await send_silence(ws, TRAIL_SILENCE_S)
            stop_drain.set()
            drain_task.cancel()
            try:
                await drain_task
            except asyncio.CancelledError:
                pass
            await ws.close()
    except Exception as exc:
        result.error = str(exc)
        logger.exception("Replay failed {}", replay_id)
        return result

    await asyncio.sleep(POST_CLOSE_WAIT_S)

    async with httpx.AsyncClient(timeout=120.0) as client:
        token = await mint_token(client, org_id)
        try:
            result.turns = await collect_turn_rows(
                client,
                token,
                org_id,
                call_id,
                replay_id,
                result.error,
                turn_labels=turn_labels,
            )
            result.ok = not result.error and bool(result.turns)
        except Exception as exc:
            result.error = result.error or str(exc)
            result.ok = False
            logger.exception("Export failed for {} ({})", replay_id, call_id)

    return result


async def replay_one_wav(
    *,
    wav_path: Path,
    replay_id: str,
    org_id: str,
    agent_id: str,
    playback_rate: float,
) -> CallResult:
    duration_s = 0.0
    with wave.open(str(wav_path), "rb") as wf:
        duration_s = wf.getnframes() / float(wf.getframerate())

    result = CallResult(
        replay_id=replay_id,
        voicera_call_id="",
        duration_s=duration_s,
        ok=False,
    )

    async with httpx.AsyncClient(timeout=120.0) as client:
        token = await mint_token(client, org_id)
        call_id = await register_web_call(client, token, agent_id)
        result.voicera_call_id = call_id

    ws_url = f"{ws_base()}/agent/{org_id}/{agent_id}?call_id={call_id}"
    logger.info("Replay {} → call_id={} url={}", replay_id, call_id, ws_url)

    pcm = load_wav_pcm16_16k(wav_path)
    stop_drain = asyncio.Event()

    try:
        async with websockets.connect(
            ws_url,
            max_size=None,
            open_timeout=60,
            close_timeout=30,
        ) as ws:
            drain_task = asyncio.create_task(drain_incoming(ws, stop_drain))
            await asyncio.sleep(GREETING_WAIT_S)
            await send_pcm_stream(ws, pcm, rate=playback_rate)
            await send_silence(ws, TRAIL_SILENCE_S)
            await asyncio.sleep(2.0)
            stop_drain.set()
            drain_task.cancel()
            try:
                await drain_task
            except asyncio.CancelledError:
                pass
            await ws.close()
    except Exception as exc:
        result.error = str(exc)
        logger.exception("Replay failed {}", replay_id)
        return result

    await asyncio.sleep(POST_CLOSE_WAIT_S)

    async with httpx.AsyncClient(timeout=120.0) as client:
        token = await mint_token(client, org_id)
        try:
            result.turns = await collect_turn_rows(
                client,
                token,
                org_id,
                call_id,
                replay_id,
                result.error,
                turn_labels=None,
            )
            result.ok = not result.error and bool(result.turns)
        except Exception as exc:
            result.error = result.error or str(exc)
            result.ok = False
            logger.exception("Export failed for {} ({})", replay_id, call_id)

    return result


_TRANSCRIPT_LINE = re.compile(
    r"^\[(?P<ts>[^\]]+)\]\s*(?P<role>user|assistant):\s*(?P<text>.*)$",
    re.IGNORECASE,
)


async def _auth_get(
    client: httpx.AsyncClient,
    url: str,
    token_holder: list[str],
    org_id: str,
) -> httpx.Response:
    """GET with one JWT refresh on 401 (tokens expire during long replays)."""
    for attempt in range(2):
        r = await client.get(
            url,
            headers={"Authorization": f"Bearer {token_holder[0]}"},
        )
        if r.status_code == 401 and attempt == 0:
            token_holder[0] = await mint_token(client, org_id)
            continue
        return r
    return r


async def fetch_transcript_text(
    client: httpx.AsyncClient,
    token: str,
    org_id: str,
    call_id: str,
) -> list[tuple[str, str, str]]:
    token_holder = [token]
    r = await _auth_get(
        client,
        f"{api_base()}/calls/{call_id}/transcript",
        token_holder,
        org_id,
    )
    if r.status_code == 404:
        return []
    r.raise_for_status()
    lines: list[tuple[str, str, str]] = []
    for line in r.text.splitlines():
        m = _TRANSCRIPT_LINE.match(line.strip())
        if m:
            lines.append((m.group("ts"), m.group("role").lower(), m.group("text")))
    return lines


async def fetch_metrics(
    client: httpx.AsyncClient,
    token: str,
    org_id: str,
    call_id: str,
) -> dict[str, Any]:
    token_holder = [token]
    r = await _auth_get(
        client,
        f"{api_base()}/calls/{call_id}/metrics",
        token_holder,
        org_id,
    )
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return r.json()


def _stage_ms(breakdown: dict[str, Any], stage: str) -> float | None:
    for entry in breakdown.get("ttfb") or []:
        if entry.get("stage") == stage and entry.get("duration_secs") is not None:
            return float(entry["duration_secs"]) * 1000.0
    return None


async def collect_turn_rows(
    client: httpx.AsyncClient,
    token: str,
    org_id: str,
    call_id: str,
    replay_id: str,
    prior_error: str,
    *,
    turn_labels: list[str] | None,
) -> list[TurnRow]:
    transcript = await fetch_transcript_text(client, token, org_id, call_id)
    metrics = await fetch_metrics(client, token, org_id, call_id)
    breakdowns = (metrics.get("latencies") or {}).get("breakdowns") or []

    user_texts: list[str] = []
    assistant_texts: list[str] = []
    for _ts, role, text in transcript:
        if role == "user":
            user_texts.append(text)
        elif role == "assistant":
            assistant_texts.append(text)

    if user_texts and len(assistant_texts) == len(user_texts) + 1:
        assistant_replies = assistant_texts[1:]
    elif len(assistant_texts) >= len(user_texts):
        assistant_replies = assistant_texts[-len(user_texts) :]
    else:
        assistant_replies = assistant_texts

    labels = turn_labels or [f"t{i + 1:02d}" for i in range(len(user_texts))]
    n = max(len(labels), len(user_texts), len(assistant_replies), len(breakdowns))
    rows: list[TurnRow] = []
    for i in range(n):
        bd = breakdowns[i] if i < len(breakdowns) else {}
        rows.append(
            TurnRow(
                replay_id=replay_id,
                voicera_call_id=call_id,
                turn=labels[i] if i < len(labels) else f"t{i + 1:02d}",
                stt_text=user_texts[i] if i < len(user_texts) else "",
                llm_reply_text=assistant_replies[i] if i < len(assistant_replies) else "",
                stt_ttfb_ms=_stage_ms(bd, "stt"),
                llm_ttfb_ms=_stage_ms(bd, "llm"),
                tts_ttfb_ms=_stage_ms(bd, "tts"),
                user_speech_end_ts=bd.get("user_turn_start_time"),
                notes=prior_error,
            )
        )
    return rows


def read_user_turns(corpus: Path) -> dict[str, list[TurnClip]]:
    turns_dir = corpus / "user_turns"
    manifest = turns_dir / "manifest.csv"
    if not manifest.is_file():
        raise FileNotFoundError(manifest)
    by_call: dict[str, list[TurnClip]] = {}
    with manifest.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            call_id = (row.get("id") or "").strip()
            turn = (row.get("turn") or "").strip()
            if not call_id or not turn:
                continue
            dur = float(row.get("duration_s") or 0)
            wav = turns_dir / f"{call_id}_{turn}.wav"
            if not wav.is_file():
                logger.warning("Missing clip {}", wav)
                continue
            by_call.setdefault(call_id, []).append(
                TurnClip(call_id=call_id, turn=turn, duration_s=dur, path=wav)
            )
    for clips in by_call.values():
        clips.sort(key=lambda c: c.turn)
    return by_call


def read_manifest(corpus: Path) -> list[tuple[str, float]]:
    manifest = corpus / "manifest.csv"
    if not manifest.is_file():
        raise FileNotFoundError(manifest)
    rows: list[tuple[str, float]] = []
    with manifest.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rid = (row.get("id") or "").strip()
            if not rid:
                continue
            dur = float(row.get("duration_s") or 0)
            rows.append((rid, dur))
    return rows


def write_results(out_dir: Path, all_rows: list[TurnRow], summary: list[CallResult]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    turns_path = out_dir / "turns.csv"
    with turns_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "id",
                "turn",
                "voicera_call_id",
                "stt_text",
                "llm_reply_text",
                "user_speech_end_ts",
                "llm_first_token_ms",
                "first_audio_ms",
                "stt_ttfb_ms",
                "notes",
            ]
        )
        for row in all_rows:
            w.writerow(
                [
                    row.replay_id,
                    row.turn,
                    row.voicera_call_id,
                    row.stt_text,
                    row.llm_reply_text,
                    row.user_speech_end_ts,
                    row.llm_ttfb_ms,
                    row.tts_ttfb_ms,
                    row.stt_ttfb_ms,
                    row.notes,
                ]
            )

    summary_path = out_dir / "calls_summary.json"
    summary_path.write_text(
        json.dumps(
            [
                {
                    "replay_id": c.replay_id,
                    "voicera_call_id": c.voicera_call_id,
                    "duration_s": c.duration_s,
                    "ok": c.ok,
                    "error": c.error,
                    "turn_count": len(c.turns),
                }
                for c in summary
            ],
            indent=2,
        ),
        encoding="utf-8",
    )
    logger.info("Wrote {} and {}", turns_path, summary_path)


def load_prior_results(out_dir: Path) -> tuple[list[CallResult], list[TurnRow]]:
    summary: list[CallResult] = []
    summary_path = out_dir / "calls_summary.json"
    if summary_path.is_file():
        raw = json.loads(summary_path.read_text(encoding="utf-8"))
        for item in raw:
            summary.append(
                CallResult(
                    replay_id=str(item.get("replay_id", "")),
                    voicera_call_id=str(item.get("voicera_call_id", "")),
                    duration_s=float(item.get("duration_s") or 0),
                    ok=bool(item.get("ok")),
                    error=str(item.get("error") or ""),
                    turns=[],
                )
            )

    rows: list[TurnRow] = []
    turns_path = out_dir / "turns.csv"
    if turns_path.is_file():
        with turns_path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(
                    TurnRow(
                        replay_id=(row.get("id") or "").strip(),
                        voicera_call_id=(row.get("voicera_call_id") or "").strip(),
                        turn=(row.get("turn") or "").strip(),
                        stt_text=row.get("stt_text") or "",
                        llm_reply_text=row.get("llm_reply_text") or "",
                        stt_ttfb_ms=_parse_float(row.get("stt_ttfb_ms")),
                        llm_ttfb_ms=_parse_float(row.get("llm_first_token_ms")),
                        tts_ttfb_ms=_parse_float(row.get("first_audio_ms")),
                        user_speech_end_ts=_parse_float(row.get("user_speech_end_ts")),
                        notes=row.get("notes") or "",
                    )
                )
    return summary, rows


def _parse_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def completed_replay_ids(summary: list[CallResult]) -> set[str]:
    return {
        c.replay_id
        for c in summary
        if c.ok and c.voicera_call_id and c.replay_id
    }


async def list_web_calls_since(
    client: httpx.AsyncClient,
    token: str,
    org_id: str,
    *,
    agent_id: str,
    created_after: str,
) -> list[dict[str, Any]]:
    """Paginate org call logs (web) for backfill export."""
    token_holder = [token]
    out: list[dict[str, Any]] = []
    offset = 0
    page = 200
    while True:
        after = quote(created_after, safe="")
        qs = (
            f"limit={page}&offset={offset}"
            f"&agent_id={agent_id}&call_type=web&created_after={after}"
        )
        url = f"{api_base()}/calls/org/{org_id}?{qs}"
        r = await _auth_get(client, url, token_holder, org_id)
        r.raise_for_status()
        payload = r.json()
        batch = payload.get("calls") or []
        if not batch:
            break
        out.extend(batch)
        total = int(payload.get("total") or 0)
        offset += len(batch)
        if offset >= total or len(batch) < page:
            break
    out.sort(key=lambda c: str(c.get("created_at") or ""))
    return out


async def export_existing_call(
    client: httpx.AsyncClient,
    org_id: str,
    replay_id: str,
    voicera_call_id: str,
    *,
    turn_labels: list[str] | None,
    duration_s: float,
) -> CallResult:
    result = CallResult(
        replay_id=replay_id,
        voicera_call_id=voicera_call_id,
        duration_s=duration_s,
        ok=False,
    )
    token = await mint_token(client, org_id)
    try:
        result.turns = await collect_turn_rows(
            client,
            token,
            org_id,
            voicera_call_id,
            replay_id,
            "",
            turn_labels=turn_labels,
        )
        result.ok = bool(result.turns)
    except Exception as exc:
        result.error = str(exc)
        logger.exception("Backfill export failed for {} ({})", replay_id, voicera_call_id)
    return result


async def run_export_only(args: argparse.Namespace, agent_id: str) -> int:
    by_call = read_user_turns(args.corpus)
    call_ids = sorted(by_call)
    if args.ids:
        want = set(args.ids)
        call_ids = [c for c in call_ids if c in want]
    if args.offset:
        call_ids = call_ids[args.offset :]
    if args.limit > 0:
        call_ids = call_ids[: args.limit]

    started_after = _env("REPLAY_BACKFILL_AFTER")
    if not started_after:
        meta = args.out / "run_meta.json"
        if meta.is_file():
            started_after = json.loads(meta.read_text(encoding="utf-8")).get(
                "started_at", ""
            )
    if not started_after:
        raise RuntimeError(
            "export-only needs run_meta.json started_at or REPLAY_BACKFILL_AFTER"
        )

    summary, all_rows = load_prior_results(args.out)
    done = completed_replay_ids(summary)
    by_replay: dict[str, CallResult] = {c.replay_id: c for c in summary}

    async with httpx.AsyncClient(timeout=120.0) as client:
        token = await mint_token(client, args.org_id)
        logs = await list_web_calls_since(
            client,
            token,
            args.org_id,
            agent_id=agent_id,
            created_after=started_after,
        )
        logger.info(
            "export-only: {} API web calls since {}, mapping {} replay ids",
            len(logs),
            started_after,
            len(call_ids),
        )
        n = min(len(logs), len(call_ids))
        for i in range(n):
            replay_id = call_ids[i]
            if args.resume and replay_id in done:
                logger.debug("Skip export {} (already done)", replay_id)
                continue
            log = logs[i]
            call_id = str(log.get("call_id") or "")
            if not call_id:
                continue
            clips = by_call[replay_id]
            labels = [c.turn for c in clips]
            dur = sum(c.duration_s for c in clips)
            result = await export_existing_call(
                client,
                args.org_id,
                replay_id,
                call_id,
                turn_labels=labels,
                duration_s=dur,
            )
            by_replay[replay_id] = result
            all_rows = [r for r in all_rows if r.replay_id != replay_id]
            all_rows.extend(result.turns)
            summary = list(by_replay.values())
            summary.sort(key=lambda c: c.replay_id)
            write_results(args.out, all_rows, summary)
            logger.info(
                "Exported {} ok={} turns={}",
                replay_id,
                result.ok,
                len(result.turns),
            )

    ok_count = sum(1 for c in summary if c.ok)
    logger.info("Export finished {}/{} calls OK", ok_count, len(summary))
    return 0 if ok_count == len(call_ids) else 2


async def async_main() -> int:
    parser = argparse.ArgumentParser(description="Replay WAV corpus through websocket agent")
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path(_env("REPLAY_CORPUS", "/corpus")),
        help="Directory with manifest.csv and audio/",
    )
    parser.add_argument("--org-id", default=_env("ORG_ID", "9a128b"))
    parser.add_argument("--agent-name", default=_env("AGENT_NAME", "amul-testing"))
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(_env("REPLAY_OUT", "/corpus/voicera-inference")),
    )
    parser.add_argument("--limit", type=int, default=int(_env("REPLAY_LIMIT", "0")))
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--ids", nargs="*", help="Only these replay ids (e.g. call_001)")
    parser.add_argument(
        "--rate",
        type=float,
        default=float(_env("REPLAY_PLAYBACK_RATE", "1.0")),
        help="Playback speed (1.0 = real time)",
    )
    parser.add_argument(
        "--mode",
        choices=("turns", "full"),
        default=_env("REPLAY_MODE", "turns"),
        help="turns=user_turns/ clips (default); full=entire call WAV",
    )
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Skip websocket replay; export transcripts/metrics for web calls since run_meta",
    )
    parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Skip replay ids already marked ok in calls_summary.json (default: on)",
    )
    args = parser.parse_args()

    async with httpx.AsyncClient(timeout=120.0) as client:
        token = await mint_token(client, args.org_id)
        agent_id = await resolve_agent(client, token, args.org_id, args.agent_name)

    if args.export_only:
        return await run_export_only(args, agent_id)

    summary, all_rows = load_prior_results(args.out)
    done_ids = completed_replay_ids(summary) if args.resume else set()
    by_replay: dict[str, CallResult] = {c.replay_id: c for c in summary}

    if args.mode == "turns":
        by_call = read_user_turns(args.corpus)
        call_ids = sorted(by_call)
        if args.ids:
            want = set(args.ids)
            call_ids = [c for c in call_ids if c in want]
        if args.offset:
            call_ids = call_ids[args.offset :]
        if args.limit > 0:
            call_ids = call_ids[: args.limit]

        clip_count = sum(len(by_call[c]) for c in call_ids)
        logger.info(
            "Starting replay (turns mode): {} calls, {} clips, org={}, agent={} ({})",
            len(call_ids),
            clip_count,
            args.org_id,
            args.agent_name,
            agent_id,
        )

        for replay_id in call_ids:
            if replay_id in done_ids:
                logger.info("Skip {} (already exported)", replay_id)
                continue
            clips = by_call[replay_id]
            dur = sum(c.duration_s for c in clips)
            t0 = time.monotonic()
            try:
                result = await asyncio.wait_for(
                    replay_call_turns(
                        clips=clips,
                        replay_id=replay_id,
                        org_id=args.org_id,
                        agent_id=agent_id,
                        playback_rate=args.rate,
                    ),
                    timeout=CALL_TIMEOUT_S,
                )
            except asyncio.TimeoutError:
                result = CallResult(
                    replay_id=replay_id,
                    voicera_call_id="",
                    duration_s=dur,
                    ok=False,
                    error=f"timeout after {CALL_TIMEOUT_S}s",
                )
            by_replay[replay_id] = result
            all_rows = [r for r in all_rows if r.replay_id != replay_id]
            all_rows.extend(result.turns)
            summary = sorted(by_replay.values(), key=lambda c: c.replay_id)
            write_results(args.out, all_rows, summary)
            elapsed = time.monotonic() - t0
            logger.info(
                "Done {} ok={} turns={} elapsed={:.1f}s",
                replay_id,
                result.ok,
                len(result.turns),
                elapsed,
            )
    else:
        audio_dir = args.corpus / "audio"
        if not audio_dir.is_dir():
            logger.error("Missing audio dir: {}", audio_dir)
            return 1

        manifest = read_manifest(args.corpus)
        if args.ids:
            want = set(args.ids)
            manifest = [(i, d) for i, d in manifest if i in want]
        if args.offset:
            manifest = manifest[args.offset :]
        if args.limit > 0:
            manifest = manifest[: args.limit]

        logger.info(
            "Starting replay (full mode): {} calls, org={}, agent={} ({})",
            len(manifest),
            args.org_id,
            args.agent_name,
            agent_id,
        )

        for replay_id, dur in manifest:
            if replay_id in done_ids:
                logger.info("Skip {} (already exported)", replay_id)
                continue
            wav = audio_dir / f"{replay_id}.wav"
            if not wav.is_file():
                logger.warning("Skip missing {}", wav)
                by_replay[replay_id] = CallResult(
                    replay_id=replay_id,
                    voicera_call_id="",
                    duration_s=dur,
                    ok=False,
                    error=f"missing wav: {wav.name}",
                )
                summary = sorted(by_replay.values(), key=lambda c: c.replay_id)
                write_results(args.out, all_rows, summary)
                continue

            t0 = time.monotonic()
            try:
                result = await asyncio.wait_for(
                    replay_one_wav(
                        wav_path=wav,
                        replay_id=replay_id,
                        org_id=args.org_id,
                        agent_id=agent_id,
                        playback_rate=args.rate,
                    ),
                    timeout=CALL_TIMEOUT_S,
                )
            except asyncio.TimeoutError:
                result = CallResult(
                    replay_id=replay_id,
                    voicera_call_id="",
                    duration_s=dur,
                    ok=False,
                    error=f"timeout after {CALL_TIMEOUT_S}s",
                )
            by_replay[replay_id] = result
            all_rows = [r for r in all_rows if r.replay_id != replay_id]
            all_rows.extend(result.turns)
            summary = sorted(by_replay.values(), key=lambda c: c.replay_id)
            write_results(args.out, all_rows, summary)
            elapsed = time.monotonic() - t0
            logger.info(
                "Done {} ok={} turns={} elapsed={:.1f}s",
                replay_id,
                result.ok,
                len(result.turns),
                elapsed,
            )
    ok_count = sum(1 for c in summary if c.ok)
    logger.info("Finished {}/{} calls OK", ok_count, len(summary))
    return 0 if ok_count == len(summary) else 2


def main() -> None:
    try:
        raise SystemExit(asyncio.run(async_main()))
    except KeyboardInterrupt:
        raise SystemExit(130)


if __name__ == "__main__":
    main()