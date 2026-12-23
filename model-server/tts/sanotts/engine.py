"""Lazy-loaded sanoTTS synthesizers (CPU / NumPy only)."""
from __future__ import annotations

import os
import threading
from typing import Iterator

import numpy as np

from voices_catalog import default_voice_for_language, voice_roster


class SanottsEngine:
    def __init__(self, cache_dir: str, threads: int = 1) -> None:
        self.cache_dir = cache_dir
        self.threads = threads
        self._lock = threading.Lock()
        self._synths: dict[str, object] = {}
        self._ready = False

    def start(self) -> None:
        os.makedirs(self.cache_dir, exist_ok=True)
        # Touch registry so misconfigured installs fail at load, not on first request.
        voice_roster()
        self._ready = True

    @property
    def ready(self) -> bool:
        return self._ready

    def _get(self, voice: str):
        from sanotts import Synthesizer

        with self._lock:
            if voice not in self._synths:
                synth = Synthesizer(voice=voice, cache_dir=self.cache_dir)
                self._synths[voice] = synth
            return self._synths[voice]

    def resolve_voice(self, voice: str | None, language: str | None) -> str:
        if voice and voice.strip():
            return voice.strip()
        if language and language.strip():
            return default_voice_for_language(language.strip().lower())
        from voices_catalog import load_registry

        default = (os.getenv("SANOTTS_DEFAULT_VOICE") or "heart-nano").strip()
        return default

    def synthesize(self, text: str, *, voice: str, duration_length_scale: float | None = None) -> tuple[np.ndarray, int]:
        synth = self._get(voice)
        kwargs = {}
        if duration_length_scale is not None:
            kwargs["duration_length_scale"] = duration_length_scale
        result = synth.synthesize(text, **kwargs)
        audio = np.asarray(result.audio, dtype=np.float32)
        return audio, int(result.sample_rate)

    def synthesize_stream(
        self, text: str, *, voice: str, duration_length_scale: float | None = None
    ) -> Iterator[np.ndarray]:
        synth = self._get(voice)
        kwargs = {}
        if duration_length_scale is not None:
            kwargs["duration_length_scale"] = duration_length_scale
        if hasattr(synth, "synthesize_stream"):
            yield from synth.synthesize_stream(text, **kwargs)
            return
        audio, _sr = self.synthesize(text, voice=voice, duration_length_scale=duration_length_scale)
        yield audio