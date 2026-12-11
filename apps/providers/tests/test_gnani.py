"""Gnani cloud provider registration, request settings and voice preview."""

from functools import partial

import httpx
import pytest
from pydantic import ValidationError

from apps.providers import (
    AgentConfig,
    Kind,
    create_llm_service,
    create_stt_service,
    create_tts_service,
)
from apps.providers.cloud.gnani.config import GnaniSTTConfig, GnaniTTSConfig
from apps.providers.cloud.gnani.preview import synthesize
from apps.providers.preview import PreviewProviderError
from apps.providers.schema import provider_level_auth, provider_settings
from apps.providers.tests.preview_harness import FAKE_WAV, json_body, run_adapter


def test_agent_catalog_shares_one_secret_and_scopes_languages_to_models():
    auth = provider_level_auth("gnani")
    assert auth["secrets"] == ["api_key"]
    assert set(auth["kinds"]) == {"stt", "tts", "llm"}
    for kind in Kind:
        assert "api_key" not in provider_settings(kind, "gnani")["fields"]
    stt = provider_settings(Kind.STT, "gnani")["capabilities"]
    assert stt["prisma-v3.0"]["languages"]["multi"] == "indic-auto"
    assert "multi" not in stt["prisma-v2.5"]["languages"]


@pytest.mark.parametrize(
    ("model", "lang", "wire"),
    [
        ("prisma-v3.0", "multi", "indic-auto"),
        ("prisma-v3.0", "indic-auto", "indic-auto"),
        ("prisma-v2.5", "hi", "hi-IN"),
    ],
)
def test_prisma_creates_streaming_service(model, lang, wire):
    from pipecat_gnani import GnaniSTTService

    agent = AgentConfig(
        stt_config={"provider": "gnani", "api_key": "test", "model": model, "language": lang}
    )
    svc = create_stt_service(agent)
    assert isinstance(svc, GnaniSTTService)
    assert (svc._settings.model, svc._settings.language) == (model, wire)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"model": "prisma-v2.5", "language": "multi"},
        {"model": "prisma-v2.5", "language": "indic-auto"},
        {"language": "fr"},
    ],
)
def test_prisma_rejects_unsupported_languages(kwargs):
    with pytest.raises(ValidationError, match="Unsupported language"):
        GnaniSTTConfig(api_key="test", **kwargs)


@pytest.mark.parametrize(
    ("model", "voice", "speed"),
    [
        ("timbre-v2.5", "Pranav", 0.85),
        ("timbre-v3.0", "Shivani", 1.2),
    ],
)
def test_timbre_uses_model_specific_defaults_and_streams(model, voice, speed):
    from gnani.tts.client import TIMBRE_V25_VOICES, TIMBRE_V30_VOICES
    from pipecat_gnani import GnaniTTSService

    agent = AgentConfig(
        tts_config={
            "provider": "gnani",
            "api_key": "test",
            "model": model,
            "language": "hi-IN",
            "speed": speed,
        }
    )
    svc = create_tts_service(agent)
    assert isinstance(svc, GnaniTTSService)
    assert (
        svc._settings.model,
        svc._settings.voice,
        svc._settings.language,
        svc._settings.speed,
    ) == (model, voice, "hi-IN", speed)
    options = provider_settings(Kind.TTS, "gnani")["capabilities"][model]["settings"]["hi"]["voice"]
    assert options["default"] == voice
    supported = TIMBRE_V25_VOICES if model == "timbre-v2.5" else TIMBRE_V30_VOICES
    assert set(options["options"]) <= supported


@pytest.mark.parametrize(
    ("model", "settings"),
    [
        ("timbre-v2.5", {"voice": "Shivani"}),
        ("timbre-v3.0", {"voice": "Pranav"}),
        ("timbre-v2.5", {"speed": 1.2}),
        ("timbre-v3.0", {"speed": 0.9}),
        ("timbre-v3.0", {"language": "ja"}),
    ],
)
def test_timbre_rejects_invalid_settings(model, settings):
    with pytest.raises(ValidationError):
        GnaniTTSConfig(api_key="test", model=model, **settings)


def test_evon_chat_request_streams_and_keeps_tool_definitions():
    cfg = AgentConfig(llm_config={"provider": "gnani", "api_key": "test", "max_tokens": 72})
    service = create_llm_service(cfg)
    params = service.build_chat_completion_params({"messages": [], "tools": [{"type": "function"}]})
    assert str(service._client.base_url) == "https://api.vachana.ai/v1/"
    assert params["model"] == "evon-v3.5"
    assert params["max_tokens"] == 72
    assert params["stream"] is True
    assert params["reasoning_effort"] == "none"
    assert params["tools"] == [{"type": "function"}]


def test_timbre_preview_returns_wav_and_uses_the_selected_settings():
    cfg = GnaniTTSConfig(
        api_key="example", model="timbre-v2.5", language="hi", voice="Nalini", speed=1.1
    )
    audio, request = run_adapter(synthesize, cfg, httpx.Response(200, content=FAKE_WAV))
    assert audio == FAKE_WAV
    assert str(request.url) == "https://api.vachana.ai/api/v1/tts/inference"
    assert request.headers["X-API-Key-ID"] == "example"
    assert json_body(request) == {
        "model": "timbre-v2.5",
        "text": "hi",
        "voice": "Nalini",
        "language": "hi-IN",
        "speed": 1.1,
        "audio_config": {"container": "wav", "sample_rate": 16000},
    }
    with pytest.raises(PreviewProviderError, match="401"):
        run_adapter(synthesize, cfg, httpx.Response(401))


@pytest.fixture
def evon_transport(monkeypatch):
    monkeypatch.setenv("OPENAI_ORG_ID", "unrelated-org")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "unrelated-project")
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "X-Internal-Token: unrelated-token")
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "Bonjour"}, "finish_reason": "stop"}]}
        )

    yield httpx.MockTransport(respond), requests
    assert len(requests) == 1
    headers = requests[0].headers
    assert "OpenAI-Organization" not in headers
    assert "OpenAI-Project" not in headers
    assert "X-Internal-Token" not in headers
    assert headers["X-API-Key-ID"] == "gnani-key"
    assert headers["Authorization"] == "Bearer gnani-key"


def test_one_shot_evon_respects_the_provider_output_limit(monkeypatch, evon_transport):
    from openai import OpenAI

    from apps.providers import one_shot_llm

    transport, requests = evon_transport
    with httpx.Client(transport=transport) as client:
        monkeypatch.setattr(one_shot_llm, "OpenAI", partial(OpenAI, http_client=client))
        result = one_shot_llm.call_first_available(
            "org",
            "Translate",
            "Hello",
            resolve_auth=lambda _org, _provider: {"api_key": "gnani-key"},
            list_configured_providers=lambda _org: ["gnani"],
            max_tokens=24_000,
        )
    assert result == ("gnani", "evon-v3.5", "Bonjour")
    (request,) = requests
    assert str(request.url) == "https://api.vachana.ai/v1/chat/completions"
    params = json_body(request)
    assert params["max_tokens"] == 16_384
    assert params["reasoning_effort"] == "none"
    assert params["stream"] is False


@pytest.mark.asyncio
async def test_evon_uses_only_gnani_credentials(monkeypatch, evon_transport):
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.services.openai import base_llm

    transport, _ = evon_transport
    async with httpx.AsyncClient(transport=transport) as client:
        monkeypatch.setattr(base_llm, "DefaultAsyncHttpxClient", lambda **kwargs: client)
        service = create_llm_service(
            AgentConfig(llm_config={"provider": "gnani", "api_key": "gnani-key"})
        )
        context = LLMContext([{"role": "user", "content": "Translate hello into French"}])
        assert await service.run_inference(context) == "Bonjour"
