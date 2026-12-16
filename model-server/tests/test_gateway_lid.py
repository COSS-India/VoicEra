"""Gateway LID slot: /v1/audio/lid."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gateway"))

from app.config import Settings, Upstream  # noqa: E402
from app.main import create_app  # noqa: E402


def test_audio_lid_503_when_slot_empty():
    app = create_app(
        Settings(
            Upstream("stt", "", ""),
            Upstream("tts", "", ""),
            Upstream("llm", "", ""),
            Upstream("lid", "", ""),
        )
    )
    with TestClient(app) as client:
        r = client.post("/v1/audio/lid", files={"audio": ("u.wav", b"x", "audio/wav")})
    assert r.status_code == 503
    assert r.json()["error"]["type"] == "upstream_not_configured"


def test_audio_lid_unreachable_is_503_not_500():
    dead = "http://127.0.0.1:1"
    app = create_app(
        Settings(
            Upstream("stt", "", ""),
            Upstream("tts", "", ""),
            Upstream("llm", "", ""),
            Upstream("lid", dead, "bhashalid"),
        )
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        r = client.post("/v1/audio/lid", files={"audio": ("u.wav", b"x", "audio/wav")})
    assert r.status_code == 503
    assert r.json()["error"]["type"] == "upstream_unreachable"
