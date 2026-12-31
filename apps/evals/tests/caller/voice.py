"""Deterministic synthetic voice audio for Silero VAD tests."""

from __future__ import annotations

import numpy as np

_F0_HZ = 140.0
# Measured: this order and rhythm is noticed by Silero within 0.05 s at any
# start offset, loud or 20 dB quieter; other orders were up to 0.27 s late.
_SYLLABLE_HZ = 5.0
_VOWELS = (
    (270.0, 2290.0, 3010.0),
    (730.0, 1090.0, 2440.0),
    (530.0, 1840.0, 2480.0),
    (300.0, 870.0, 2240.0),
)
_FORMANTS = ((1.0, 120.0), (0.6, 160.0), (0.3, 220.0))
_PEAK_PCM16 = 16000.0


def voice(seconds: float, rate: int = 16000) -> bytes:
    """Deterministic voice-like PCM16 mono little-endian audio heard by Silero."""
    n = round(seconds * rate)
    if n <= 0:
        return b""

    t = np.arange(n, dtype=np.float64) / rate
    f = _F0_HZ * (1.0 + 0.08 * np.sin(2.0 * np.pi * 0.7 * t))
    phase = 2.0 * np.pi * np.cumsum(f) / rate
    formants = np.array(_VOWELS)[(t * _SYLLABLE_HZ).astype(int) % len(_VOWELS)]

    nyquist = rate / 2.0
    max_f = float(f.max())
    signal = np.zeros(n, dtype=np.float64)
    for harmonic in range(1, 33):
        if harmonic * max_f > nyquist:
            break
        hf = harmonic * f
        envelope = 0.02 + sum(
            amp * np.exp(-(((hf - formants[:, j]) / bw) ** 2))
            for j, (amp, bw) in enumerate(_FORMANTS)
        )
        signal += (envelope / (harmonic**0.3)) * np.sin(harmonic * phase)

    signal *= 0.55 + 0.45 * np.sin(2.0 * np.pi * _SYLLABLE_HZ * t - np.pi / 2.0)
    peak = float(np.max(np.abs(signal)))
    if peak > 0.0:
        signal *= _PEAK_PCM16 / peak
    return signal.astype("<i2").tobytes()
