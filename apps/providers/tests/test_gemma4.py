"""Gemma 4 26B A4B: the first LLM served by the model-server."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.providers import availability
from apps.providers.base import Kind
from apps.providers.registry import LLM_CREATORS, load_providers
from apps.providers.schema import ProviderType, provider_schemas

MODEL_SERVER = Path(__file__).resolve().parents[3] / "model-server"


def test_gemma4_is_a_registered_local_llm():
    load_providers()
    assert "gemma4" in LLM_CREATORS
    schema = provider_schemas(Kind.LLM)["gemma4"]
    assert schema["provider_type"] == ProviderType.LOCAL


def test_gemma4_is_usable_only_while_its_slot_is_deployed(monkeypatch):
    """No credentials: availability follows the model-server's slot list."""
    load_providers()
    assert availability.LOCAL_GATEWAY_MODELS["gemma4"] == "gemma-4-26b-a4b"
    monkeypatch.setattr(availability, "_deployed_ids", lambda: frozenset({"gemma-4-26b-a4b"}))
    assert availability.is_authenticated("gemma4", set()) is True
    monkeypatch.setattr(availability, "_deployed_ids", lambda: frozenset())
    assert availability.is_authenticated("gemma4", set()) is False


def test_model_id_matches_the_slot_served_name():
    """vLLM answers 400 at call time if these drift."""
    from apps.providers.local.gemma4.catalog import DEFAULT_LLM_MODEL, GATEWAY_MODEL_ID

    dockerfile = MODEL_SERVER / "llm" / GATEWAY_MODEL_ID / "Dockerfile"
    assert dockerfile.is_file(), f"no model-server slot folder for {GATEWAY_MODEL_ID}"
    assert f"SERVED_NAME={GATEWAY_MODEL_ID}" in dockerfile.read_text(encoding="utf-8")
    assert DEFAULT_LLM_MODEL == GATEWAY_MODEL_ID


def test_base_url_comes_from_model_server_url(monkeypatch):
    from apps.providers.local.gemma4.catalog import resolve_base_url

    monkeypatch.setenv("MODEL_SERVER_URL", "http://host.docker.internal:8100/v1")
    assert resolve_base_url() == "http://host.docker.internal:8100/v1"
    monkeypatch.delenv("MODEL_SERVER_URL")
    with pytest.raises(RuntimeError):
        resolve_base_url()
