"""ONNX Runtime Indic Tiny TTS (Tamil, CPU)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

VOICES = ("female", "male")
LANGUAGE = "ta"
SAMPLE_RATE = 24000
HF_REPO = "sulabhkatiyar/indic-tiny-tts-tamil"


class IndicTinyTTSEngine:
    def __init__(self, model_dir: str, threads: int = 1, default_voice: str = "female") -> None:
        self.model_dir = Path(model_dir)
        self.threads = threads
        self.default_voice = default_voice if default_voice in VOICES else "female"
        self._tts = None
        self._ready = False

    def start(self) -> None:
        folder = self._ensure_model()
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
        from indic_tiny_tts import TinyTTSOnnx

        self._tts = TinyTTSOnnx.from_pretrained(str(folder), threads=self.threads)
        # Warm the ONNX sessions so the first caller is not the first inference.
        self._tts.synthesize("வணக்கம்", voice=self.default_voice)
        self._ready = True

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def sample_rate(self) -> int:
        if self._tts is None:
            return SAMPLE_RATE
        return int(self._tts.sample_rate)

    def resolve_voice(self, voice: str | None) -> str:
        if voice and voice.strip():
            name = voice.strip().lower()
            if name not in VOICES:
                raise ValueError(f"unknown voice {voice!r}; choose from {list(VOICES)}")
            return name
        return self.default_voice

    def synthesize(self, text: str, *, voice: str, speed: float = 1.0) -> tuple[np.ndarray, int]:
        if self._tts is None:
            raise RuntimeError("engine is not loaded")
        # ONNX Runtime sessions are thread-safe; a global lock would queue
        # concurrent voice turns behind one synthesis.
        audio = self._tts.synthesize(text, voice=voice, speed=speed)
        return np.asarray(audio, dtype=np.float32), self.sample_rate

    def _ensure_model(self) -> Path:
        folder = self.model_dir
        marker = folder / "onnx" / "vocoder.onnx"
        if marker.is_file() and (folder / "config.json").is_file():
            return folder
        folder.mkdir(parents=True, exist_ok=True)
        from huggingface_hub import snapshot_download

        snapshot_download(
            HF_REPO,
            local_dir=str(folder),
            ignore_patterns=["samples/*", "assets/*", "*.safetensors"],
        )
        if not marker.is_file():
            raise FileNotFoundError(
                f"Indic Tiny TTS weights missing under {folder}; run fetch.sh"
            )
        return folder
