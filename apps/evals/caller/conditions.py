"""Condition variants for caller PCM16 audio.

Variants are made before the call and never mixed live. Each variant maps to one
condition tag, and no operation produces "whisper" because lowering the volume is
not whispering (PRD S4-R1, R3, R4).
"""

from __future__ import annotations

from typing import Literal

import numpy as np

from apps.evals.contracts.common import ConditionTag

Op = Literal["noise", "quieter", "silence", "overlap"]

_PCM16_MAX = 32767.0
_OP_TO_TAG: dict[Op, ConditionTag] = {
    "noise": "background_noise",
    "quieter": "low_voice",
    "silence": "other",
    "overlap": "talk_over",
}


def _spoken_slice(samples: np.ndarray) -> slice:
    abs_samples = np.abs(samples)
    peak = float(np.max(abs_samples))
    if peak == 0.0:
        raise ValueError("audio clip is silent")
    active = np.flatnonzero(abs_samples >= 0.02 * peak)
    return slice(int(active[0]), int(active[-1]) + 1)


def _rms(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(samples * samples)))


def _from_pcm16(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64)


def _to_pcm16(samples: np.ndarray) -> bytes:
    peak = float(np.max(np.abs(samples)))
    if peak > _PCM16_MAX:
        # Turn down the whole mix together instead of clipping so the SNR stays intact.
        samples = samples * (_PCM16_MAX / peak)
    return np.round(samples).astype("<i2").tobytes()


def _validate_pcm(pcm: bytes, name: str) -> None:
    if not pcm:
        raise ValueError(f"{name} is empty")
    if len(pcm) % 2 != 0:
        raise ValueError(f"{name} has an odd number of bytes")


def _validate_common(pcm: bytes, rate: int, op: Op, amount: float) -> None:
    if op not in _OP_TO_TAG:
        raise ValueError(f"unknown op: {op!r}")
    _validate_pcm(pcm, "pcm")
    if rate <= 0:
        raise ValueError("rate must be positive")
    if not np.isfinite(amount):
        raise ValueError("amount must be finite")


def _require_other(op: Op, other: bytes | None) -> bytes:
    if other is None:
        raise ValueError(f"other audio is required for op {op!r}")
    _validate_pcm(other, "other")
    return other


def _forbid_other(op: Op, other: bytes | None) -> None:
    if other is not None:
        raise ValueError(f"other audio is not allowed for op {op!r}")


def _mix_noise(pcm: bytes, snr_db: float, other: bytes) -> bytes:
    clean = _from_pcm16(pcm)
    noise = _from_pcm16(other)
    if float(np.max(np.abs(noise))) == 0.0:
        raise ValueError("noise audio is silent")
    repeats = (clean.size + noise.size - 1) // noise.size
    tiled = np.tile(noise, repeats)[: clean.size]
    spoken = _spoken_slice(clean)
    noise_rms = _rms(tiled[spoken])
    if noise_rms == 0.0:
        raise ValueError("noise is silent under the spoken part")
    gain = _rms(clean[spoken]) / (10.0 ** (snr_db / 20.0) * noise_rms)
    return _to_pcm16(clean + tiled * gain)


def _make_quieter(pcm: bytes, drop_db: float) -> bytes:
    if drop_db <= 0.0:
        raise ValueError("amount must be positive for 'quieter'")
    out = _to_pcm16(_from_pcm16(pcm) * (10.0 ** (-drop_db / 20.0)))
    if not np.any(_from_pcm16(out)):
        raise ValueError("quieter result is completely silent")
    return out


def _prepend_silence(pcm: bytes, rate: int, seconds: float) -> bytes:
    if seconds <= 0.0:
        raise ValueError("amount must be positive for 'silence'")
    return b"\x00\x00" * round(seconds * rate) + pcm


def _mix_overlap(pcm: bytes, rate: int, offset_s: float, other: bytes) -> bytes:
    if offset_s < 0.0:
        raise ValueError("amount must be non-negative for 'overlap'")
    first = _from_pcm16(pcm)
    second = _from_pcm16(other)
    start = round(offset_s * rate)
    out = np.zeros(max(first.size, start + second.size), dtype=np.float64)
    out[: first.size] += first
    out[start : start + second.size] += second
    return _to_pcm16(out)


def make_variant(
    pcm: bytes, rate: int, op: Op, amount: float, other: bytes | None = None
) -> bytes:
    """Return a condition variant of 16-bit mono PCM audio."""
    _validate_common(pcm, rate, op, amount)
    if op == "noise":
        return _mix_noise(pcm, amount, _require_other(op, other))
    if op == "quieter":
        _forbid_other(op, other)
        return _make_quieter(pcm, amount)
    if op == "silence":
        _forbid_other(op, other)
        return _prepend_silence(pcm, rate, amount)
    return _mix_overlap(pcm, rate, amount, _require_other(op, other))


def measured_snr_db(clean: bytes, variant: bytes) -> float:
    """Measure the signal-to-noise ratio in dB from clean and variant PCM."""
    _validate_pcm(clean, "clean")
    _validate_pcm(variant, "variant")
    if len(clean) != len(variant):
        raise ValueError("clean and variant lengths differ")
    clean_arr = _from_pcm16(clean)
    variant_arr = _from_pcm16(variant)
    spoken = _spoken_slice(clean_arr)
    c = clean_arr[spoken]
    v = variant_arr[spoken]
    gain = float(np.dot(v, c) / np.dot(c, c))
    speech = gain * c
    rest = v - speech
    if not np.any(rest):
        raise ValueError("variant contains no noise")
    if not np.any(speech):
        raise ValueError("variant contains no speech signal")
    return float(20.0 * np.log10(_rms(speech) / _rms(rest)))


def condition_of(op: Op) -> ConditionTag:
    """Map a variant operation to its contract ConditionTag."""
    if op not in _OP_TO_TAG:
        raise ValueError(f"unknown op: {op!r}")
    return _OP_TO_TAG[op]
