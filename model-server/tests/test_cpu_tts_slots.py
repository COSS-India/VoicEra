"""tts/sanotts: contract and config without GPU."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


def _load_slot(folder: str, names: tuple[str, ...]) -> dict:
    slot = ROOT / "tts" / folder
    saved = {n: sys.modules.get(n) for n in names}
    loaded = {}
    try:
        for name in names:
            spec = importlib.util.spec_from_file_location(name, slot / f"{name}.py")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
            loaded[name] = mod
    finally:
        for name, prev in saved.items():
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev
    return loaded


def _compose_env_defaults(folder: str) -> dict[str, str]:
    text = (ROOT / "tts" / folder / "compose.extra.yml").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    env = (data.get("services") or {}).get("tts", {}).get("environment") or {}
    out: dict[str, str] = {}
    for key, val in env.items():
        if not isinstance(val, str) or "${" not in val:
            continue
        # ${VAR:-default}
        inner = val.strip().removeprefix("${").removesuffix("}")
        if ":-" in inner:
            _, default = inner.split(":-", 1)
            out[key] = default
        elif "-" in inner and ":-" not in inner and inner.count("-") == 1 and inner.split("-", 1)[0].isupper():
            pass
        elif inner.isupper():
            out[key] = ""
    return out


@pytest.mark.parametrize(
    ("folder", "config_attrs"),
    [
        (
            "sanotts",
            (
                ("model_name", "SANOTTS_MODEL_NAME"),
                ("default_voice", "SANOTTS_DEFAULT_VOICE"),
                ("threads", "SANOTTS_THREADS"),
            ),
        ),
        (
            "indic-tiny-tts",
            (
                ("model_name", "INDIC_TINY_TTS_MODEL_NAME"),
                ("default_voice", "INDIC_TINY_TTS_DEFAULT_VOICE"),
                ("threads", "INDIC_TINY_TTS_THREADS"),
            ),
        ),
    ],
)
def test_compose_defaults_match_config(folder, config_attrs, monkeypatch):
    defaults = _compose_env_defaults(folder)
    for env_key in defaults:
        monkeypatch.delenv(env_key, raising=False)
    for env_key, default in defaults.items():
        if default != "":
            monkeypatch.setenv(env_key, default)

    mods = _load_slot(folder, ("config",))
    cfg = mods["config"].Config.from_env()

    for attr, env_key in config_attrs:
        expected = defaults.get(env_key)
        if expected is None:
            continue
        got = getattr(cfg, attr)
        if attr == "threads":
            assert got == int(expected)
        else:
            assert got == expected


def test_sanotts_catalog_exposes_all_packaged_languages():
    pytest.importorskip("sanotts")
    mods = _load_slot("sanotts", ("voices_catalog",))
    langs = mods["voices_catalog"].supported_languages()
    assert len(langs) == 16
    assert "hi" in langs and "en" in langs


def test_sanotts_http_roster(tmp_path, monkeypatch):
    pytest.importorskip("sanotts")
    monkeypatch.setenv("SANOTTS_CACHE_DIR", str(tmp_path / "sanotts"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    mods = _load_slot("sanotts", ("config", "voices_catalog", "engine", "server"))
    cfg = mods["config"].Config.from_env()
    app = mods["server"].create_app(cfg)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        langs = client.get("/v1/languages").json()["data"]
        voices = client.get("/v1/voices").json()["data"]
    assert len(langs) == 16
    assert len(voices) >= 40


@pytest.mark.slow
def test_sanotts_synthesizes_short_utterance(tmp_path, monkeypatch):
    pytest.importorskip("sanotts")
    monkeypatch.setenv("SANOTTS_CACHE_DIR", str(tmp_path / "sanotts"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))

    mods = _load_slot("sanotts", ("config", "voices_catalog", "engine", "server"))
    cfg = mods["config"].Config.from_env()
    with TestClient(mods["server"].create_app(cfg)) as client:
        resp = client.post(
            "/v1/audio/speech",
            json={
                "input": "नमस्ते",
                "voice": "hi-nano",
                "language": "hi",
                "response_format": "pcm",
            },
        )
        assert resp.status_code == 200
        assert resp.headers.get("x-sample-rate")
        assert len(resp.content) > 1000


def _tiny_tts_model_dir() -> str | None:
    candidates = [
        ROOT / "tts" / "indic-tiny-tts" / "models" / "tamil",
        Path("/tmp/indic-tiny-tts-tamil"),
    ]
    for path in candidates:
        if (path / "config.json").is_file() and (path / "onnx" / "vocoder.onnx").is_file():
            return str(path)
    return None


def test_indic_tiny_tts_http_roster(monkeypatch):
    model_dir = _tiny_tts_model_dir()
    if not model_dir:
        pytest.skip("indic-tiny-tts Tamil weights not fetched")
    pytest.importorskip("onnxruntime")
    monkeypatch.setenv("INDIC_TINY_TTS_MODEL_DIR", model_dir)
    mods = _load_slot("indic-tiny-tts", ("config", "engine", "server"))
    cfg = mods["config"].Config.from_env()
    app = mods["server"].create_app(cfg)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        langs = client.get("/v1/languages").json()["data"]
        voices = client.get("/v1/voices").json()["data"]
    assert [row["id"] for row in langs] == ["ta"]
    assert {row["id"] for row in voices} == {"female", "male"}


@pytest.mark.slow
def test_indic_tiny_tts_synthesizes_short_utterance(monkeypatch):
    model_dir = _tiny_tts_model_dir()
    if not model_dir:
        pytest.skip("indic-tiny-tts Tamil weights not fetched")
    pytest.importorskip("onnxruntime")
    monkeypatch.setenv("INDIC_TINY_TTS_MODEL_DIR", model_dir)
    mods = _load_slot("indic-tiny-tts", ("config", "engine", "server"))
    cfg = mods["config"].Config.from_env()
    with TestClient(mods["server"].create_app(cfg)) as client:
        resp = client.post(
            "/v1/audio/speech",
            json={
                "input": "வணக்கம்",
                "voice": "female",
                "language": "ta",
                "response_format": "pcm",
            },
        )
        assert resp.status_code == 200
        assert resp.headers.get("x-sample-rate") == "24000"
        assert len(resp.content) > 1000
