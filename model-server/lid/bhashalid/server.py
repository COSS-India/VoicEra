"""BhashaLID utterance language-ID server for the model-server LID slot.

Loads Framewise/BhashaLID (Transformers, trust_remote_code) and exposes:
  GET  /health
  POST /v1/audio/lid   multipart field ``audio`` (WAV) → language prediction
"""

from __future__ import annotations

import io
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from transformers import AutoConfig, AutoModelForAudioClassification, Wav2Vec2FeatureExtractor

MODEL_ID = (os.environ.get("BHASHALID_MODEL_ID") or "Framewise/BhashaLID").strip()
MODEL_DIR = (os.environ.get("BHASHALID_MODEL_DIR") or "").strip()
PORT = int((os.environ.get("PORT") or "8004").strip() or "8004")
TARGET_SR = 16000

_device = "cuda" if torch.cuda.is_available() and os.environ.get("BHASHALID_DEVICE", "").lower() != "cpu" else "cpu"
_model = None
_fe = None
_config = None


def _model_source() -> str:
    if MODEL_DIR:
        path = Path(MODEL_DIR).expanduser()
        if not path.is_absolute():
            path = (Path(__file__).resolve().parent / path).resolve()
        if path.is_dir() and (path / "model.safetensors").is_file():
            return str(path)
    local = Path(__file__).resolve().parent / "models"
    if (local / "model.safetensors").is_file():
        return str(local)
    return MODEL_ID


def load_model() -> None:
    global _model, _fe, _config
    src = _model_source()
    _config = AutoConfig.from_pretrained(src, trust_remote_code=True)
    _fe = Wav2Vec2FeatureExtractor.from_pretrained(src)
    _model = AutoModelForAudioClassification.from_pretrained(
        src, trust_remote_code=True
    ).to(_device).eval()


def _wav_to_float32(data: bytes) -> tuple[np.ndarray, float]:
    try:
        audio, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=False)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"invalid audio: {exc}") from exc
    if getattr(audio, "ndim", 1) > 1:
        audio = np.mean(audio, axis=-1)
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if audio.size == 0:
        raise HTTPException(status_code=400, detail="empty audio")
    if int(sr) != TARGET_SR:
        # Linear resample — utterance gate does not need a heavy resampler.
        duration = audio.size / float(sr)
        n = max(1, int(round(duration * TARGET_SR)))
        x_old = np.linspace(0.0, 1.0, num=audio.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=n, endpoint=False)
        audio = np.interp(x_new, x_old, audio).astype(np.float32)
        sr = TARGET_SR
    return audio, float(audio.size) / float(TARGET_SR)


@torch.inference_mode()
def predict(audio: np.ndarray) -> tuple[str, float, list[dict]]:
    assert _model is not None and _fe is not None and _config is not None
    inputs = _fe(audio, sampling_rate=TARGET_SR, return_tensors="pt", padding=True)
    input_values = inputs["input_values"].to(_device)
    logits = _model(input_values=input_values).logits[0].float().cpu()
    probs = torch.softmax(logits, dim=-1)
    topk = min(3, probs.numel())
    values, indices = torch.topk(probs, k=topk)
    id2label = _config.id2label

    def _label(i: int) -> str:
        key = str(int(i))
        return str(id2label.get(key, id2label.get(i, key))).strip().lower()

    alternatives = [
        {"language": _label(int(idx)), "score": float(val)}
        for val, idx in zip(values.tolist(), indices.tolist(), strict=True)
    ]
    best = alternatives[0]
    return best["language"], best["score"], alternatives


@asynccontextmanager
async def lifespan(_app: FastAPI):
    load_model()
    yield


app = FastAPI(title="BhashaLID", lifespan=lifespan)


@app.get("/health")
async def health():
    ready = _model is not None
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ok" if ready else "loading",
            "model": _model_source(),
            "device": _device,
        },
    )


@app.post("/v1/audio/lid")
async def identify(audio: UploadFile = File(...)):
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="empty upload")
    wav, duration = _wav_to_float32(raw)
    t0 = time.perf_counter()
    language, score, alternatives = predict(wav)
    ms = (time.perf_counter() - t0) * 1000.0
    return {
        "language": language,
        "score": score,
        "duration_seconds": duration,
        "inference_time_ms": ms,
        "alternatives": alternatives,
        "device": _device,
        "short_recording_warning": duration < 3.0,
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT)
