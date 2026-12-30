"""Tests for caller audio condition variants and SNR measurement."""

from __future__ import annotations

import math
from typing import Any, get_args

import numpy as np
import pytest

from apps.evals.caller.conditions import Op, condition_of, make_variant, measured_snr_db
from apps.evals.common.config import load_config
from apps.evals.contracts.common import ConditionTag
from apps.evals.tests.caller.voice import voice

SNR_TOL = load_config().thresholds.checks.snr_tolerance_db


def _samples(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64)


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.mean(arr * arr)))


def _silence(seconds: float, rate: int) -> bytes:
    return b"\x00\x00" * round(seconds * rate)


def _scale(pcm: bytes, factor: float) -> bytes:
    return np.round(_samples(pcm) * factor).astype("<i2").tobytes()


def _white_noise(seconds: float, rate: int, peak: float = 12000.0, seed: int = 42) -> bytes:
    arr = np.random.default_rng(seed).standard_normal(round(seconds * rate))
    return np.round(arr * (peak / float(np.max(np.abs(arr))))).astype("<i2").tobytes()


def _engine_noise(seconds: float, rate: int, peak: float = 12000.0) -> bytes:
    t = np.arange(round(seconds * rate), dtype=np.float64) / rate
    harmonics = ((55.0, 1.0, 0.0), (110.0, 0.7, 0.4), (165.0, 0.4, 1.1), (220.0, 0.25, 2.0))
    arr = np.zeros_like(t)
    for hz, amp, ph in harmonics:
        arr += amp * np.sin(2.0 * np.pi * hz * t + ph)
    return np.round(arr * (peak / float(np.max(np.abs(arr))))).astype("<i2").tobytes()


def _has_clipping(pcm: bytes) -> bool:
    s = _samples(pcm)
    if float(np.max(np.abs(s))) > 32767.0:
        return True
    run3 = (s[:-2] == s[1:-1]) & (s[1:-1] == s[2:])
    return bool(np.any((np.abs(s[:-2]) >= 32767.0) & run3))


@pytest.mark.parametrize("snr", [-5.0, 0.0, 10.0, 20.0, 30.0])
@pytest.mark.parametrize("rate", [8000, 16000])
@pytest.mark.parametrize("kind", ["white", "engine"])
@pytest.mark.parametrize("pad", [False, True], ids=["bare", "padded"])
def test_noise_snr_within_tolerance(snr: float, rate: int, kind: str, pad: bool) -> None:
    clean = voice(1.0, rate)
    if pad:
        edge = _silence(1.0, rate)
        clean = edge + clean + edge
    noise = _white_noise(1.5, rate) if kind == "white" else _engine_noise(1.5, rate)
    out = make_variant(clean, rate, "noise", snr, noise)
    assert len(out) == len(clean) and len(out) % 2 == 0
    assert abs(measured_snr_db(clean, out) - snr) <= SNR_TOL


@pytest.mark.parametrize("target_snr", [0.0, 10.0, 20.0])
def test_measured_snr_independent_of_make_variant(target_snr: float) -> None:
    rate = 16000
    clean = _silence(0.5, rate) + _scale(voice(1.0, rate), 0.5) + _silence(0.5, rate)
    c = _samples(clean)
    spoken = np.flatnonzero(np.abs(c) >= 0.02 * np.max(np.abs(c)))
    sl = slice(int(spoken[0]), int(spoken[-1]) + 1)
    n = np.random.default_rng(7).standard_normal(len(c))
    n = n - (np.dot(n[sl], c[sl]) / np.dot(c[sl], c[sl])) * c
    n *= _rms(c[sl]) / (10.0 ** (target_snr / 20.0) * _rms(n[sl]))
    mix = c + n
    for scale in (1.0, 0.5):
        variant = np.round(scale * mix).astype("<i2").tobytes()
        assert abs(measured_snr_db(clean, variant) - target_snr) <= 0.3


def test_noise_headroom_and_extreme_levels() -> None:
    rate = 16000
    loud = _scale(voice(1.0, rate), 1.9)
    out_loud = make_variant(loud, rate, "noise", -5.0, _white_noise(1.0, rate))
    assert not _has_clipping(out_loud) and abs(measured_snr_db(loud, out_loud) + 5.0) <= SNR_TOL
    quiet = _scale(voice(1.0, rate), 0.05)
    out_quiet = make_variant(quiet, rate, "noise", 10.0, _white_noise(1.0, rate, peak=30000.0))
    assert not _has_clipping(out_quiet) and abs(measured_snr_db(quiet, out_quiet) - 10.0) <= SNR_TOL


def test_noise_repeats_short_cuts_long_and_covers_ends() -> None:
    rate = 16000
    edge = _silence(0.5, rate)
    clean = edge + voice(1.0, rate) + edge
    out_short = make_variant(clean, rate, "noise", 10.0, _white_noise(0.25, rate))
    half = len(clean) // 2
    assert len(out_short) == len(clean)
    assert _rms(_samples(out_short[half:]) - _samples(clean[half:])) > 0.0
    e = len(edge)
    assert _rms(_samples(out_short[:e])) > 0.0 and _rms(_samples(out_short[-e:])) > 0.0
    out_long = make_variant(clean, rate, "noise", 10.0, _white_noise(3.0, rate))
    assert len(out_long) == len(clean) and abs(measured_snr_db(clean, out_long) - 10.0) <= SNR_TOL


def _spiky_noise(rate: int) -> bytes:
    return _white_noise(2.5, rate, peak=100.0) + _white_noise(0.5, rate, peak=15000.0, seed=43)


@pytest.mark.parametrize("rate", [8000, 16000])
def test_noise_refuses_spike_louder_than_spoken(rate: int) -> None:
    edge = _silence(1.0, rate)
    clean = edge + voice(1.0, rate) + edge
    with pytest.raises(ValueError, match="(?i)louder"):
        make_variant(clean, rate, "noise", 0.0, _spiky_noise(rate))


def test_noise_allows_even_low_snr_and_quiet_spike() -> None:
    rate = 16000
    edge = _silence(1.0, rate)
    clean = edge + voice(1.0, rate) + edge
    out_even = make_variant(clean, rate, "noise", -5.0, _white_noise(3.0, rate))
    assert abs(measured_snr_db(clean, out_even) + 5.0) <= SNR_TOL
    out_spiky = make_variant(clean, rate, "noise", 40.0, _spiky_noise(rate))
    assert abs(measured_snr_db(clean, out_spiky) - 40.0) <= SNR_TOL


@pytest.mark.parametrize("drop_db", [3.0, 6.0, 12.0, 20.0])
def test_quieter_drops_rms(drop_db: float) -> None:
    clean = voice(1.0, 16000)
    out = make_variant(clean, 16000, "quieter", drop_db)
    assert len(out) == len(clean) and len(out) % 2 == 0
    actual = 20.0 * math.log10(_rms(_samples(clean)) / _rms(_samples(out)))
    assert abs(actual - drop_db) <= 0.1


@pytest.mark.parametrize("rate", [8000, 16000])
def test_silence_prepends_zeros(rate: int) -> None:
    clean = voice(0.5, rate)
    out = make_variant(clean, rate, "silence", 0.25)
    assert len(out) % 2 == 0 and out == _silence(0.25, rate) + clean


@pytest.mark.parametrize("rate", [8000, 16000])
def test_overlap_mid_gap_zero_and_headroom(rate: int) -> None:
    a, b = _scale(voice(1.0, rate), 0.4), _scale(_engine_noise(1.0, rate), 0.4)
    n0, n1 = round(0.5 * rate) * 2, len(a)

    mid = make_variant(a, rate, "overlap", 0.5, b)
    assert len(mid) == round(1.5 * rate) * 2 and len(mid) % 2 == 0
    assert mid[:n0] == a[:n0] and mid[n1:] == b[n1 - n0 :]
    assert np.array_equal(_samples(mid[n0:n1]), _samples(a[n0:]) + _samples(b[: n1 - n0]))

    at_zero = make_variant(a, rate, "overlap", 0.0, b[:n0])
    assert len(at_zero) == len(a) and at_zero[n0:] == a[n0:]

    loud = _scale(voice(0.5, rate), 1.9)
    over_loud = make_variant(loud, rate, "overlap", 0.0, loud)
    assert not _has_clipping(over_loud) and len(over_loud) == len(loud)


def test_deterministic_and_inputs_unchanged() -> None:
    clean, noise = voice(0.5, 16000), _white_noise(0.5, 16000)
    clean_orig, noise_orig = bytes(clean), bytes(noise)
    for op, amt, oth in (
        ("noise", 10.0, noise),
        ("quieter", 6.0, None),
        ("silence", 0.2, None),
        ("overlap", 0.2, noise),
    ):
        r1 = make_variant(clean, 16000, op, amt, oth)
        assert r1 == make_variant(clean, 16000, op, amt, oth) and len(r1) % 2 == 0
    assert clean == clean_orig and noise == noise_orig


_V, _N, _S = voice(0.5, 16000), _white_noise(0.5, 16000), _silence(0.5, 16000)
BAD_VARIANT_CASES: list[tuple[str, bytes, int, Any, float, bytes | None, str]] = [
    ("unknown_op", _V, 16000, "whisper", 10.0, None, "(?i)op"),
    ("empty_pcm", b"", 16000, "quieter", 6.0, None, "(?i)empty|pcm"),
    ("odd_pcm", b"\x00\x01\x02", 16000, "quieter", 6.0, None, "(?i)bytes|odd"),
    ("odd_other", _V, 16000, "noise", 10.0, b"\x00\x01\x02", "(?i)bytes|odd"),
    ("rate_zero", _V, 0, "quieter", 6.0, None, "(?i)rate"),
    ("rate_neg", _V, -8000, "quieter", 6.0, None, "(?i)rate"),
    ("amt_nan", _V, 16000, "quieter", math.nan, None, "(?i)amount"),
    ("amt_inf", _V, 16000, "quieter", math.inf, None, "(?i)amount"),
    ("amt_ninf", _V, 16000, "noise", -math.inf, _N, "(?i)amount"),
    ("noise_no_other", _V, 16000, "noise", 10.0, None, "(?i)other"),
    ("noise_empty_other", _V, 16000, "noise", 10.0, b"", "(?i)other"),
    ("overlap_no_other", _V, 16000, "overlap", 0.1, None, "(?i)other"),
    ("overlap_empty_other", _V, 16000, "overlap", 0.1, b"", "(?i)other"),
    ("quieter_with_other", _V, 16000, "quieter", 6.0, _N, "(?i)other"),
    ("silence_with_other", _V, 16000, "silence", 0.5, _N, "(?i)other"),
    ("quieter_zero", _V, 16000, "quieter", 0.0, None, "(?i)amount"),
    ("quieter_neg", _V, 16000, "quieter", -3.0, None, "(?i)amount"),
    ("silence_zero", _V, 16000, "silence", 0.0, None, "(?i)amount"),
    ("silence_neg", _V, 16000, "silence", -0.5, None, "(?i)amount"),
    ("overlap_neg", _V, 16000, "overlap", -0.1, _N, "(?i)amount"),
    ("overlap_at_end", _V, 16000, "overlap", 0.5, _N, "(?i)overlap"),
    ("overlap_after_end", _V, 16000, "overlap", 1.5, _N, "(?i)overlap"),
    ("overlap_in_trailing_silence", _V + _S + _S, 16000, "overlap", 1.0, _V, "(?i)overlap"),
    ("overlap_other_starts_late", _V, 16000, "overlap", 0.0, _S + _S + _V, "(?i)overlap"),
    ("overlap_other_ends_early", _S + _S + _V, 16000, "overlap", 0.0, _V, "(?i)overlap"),
    ("overlap_silent_other", _V, 16000, "overlap", 0.1, _S, "(?i)silent"),
    ("overlap_silent_clip", _S, 16000, "overlap", 0.1, _N, "(?i)silent"),
    ("noise_silent_clip", _S, 16000, "noise", 10.0, _N, "(?i)silent"),
    ("noise_silent_other", _V, 16000, "noise", 10.0, _S, "(?i)silent"),
    ("noise_silent_spoken", _S + _V + _S, 16000, "noise", 10.0, _N + _S + _N, "(?i)silent"),
    ("quieter_nothing_left", _V, 16000, "quieter", 200.0, None, "(?i)silent"),
]


@pytest.mark.parametrize(
    ("case", "pcm", "rate", "op", "amount", "other", "match"),
    BAD_VARIANT_CASES,
    ids=[c[0] for c in BAD_VARIANT_CASES],
)
def test_make_variant_errors(
    case: str, pcm: bytes, rate: int, op: Any, amount: float, other: bytes | None, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        make_variant(pcm, rate, op, amount, other)


def test_overlap_accepts_when_spoken_parts_meet() -> None:
    pcm, other = _V + _S, _S[: len(_S) // 4] + _V
    out = make_variant(pcm, 16000, "overlap", 0.25, other)
    assert len(out) == len(pcm) and len(out) % 2 == 0


@pytest.mark.parametrize(
    ("clean", "variant", "match"),
    [(_V, voice(0.25, 16000), "(?i)length"), (_S, _N, "(?i)silent"), (_V, _V, "(?i)noise")],
    ids=["length_mismatch", "silent_clean", "no_noise"],
)
def test_measured_snr_errors(clean: bytes, variant: bytes, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        measured_snr_db(clean, variant)


_OP_TAGS: list[tuple[Op, ConditionTag]] = [
    ("noise", "background_noise"), ("quieter", "low_voice"),
    ("silence", "other"), ("overlap", "talk_over"),
]


@pytest.mark.parametrize(("op", "expected"), _OP_TAGS)
def test_condition_of(op: Op, expected: ConditionTag) -> None:
    tag = condition_of(op)
    assert tag == expected and tag in get_args(ConditionTag) and tag != "whisper"


def test_condition_of_all_ops_and_unknown() -> None:
    tags = get_args(ConditionTag)
    assert all(condition_of(op) in tags and condition_of(op) != "whisper" for op in get_args(Op))
    with pytest.raises(ValueError, match="(?i)op"):
        condition_of("whisper")  # type: ignore[arg-type]
