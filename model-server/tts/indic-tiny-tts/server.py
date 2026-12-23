"""Indic Tiny TTS (Tamil) on the OpenAI speech endpoint (CPU / ONNX).

POST /v1/audio/speech   streams PCM after synthesizing
GET  /health            503 until ready
GET  /v1/voices         female / male
GET  /v1/languages      ta
GET  /v1/models         OpenAI-compatible single-model list
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Literal

import numpy as np
import uvicorn
from config import Config
from engine import LANGUAGE, SAMPLE_RATE, VOICES, IndicTinyTTSEngine
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

log = logging.getLogger("indic_tiny_tts.server")


class SpeechRequest(BaseModel):
    model: str | None = None
    input: str = Field(..., min_length=1, max_length=4000)
    voice: str | None = Field(
        None,
        description="female or male. If omitted, uses the slot default.",
    )
    language: str | None = Field(
        None,
        description="Canonical language id. This checkpoint is Tamil only (ta).",
    )
    response_format: Literal["pcm", "pcm_f32le"] = "pcm"
    speed: float = Field(1.0, ge=0.5, le=2.0)


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or Config.from_env()
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    app = FastAPI(title="Indic Tiny TTS")
    engine = IndicTinyTTSEngine(
        model_dir=cfg.model_dir,
        threads=cfg.threads,
        default_voice=cfg.default_voice,
    )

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
        return {
            "object": "list",
            "data": [{"id": LANGUAGE, "object": "language"}],
        }

    @app.get("/v1/voices")
    def voices(language: str | None = None):
        if language and language.lower() not in {LANGUAGE, "ta-in"}:
            return {"object": "list", "data": [], "default_by_language": {}}
        return {
            "object": "list",
            "data": [
                {
                    "id": voice,
                    "object": "voice",
                    "language": LANGUAGE,
                    "sample_rate": SAMPLE_RATE,
                }
                for voice in VOICES
            ],
            "default_by_language": {LANGUAGE: cfg.default_voice},
        }

    @app.get("/v1/models")
    def models():
        return {
            "object": "list",
            "data": [{"id": cfg.model_name, "object": "model", "owned_by": "sulabhkatiyar"}],
        }

    @app.post("/v1/audio/speech")
    async def speech(req: SpeechRequest):
        if req.language and req.language.lower() not in {LANGUAGE, "ta-in"}:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "message": f"language {req.language!r} is not supported; this model is Tamil only",
                        "type": "invalid_request_error",
                    }
                },
            )
        try:
            voice = engine.resolve_voice(req.voice)
        except ValueError as exc:
            return JSONResponse(
                status_code=400,
                content={"error": {"message": str(exc), "type": "invalid_request_error"}},
            )
        to_int16 = req.response_format == "pcm"
        fmt = req.response_format

        async def stream():
            loop = asyncio.get_running_loop()
            audio, _sr = await loop.run_in_executor(
                None,
                lambda: engine.synthesize(req.input, voice=voice, speed=req.speed),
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
            "X-Sample-Rate": str(engine.sample_rate),
            "X-Audio-Format": fmt,
            "X-Channels": "1",
            "X-Voice": voice,
            "X-Language": LANGUAGE,
            "Cache-Control": "no-store",
        }
        return StreamingResponse(stream(), media_type="audio/pcm", headers=headers)

    return app


def main() -> None:
    cfg = Config.from_env()
    port = int(os.getenv("PORT", "8002"))
    uvicorn.run(create_app(cfg), host=cfg.host, port=port, log_level=cfg.log_level.lower())


if __name__ == "__main__":
    main()
