"""Smart Turn: one loaded model per process, per-call state per call, same answers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

from apps.runtime.services.pipecat.smart_turn import (
    SharedSmartTurnAnalyzerV3,
    default_stop_strategies,
)


def _speech(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(16000 * 3) / 16000
    return (
        0.3 * np.sin(2 * np.pi * 180 * t) + 0.05 * rng.standard_normal(t.size)
    ).astype(np.float32)


def test_calls_share_the_model_not_the_state():
    a, b = SharedSmartTurnAnalyzerV3(), SharedSmartTurnAnalyzerV3()
    assert a._session is b._session
    assert a._audio_buffer is not b._audio_buffer
    a.append_audio(b"\x01\x00" * 320, is_speech=True)
    assert b._audio_buffer == []


def test_same_prediction_as_pipecats_own_analyzer():
    audio = _speech(1)
    shared = SharedSmartTurnAnalyzerV3()._predict_endpoint(audio)
    own = LocalSmartTurnAnalyzerV3()._predict_endpoint(audio)
    assert shared["prediction"] == own["prediction"]
    assert abs(shared["probability"] - own["probability"]) < 1e-6


def test_concurrent_calls_get_their_own_answers():
    clips = [_speech(seed) for seed in range(8)]
    expected = [
        LocalSmartTurnAnalyzerV3()._predict_endpoint(c)["probability"] for c in clips
    ]
    analyzers = [SharedSmartTurnAnalyzerV3() for _ in clips]
    with ThreadPoolExecutor(8) as pool:
        got = list(
            pool.map(
                lambda pair: pair[0]._predict_endpoint(pair[1]),
                zip(analyzers, clips, strict=True),
            )
        )
    assert np.allclose([g["probability"] for g in got], expected, atol=1e-6)


def test_default_stop_strategy_uses_the_shared_analyzer():
    (strategy,) = default_stop_strategies()
    assert isinstance(strategy._turn_analyzer, SharedSmartTurnAnalyzerV3)
