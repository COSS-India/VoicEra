"""sanoTTS on the OpenAI speech endpoint (CPU-only, all packaged voices).

POST /v1/audio/speech   streams PCM while synthesizing
GET  /health            503 until ready
GET  /v1/voices         voice roster with languages
GET  /v1/languages      supported canonical language ids
GET  /v1/models         OpenAI-compatible single-model list
GET  /demo              simple browser demo
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Literal

import numpy as np
import uvicorn
from config import Config
from engine import SanottsEngine
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from voices_catalog import default_voice_for_language, supported_languages, voice_roster, voices_for_language

log = logging.getLogger("sanotts.server")

SAMPLE_RATE_DEFAULT = 24000
DEMO_PAGE = Path(__file__).resolve().parent / "static" / "demo.html"


class SpeechRequest(BaseModel):
    model: str | None = None
    input: str = Field(..., min_length=1, max_length=4000)
    voice: str | None = Field(
        None,
        description="sanoTTS voice id (e.g. hi-nano, heart-nano). If omitted, picks a default for `language`.",
    )
    language: str | None = Field(
        None,
        description="Canonical language id (hi, en, de, ...). Used when voice is omitted.",
    )
    response_format: Literal["pcm", "pcm_f32le"] = "pcm"
    speed: float = Field(
        1.0,
        ge=0.5,
        le=2.0,
        description="Mapped to sanoTTS duration_length_scale (>1 = slower).",
    )


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or Config.from_env()
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    os.makedirs(cfg.cache_dir, exist_ok=True)

    app = FastAPI(title="sanoTTS")
    engine = SanottsEngine(cache_dir=cfg.cache_dir, threads=cfg.threads)

    @app.on_event("startup")
    def _startup() -> None:
        engine.start()

    @app.get("/health")
    def health():
        body = {"status": "healthy" if engine.ready else "loading", "device": "cpu"}
        if not engine.ready:
            return JSONResponse(status_code=503, content={**body, "status": "loading"})
        return body

    @app.get("/v1/languages")
    def languages():
        langs = supported_languages()
        return {
            "object": "list",
            "data": [{"id": lang, "object": "language"} for lang in langs],
        }

    @app.get("/v1/voices")
    def voices(language: str | None = None):
        rows = voice_roster()
        if language:
            allowed = set(voices_for_language(language.lower()))
            rows = [r for r in rows if r["id"] in allowed]
        return {
            "object": "list",
            "data": [
                {
                    "id": r["id"],
                    "object": "voice",
                    "language": r["language"],
                    "sample_rate": r["sample_rate"],
                }
                for r in rows
            ],
            "default_by_language": {
                lang: default_voice_for_language(lang) for lang in supported_languages()
            },
        }

    @app.get("/v1/models")
    def models():
        return {
            "object": "list",
            "data": [{"id": cfg.model_name, "object": "model", "owned_by": "ampixa"}],
        }

    @app.get("/demo")
    def demo():
        if not DEMO_PAGE.is_file():
            return JSONResponse(status_code=404, content={"error": "demo page not found"})
        return FileResponse(DEMO_PAGE, media_type="text/html; charset=utf-8")

    @app.post("/v1/audio/speech")
    async def speech(req: SpeechRequest):
        voice = engine.resolve_voice(req.voice, req.language)
        if req.language:
            allowed = set(voices_for_language(req.language.lower()))
            if voice not in allowed and req.voice:
                return JSONResponse(
                    status_code=400,
                    content={
                        "error": {
                            "message": f"voice {voice!r} is not registered for language {req.language!r}",
                            "type": "invalid_request_error",
                        }
                    },
                )
        roster = {r["id"]: r for r in voice_roster()}
        sample_rate = roster.get(voice, {}).get("sample_rate", SAMPLE_RATE_DEFAULT)
        length_scale = 1.0 / req.speed if req.speed else 1.0
        to_int16 = req.response_format == "pcm"
        fmt = req.response_format

        async def stream():
            loop = asyncio.get_running_loop()
            audio, _sr = await loop.run_in_executor(
                None,
                lambda: engine.synthesize(
                    req.input, voice=voice, duration_length_scale=length_scale
                ),
            )
            audio = np.asarray(audio, dtype=np.float32)
            chunk_samples = 4096
            if to_int16:
                pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
                for start in range(0, len(pcm), chunk_samples):
                    yield pcm[start : start + chunk_samples].tobytes()
            else:
                for start in range(0, len(audio), chunk_samples):
                    yield audio[start : start + chunk_samples].astype(np.float32).tobytes()

        headers = {
            "X-Sample-Rate": str(sample_rate),
            "X-Audio-Format": fmt,
            "X-Channels": "1",
            "X-Voice": voice,
            "Cache-Control": "no-store",
        }
        if req.language:
            headers["X-Language"] = req.language
        return StreamingResponse(stream(), media_type="audio/pcm", headers=headers)

    return app


def main() -> None:
    cfg = Config.from_env()
    port = int(os.getenv("PORT", "8002"))
    uvicorn.run(create_app(cfg), host=cfg.host, port=port, log_level=cfg.log_level.lower())


if __name__ == "__main__":
    main()