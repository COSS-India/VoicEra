"""Tests for MahaVISTAAR Vistaar / Bharat Vistaar LLM adapter."""

from __future__ import annotations

import codecs
import json
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest

from apps.providers.adapters.mahavistaar.catalog import (
    BHARAT_VISTAAR_CHAT_MODEL,
    BHARAT_VISTAAR_DEV_AUTH_SECRET,
    BHARAT_VISTAAR_DEV_MODEL,
    BHARAT_VISTAAR_DEV_PATH,
    BHARAT_VISTAAR_JWT_ISS,
    BHARAT_VISTAAR_PROD_AUTH_SECRET,
    BHARAT_VISTAAR_PROD_MODEL,
    BHARAT_VISTAAR_PROD_PATH,
    DEFAULT_BHARAT_VISTAAR_DEV_URL,
    DEFAULT_BHARAT_VISTAAR_PROD_URL,
    DEFAULT_VOICE_BHILI_DEV_URL,
    DEFAULT_VOICE_BHILI_PROD_URL,
    MODEL_VOICE_BHILI_URLS,
    VISTAAR_AUTH_SECRET,
    VISTAAR_DEV_MODEL,
    VISTAAR_PROD_MODEL,
    resolve_auth_secret,
    resolve_backend,
    resolve_base_url,
    resolve_completions_path,
    resolve_languages,
)
from apps.providers.adapters.mahavistaar.call_ending import (
    end_call,
    response_requests_end_call,
    strip_goodbye_for_tts,
)
from apps.providers.adapters.mahavistaar.config import MahaVistaarLLMConfig
from apps.providers.adapters.mahavistaar.bharat_vistaar_llm import (
    BharatVistaarLLMService,
    bharat_vistaar_audio_suffix,
    parse_bharat_vistaar_voice_delta,
)
from apps.providers.adapters.mahavistaar.llm import (
    MahaVistaarLLMService,
    extract_initial_spoken_greeting,
    extract_last_user_message,
    yield_word_chunks_from_text,
)
from apps.providers.adapters.mahavistaar.llm import ADVISORY_TEXT_PARAM
from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    EndWorkerFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    UserStartedSpeakingFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection


_TEST_PRIVATE_KEY = """-----BEGIN RSA PRIVATE KEY-----
MIIEowIBAAKCAQEA0Z3VS5JJcds3xfn/ygWyF8PbnGy0AHB7MZpHmaFjdNT4zLmg
7cHZnn2qgQNO2gHr2x5mH7Vb2f9lP4mJ8nQ6sT1uV3wX5yZ7aB9cD1eF3gH5iJ7k
L9mN1oP3qR5sT7uV9wX1yZ3aB5cD7eF9gH1iJ3kL5mN7oP9qR1sT3uV5wX7yZ9aB
1cD3eF5gH7iJ9kL1mN3oP5qR7sT9uV1wX3yZ5aB7cD9eF1gH3iJ5kL7mN9oP1qR3
sT5uV7wX9yZ1aB3cD5eF7gH9iJ1kL3mN5oP7qR9sT1uV3wX5yZ7aB9cD1eF3gH5iJ7
kL9mN1oP3qR5sT7uV9wX1yZ3aB5cD7eF9gH1iJ3kL5mN7oP9qR1sT3uV5wX7yZ9aB
1cD3eF5gH7iJ9kL1mN3oP5qR7sT9uV1wX3yZ5aB7cD9eF1gH3iJ5kL7mN9oP1qR3
sT5uV7wX9yZ1aB3cD5eF7gH9iJ1kL3mN5oP7qR9sT1uV3wX5yZ7aB9cD1eF3gH5iJ7
kQIDAQABAoIBADxmockkeypaddingnotavalidrsakeyforproductionuseonly==
-----END RSA PRIVATE KEY-----"""


@pytest.fixture
def service() -> MahaVistaarLLMService:
    return MahaVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        jwt_sub="+91-9000000000",
        base_url="https://vistaar-dev.mahapocra.gov.in",
        model=VISTAAR_DEV_MODEL,
        source_lang="mr",
        target_lang="mr",
        backend="vistaar",
    )


def test_resolve_base_url_from_model():
    assert resolve_base_url(VISTAAR_PROD_MODEL) == "https://voice-prod.mahapocra.gov.in"
    assert resolve_base_url(BHARAT_VISTAAR_PROD_MODEL) == DEFAULT_BHARAT_VISTAAR_PROD_URL
    assert resolve_base_url(BHARAT_VISTAAR_DEV_MODEL) == DEFAULT_BHARAT_VISTAAR_DEV_URL


def test_resolve_base_url_override():
    url = resolve_base_url(VISTAAR_PROD_MODEL, "https://custom.example/")
    assert url == "https://custom.example"


def test_resolve_base_url_unknown_model():
    with pytest.raises(ValueError, match="Unknown MahaVISTAAR model"):
        resolve_base_url("unknown-model")


def test_resolve_backend_and_paths():
    assert resolve_backend(VISTAAR_PROD_MODEL) == "vistaar"
    assert resolve_backend(BHARAT_VISTAAR_PROD_MODEL) == "bharatvistaar"
    assert resolve_completions_path(BHARAT_VISTAAR_PROD_MODEL) == BHARAT_VISTAAR_PROD_PATH
    assert resolve_completions_path(BHARAT_VISTAAR_DEV_MODEL) == BHARAT_VISTAAR_DEV_PATH
    with pytest.raises(ValueError, match="no Bharat completions path"):
        resolve_completions_path(VISTAAR_PROD_MODEL)


def test_resolve_auth_secret():
    assert resolve_auth_secret(VISTAAR_PROD_MODEL) == VISTAAR_AUTH_SECRET
    assert resolve_auth_secret(VISTAAR_DEV_MODEL) == "private_key"
    assert resolve_auth_secret(BHARAT_VISTAAR_PROD_MODEL) == BHARAT_VISTAAR_PROD_AUTH_SECRET
    assert resolve_auth_secret(BHARAT_VISTAAR_DEV_MODEL) == BHARAT_VISTAAR_DEV_AUTH_SECRET
    assert resolve_auth_secret(BHARAT_VISTAAR_PROD_MODEL) == "bharat_prod_private_key"
    assert resolve_auth_secret(BHARAT_VISTAAR_DEV_MODEL) == "bharat_dev_private_key"


def test_resolve_languages():
    assert resolve_languages(VISTAAR_DEV_MODEL) == ("mr", "bhb")
    assert resolve_languages(BHARAT_VISTAAR_PROD_MODEL) == ("en", "hi")
    assert "mr" in resolve_languages(BHARAT_VISTAAR_DEV_MODEL)


def test_voice_bhili_urls_are_catalogued_per_model():
    assert MODEL_VOICE_BHILI_URLS[VISTAAR_PROD_MODEL] == DEFAULT_VOICE_BHILI_PROD_URL
    assert MODEL_VOICE_BHILI_URLS[VISTAAR_DEV_MODEL] == DEFAULT_VOICE_BHILI_DEV_URL
    assert BHARAT_VISTAAR_PROD_MODEL not in MODEL_VOICE_BHILI_URLS
    assert DEFAULT_VOICE_BHILI_PROD_URL.endswith("/api/voice-bhili/")
    assert DEFAULT_VOICE_BHILI_DEV_URL.endswith("/api/voice-bhili/")


def test_yield_word_chunks_from_text():
    assert list(yield_word_chunks_from_text("hello world")) == ["hello ", "world"]


def test_extract_last_user_message():
    context = MagicMock()
    context.get_messages.return_value = [
        {"role": "system", "content": "You are helpful."},
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "latest question"},
    ]
    assert extract_last_user_message(context) == "latest question"


def test_extract_last_user_message_joins_trailing_users():
    context = MagicMock()
    context.get_messages.return_value = [
        {"role": "system", "content": "You are helpful."},
        {"role": "user", "content": "first chunk"},
        {"role": "user", "content": "second chunk"},
    ]
    assert extract_last_user_message(context) == "first chunk second chunk"


def test_parse_bharat_vistaar_voice_delta():
    plain = parse_bharat_vistaar_voice_delta("hello")
    assert plain.audio == "hello"
    assert plain.end_interaction is False
    assert plain.switch_language is None

    audio = parse_bharat_vistaar_voice_delta(
        json.dumps({"type": "audio", "audio": "namaste", "end_interaction": True})
    )
    assert audio.audio == "namaste"
    assert audio.end_interaction is True
    assert audio.switch_language is None

    switch = parse_bharat_vistaar_voice_delta(
        json.dumps({"type": "language_switch", "language": "kn"})
    )
    assert switch.switch_language == "kn"
    assert switch.audio == ""


def test_bharat_vistaar_audio_suffix():
    assert bharat_vistaar_audio_suffix("hello world", "") == ("hello world", "hello world")
    assert bharat_vistaar_audio_suffix("hello world", "hello ") == ("world", "hello world")
    assert bharat_vistaar_audio_suffix("hello ", "hello ") == ("", "hello ")


def test_set_call_id_used_as_session_id(service: MahaVistaarLLMService):
    service.set_call_id("call-abc-123")
    assert service._session_id() == "call-abc-123"


def test_generate_jwt_payload(service: MahaVistaarLLMService, monkeypatch):
    captured: dict = {}

    def fake_encode(payload, key, algorithm):
        captured["payload"] = payload
        captured["key"] = key
        captured["algorithm"] = algorithm
        return "signed-token"

    monkeypatch.setattr(jwt, "encode", fake_encode)
    token = service._generate_jwt()
    assert token == "signed-token"
    assert captured["algorithm"] == "RS256"
    assert captured["key"] == _TEST_PRIVATE_KEY
    assert captured["payload"]["sub"] == "+91-9000000000"
    assert captured["payload"]["iss"] == "voice era"
    assert captured["payload"]["aud"] == "mh-vistaar-voice"
    assert "iat" in captured["payload"]
    assert "exp" in captured["payload"]


def test_participant_phone_disabled_ignores_runtime_phone(
    service: MahaVistaarLLMService, monkeypatch
):
    service._use_participant_phone = False
    service.set_participant_phone("+919876543210")
    assert service._participant_phone is None


def test_generate_jwt_uses_participant_phone_sub(service: MahaVistaarLLMService, monkeypatch):
    captured: dict = {}

    def fake_encode(payload, key, algorithm):
        captured["payload"] = payload
        return "signed-token"

    monkeypatch.setattr(jwt, "encode", fake_encode)
    service.set_participant_phone("+919876543210")
    service._generate_jwt()
    assert captured["payload"]["sub"] == "+91-9876543210"


def test_generate_bharat_vistaar_jwt_payload(monkeypatch):
    captured: dict = {}

    def fake_encode(payload, key, algorithm):
        captured["payload"] = payload
        return "bharat-token"

    monkeypatch.setattr(jwt, "encode", fake_encode)
    service = BharatVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        base_url=DEFAULT_BHARAT_VISTAAR_PROD_URL,
        completions_path=BHARAT_VISTAAR_PROD_PATH,
        model=BHARAT_VISTAAR_PROD_MODEL,
        source_lang="hi",
    )
    service.set_call_id("call-bh-1")
    token = service._generate_jwt()
    assert token == "bharat-token"
    assert captured["payload"]["iss"] == BHARAT_VISTAAR_JWT_ISS
    assert captured["payload"]["user_id"] == "call-bh-1"
    assert captured["payload"]["tenant_id"] == "call-bh-1"


@pytest.mark.asyncio
async def test_stream_vistaar_completions_uses_call_id(
    service: MahaVistaarLLMService, monkeypatch
):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")
    service.set_call_id("call-xyz")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield b"hello world"

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    chunks = [chunk async for chunk in service._stream_vistaar_completions("namaste")]
    assert chunks == ["hello ", "world"]

    mock_client.stream.assert_called_once()
    call_kwargs = mock_client.stream.call_args.kwargs
    assert call_kwargs["params"]["session_id"] == "call-xyz"
    assert call_kwargs["params"]["query"] == "namaste"
    assert call_kwargs["params"]["source_lang"] == "mr"
    assert call_kwargs["headers"]["Authorization"] == "Bearer signed-token"
    assert ADVISORY_TEXT_PARAM not in call_kwargs["params"]


@pytest.fixture
def advisory_service() -> MahaVistaarLLMService:
    return MahaVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        jwt_sub="+91-9000000000",
        base_url="https://vistaar-dev.mahapocra.gov.in",
        model=VISTAAR_DEV_MODEL,
        source_lang="mr",
        target_lang="mr",
        send_greeting_to_llm=True,
    )


def test_extract_initial_spoken_greeting():
    context = LLMContext(
        [
            {"role": "assistant", "content": "Namaste"},
            {"role": "user", "content": "help"},
        ]
    )
    assert extract_initial_spoken_greeting(context) == "Namaste"


@pytest.mark.asyncio
async def test_stream_vistaar_sends_advisory_text_once(
    advisory_service: MahaVistaarLLMService, monkeypatch
):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")
    advisory_service.set_spoken_greeting("Spoken greeting")
    context = LLMContext([{"role": "user", "content": "first"}])

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield b"ok"

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    advisory_service._client = mock_client

    async for _ in advisory_service._stream_vistaar_completions(
        "first", context=context
    ):
        pass
    assert (
        mock_client.stream.call_args.kwargs["params"][ADVISORY_TEXT_PARAM]
        == "Spoken greeting"
    )

    mock_client.stream.reset_mock()
    stream_cm2 = AsyncMock()
    response2 = AsyncMock()
    response2.status_code = 200
    response2.aiter_bytes = aiter_bytes
    stream_cm2.__aenter__.return_value = response2
    stream_cm2.__aexit__.return_value = None
    mock_client.stream.return_value = stream_cm2

    async for _ in advisory_service._stream_vistaar_completions(
        "second", context=context
    ):
        pass
    assert ADVISORY_TEXT_PARAM not in mock_client.stream.call_args.kwargs["params"]


@pytest.mark.asyncio
async def test_stream_vistaar_completions_non_200_raises(
    service: MahaVistaarLLMService, monkeypatch
):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")
    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 500
    response.aread = AsyncMock(return_value=b"server error")
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    with pytest.raises(RuntimeError, match="Vistaar API Error 500"):
        async for _ in service._stream_vistaar_completions("test"):
            pass


def test_incremental_utf8_decode_matches_reference_pattern():
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    part1 = decoder.decode("hello ".encode("utf-8"), final=False)
    part2 = decoder.decode("world".encode("utf-8"), final=False)
    part3 = decoder.decode(b"", final=True)
    assert part1 + part2 + part3 == "hello world"


@pytest.mark.asyncio
async def test_create_llm_passes_configured_languages(monkeypatch):
    from apps.providers.adapters.mahavistaar.service import create_llm

    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")

    cfg = MahaVistaarLLMConfig.model_validate(
        {
            "private_key": _TEST_PRIVATE_KEY,
            "jwt_sub": "+91-9000000000",
            "model": VISTAAR_DEV_MODEL,
            "source_lang": "bhb",
            "target_lang": "bhb",
        }
    )
    service = create_llm(cfg)
    assert isinstance(service, MahaVistaarLLMService)
    assert service._source_lang == "bhb"
    assert service._target_lang == "bhb"
    assert service._use_voice_bhili is True
    assert service._voice_bhili_url == DEFAULT_VOICE_BHILI_DEV_URL
    assert service._is_prod is False

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"response": "ok there"}
    mock_response.text = ""

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.get = AsyncMock(return_value=mock_response)
    service._client = mock_client

    chunks = [chunk async for chunk in service._iter_completions("test")]
    assert chunks == ["ok ", "there"]

    mock_client.get.assert_called_once()
    call_args = mock_client.get.call_args
    assert call_args.args[0] == DEFAULT_VOICE_BHILI_DEV_URL
    assert call_args.kwargs["follow_redirects"] is True
    params = call_args.kwargs["params"]
    assert params["source_lang"] == "bhb"
    assert params["target_lang"] == "bhb"
    assert "Authorization" not in call_args.kwargs["headers"]
    assert call_args.kwargs["headers"]["Accept"] == "application/json"


def test_create_llm_rejects_unsupported_language():
    from apps.providers.adapters.mahavistaar.service import create_llm

    cfg = MahaVistaarLLMConfig.model_validate(
        {
            "private_key": _TEST_PRIVATE_KEY,
            "model": BHARAT_VISTAAR_PROD_MODEL,
            "source_lang": "mr",
            "target_lang": "mr",
        }
    )
    with pytest.raises(ValueError, match="not supported"):
        create_llm(cfg)


def test_create_llm_bharat_requires_bharat_private_key():
    from apps.providers.adapters.mahavistaar.service import create_llm

    cfg = MahaVistaarLLMConfig.model_validate(
        {
            "private_key": _TEST_PRIVATE_KEY,
            "model": BHARAT_VISTAAR_PROD_MODEL,
            "source_lang": "hi",
        }
    )
    with pytest.raises(ValueError, match="bharat_prod_private_key"):
        create_llm(cfg)

    cfg_dev = MahaVistaarLLMConfig.model_validate(
        {
            "private_key": _TEST_PRIVATE_KEY,
            "model": BHARAT_VISTAAR_DEV_MODEL,
            "source_lang": "hi",
        }
    )
    dev_service = create_llm(cfg_dev)
    assert isinstance(dev_service, BharatVistaarLLMService)
    assert dev_service._send_auth is False
    assert dev_service._private_key == ""


@pytest.mark.asyncio
async def test_create_llm_bharat_vistaar_streams_sse(monkeypatch):
    from apps.providers.adapters.mahavistaar.service import create_llm

    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "bharat-token")

    cfg = MahaVistaarLLMConfig.model_validate(
        {
            "private_key": "vistaar-pem-unused",
            "bharat_dev_private_key": _TEST_PRIVATE_KEY,
            "model": BHARAT_VISTAAR_DEV_MODEL,
            "source_lang": "hi",
            "target_lang": "hi",
        }
    )
    service = create_llm(cfg)
    assert isinstance(service, BharatVistaarLLMService)
    assert service._send_auth is False
    assert service._private_key == ""
    assert service._completions_path == BHARAT_VISTAAR_DEV_PATH
    assert service._base_url == DEFAULT_BHARAT_VISTAAR_DEV_URL

    service.set_call_id("call-sse-1")

    delta1 = json.dumps({"audio": "hello ", "end_interaction": False})
    delta2 = json.dumps({"audio": "hello world", "end_interaction": False})
    sse = (
        f'data: {{"choices":[{{"delta":{{"content":{json.dumps(delta1)}}}}}]}}\n'
        f'data: {{"choices":[{{"delta":{{"content":{json.dumps(delta2)}}}}}]}}\n'
        "data: [DONE]\n"
    ).encode("utf-8")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield sse

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    chunks = [
        chunk
        async for chunk in service._stream_chat(
            [{"role": "user", "content": "test"}],
        )
    ]
    assert chunks == ["hello ", "world"]

    mock_client.stream.assert_called_once()
    call_args = mock_client.stream.call_args
    assert call_args.args[0] == "POST"
    assert call_args.args[1] == f"{DEFAULT_BHARAT_VISTAAR_DEV_URL}{BHARAT_VISTAAR_DEV_PATH}"
    assert call_args.kwargs["follow_redirects"] is True
    headers = call_args.kwargs["headers"]
    assert "Authorization" not in headers
    assert headers["X-Language"] == "hi"
    assert headers["X-Session-ID"] == "call-sse-1"
    assert call_args.kwargs["json"]["model"] == BHARAT_VISTAAR_CHAT_MODEL
    assert call_args.kwargs["json"]["stream"] is True


def _bharat_sse(*payloads: dict) -> bytes:
    lines = []
    for payload in payloads:
        delta = json.dumps(payload)
        lines.append(
            f'data: {{"choices":[{{"delta":{{"content":{json.dumps(delta)}}}}}]}}\n'
        )
    lines.append("data: [DONE]\n")
    return "".join(lines).encode("utf-8")


def _attach_bharat_stream(service: BharatVistaarLLMService, payload: bytes) -> None:
    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield payload

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None
    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client


def test_bharat_sync_external_language_updates_source_and_active():
    service = BharatVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        base_url=DEFAULT_BHARAT_VISTAAR_DEV_URL,
        completions_path=BHARAT_VISTAAR_DEV_PATH,
        model=BHARAT_VISTAAR_DEV_MODEL,
        source_lang="or",
    )
    service.sync_external_language("hi")
    assert service._active_lang == "hi"
    assert service._source_lang == "hi"


@pytest.mark.asyncio
async def test_bharat_external_sync_skips_same_language_switch_event(monkeypatch):
    """After LID switches to hi, a matching language_switch event is a no-op."""
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "bharat-token")
    service = BharatVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        base_url=DEFAULT_BHARAT_VISTAAR_DEV_URL,
        completions_path=BHARAT_VISTAAR_DEV_PATH,
        model=BHARAT_VISTAAR_DEV_MODEL,
        source_lang="or",
    )
    service.sync_external_language("hi")

    worker = MagicMock()
    worker.queue_frame = AsyncMock()
    setup = MagicMock()
    setup.pipeline_worker = worker
    setup.observer = None
    service._setup = setup
    service.push_frame = AsyncMock()  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    _attach_bharat_stream(
        service,
        _bharat_sse(
            {"type": "language_switch", "language": "hi"},
            {"type": "audio", "audio": "already hindi", "end_interaction": False},
        ),
    )
    context = LLMContext(messages=[{"role": "user", "content": "hi"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    worker.queue_frame.assert_not_awaited()

    _attach_bharat_stream(
        service,
        _bharat_sse(
            {"type": "language_switch", "language": "od"},
            {"type": "audio", "audio": "now odia", "end_interaction": False},
        ),
    )
    worker.queue_frame.reset_mock()
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    frame, _ = worker.queue_frame.await_args.args
    assert isinstance(frame, LanguageSwitchFrame)
    assert frame.language == "or"


@pytest.mark.asyncio
async def test_bharat_language_switch_event_switches_and_audio_is_spoken(monkeypatch):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "bharat-token")
    service = BharatVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        base_url=DEFAULT_BHARAT_VISTAAR_DEV_URL,
        completions_path=BHARAT_VISTAAR_DEV_PATH,
        model=BHARAT_VISTAAR_DEV_MODEL,
        source_lang="or",
    )
    assert service._source_lang == "od"
    assert service._active_lang == "or"

    _attach_bharat_stream(
        service,
        _bharat_sse(
            {"type": "language_switch", "language": "hi"},
            {"type": "audio", "audio": "नमस्ते किसान", "end_interaction": False},
        ),
    )
    worker = MagicMock()
    worker.queue_frame = AsyncMock()
    setup = MagicMock()
    setup.pipeline_worker = worker
    setup.observer = None
    service._setup = setup
    service.push_frame = AsyncMock()  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "hello"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    frame, direction = worker.queue_frame.await_args.args
    assert isinstance(frame, LanguageSwitchFrame)
    assert frame.language == "hi"
    assert direction == FrameDirection.DOWNSTREAM
    spoken = "".join(call.args[0] for call in service._push_llm_text.await_args_list)
    assert "lang" not in spoken.lower()
    assert "नमस्ते" in spoken
    assert service._source_lang == "hi"
    assert service._client.stream.call_args.kwargs["headers"]["X-Language"] == "od"

    _attach_bharat_stream(
        service,
        _bharat_sse(
            {"type": "language_switch", "language": "od"},
            {"type": "audio", "audio": "ନମସ୍କାର", "end_interaction": False},
        ),
    )
    worker.queue_frame.reset_mock()
    service._push_llm_text.reset_mock()
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    frame, _ = worker.queue_frame.await_args.args
    assert frame.language == "or"
    assert service._source_lang == "od"
    spoken = "".join(call.args[0] for call in service._push_llm_text.await_args_list)
    assert "lang" not in spoken.lower()
    assert "ନମସ୍କାର" in spoken

    assert service._client.stream.call_args.kwargs["headers"]["X-Language"] == "hi"

    _attach_bharat_stream(
        service,
        _bharat_sse(
            {"type": "audio", "audio": "ନମସ୍କାର", "end_interaction": False},
        ),
    )
    worker.queue_frame.reset_mock()
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    worker.queue_frame.assert_not_awaited()


@pytest.mark.asyncio
async def test_bharat_vistaar_non_200_raises(monkeypatch):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "bharat-token")
    service = BharatVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        base_url=DEFAULT_BHARAT_VISTAAR_PROD_URL,
        completions_path=BHARAT_VISTAAR_PROD_PATH,
        model=BHARAT_VISTAAR_PROD_MODEL,
        source_lang="en",
    )

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 500
    response.aread = AsyncMock(return_value=b"server error")
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    with pytest.raises(RuntimeError, match="Bharat Vistaar API Error 500"):
        async for _ in service._stream_chat([{"role": "user", "content": "hi"}]):
            pass
    assert (
        mock_client.stream.call_args.kwargs["headers"]["Authorization"]
        == "Bearer bharat-token"
    )


@pytest.mark.asyncio
async def test_voice_bhili_prod_sends_jwt(monkeypatch):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")
    service = MahaVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        jwt_sub="+91-9000000000",
        base_url="https://voice-prod.mahapocra.gov.in",
        voice_bhili_url=DEFAULT_VOICE_BHILI_PROD_URL,
        model=VISTAAR_PROD_MODEL,
        source_lang="bhb",
        target_lang="bhb",
    )
    assert service._is_prod is True

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"response": "ok"}
    mock_response.text = ""

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.get = AsyncMock(return_value=mock_response)
    service._client = mock_client

    chunks = [chunk async for chunk in service._iter_voice_bhili_text("test")]
    assert chunks == ["ok"]
    headers = mock_client.get.call_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer signed-token"
    assert mock_client.get.call_args.kwargs["follow_redirects"] is True


@pytest.mark.asyncio
async def test_voice_bhili_non_200_raises(monkeypatch):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")
    service = MahaVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        jwt_sub="+91-9000000000",
        base_url="https://vistaar-dev.mahapocra.gov.in",
        voice_bhili_url=DEFAULT_VOICE_BHILI_DEV_URL,
        model=VISTAAR_DEV_MODEL,
        source_lang="bhb",
        target_lang="bhb",
    )

    mock_response = MagicMock()
    mock_response.status_code = 500
    mock_response.text = "server error"

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.get = AsyncMock(return_value=mock_response)
    service._client = mock_client

    with pytest.raises(RuntimeError, match="Voice Bhili API Error 500"):
        async for _ in service._iter_voice_bhili_text("test"):
            pass


def test_response_requests_end_call():
    assert response_requests_end_call("goodbye") is True
    assert response_requests_end_call("Goodbye") is True
    assert response_requests_end_call("goodbye ") is True
    assert response_requests_end_call("bye bye") is False
    assert response_requests_end_call("see you later") is False
    assert response_requests_end_call("Hello, how can I help?") is False
    assert response_requests_end_call("") is False


def test_strip_goodbye_for_tts():
    assert strip_goodbye_for_tts("goodbye") == ""
    assert strip_goodbye_for_tts("goodbye ") == ""
    assert strip_goodbye_for_tts("Goodbye") == ""
    assert strip_goodbye_for_tts("hello world") == "hello world"
    assert strip_goodbye_for_tts("hello goodbye") == "hello"
    assert strip_goodbye_for_tts("hello goodbye ") == "hello "

@pytest.mark.asyncio
async def test_end_call_pushes_end_worker_frame(service: MahaVistaarLLMService):
    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append((frame, direction))

    service.push_frame = capture  # type: ignore[method-assign]
    await end_call(service)
    assert len(pushed) == 1
    frame, direction = pushed[0]
    assert isinstance(frame, EndWorkerFrame)
    assert direction == FrameDirection.DOWNSTREAM


@pytest.mark.asyncio
async def test_vistaar_goodbye_pushes_end_worker_after_response(
    service: MahaVistaarLLMService, monkeypatch
):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield b"goodbye"

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    service._push_llm_text.assert_not_called()
    assert any(isinstance(f, LLMFullResponseStartFrame) for f in pushed)
    assert any(isinstance(f, LLMFullResponseEndFrame) for f in pushed)
    end_idxs = [i for i, f in enumerate(pushed) if isinstance(f, LLMFullResponseEndFrame)]
    worker_idxs = [i for i, f in enumerate(pushed) if isinstance(f, EndWorkerFrame)]
    assert end_idxs and worker_idxs
    assert worker_idxs[0] > end_idxs[0]


@pytest.mark.asyncio
async def test_vistaar_no_goodbye_skips_end_worker(
    service: MahaVistaarLLMService, monkeypatch
):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield b"hello world"

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "hi"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    assert any(isinstance(f, LLMFullResponseEndFrame) for f in pushed)
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)


@pytest.mark.asyncio
async def test_vistaar_spoken_goodbye_defers_end_worker(
    service: MahaVistaarLLMService, monkeypatch
):
    import asyncio

    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield b"thanks goodbye"

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    service._push_llm_text.assert_called()
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)
    assert service._hangup_pending

    await service.process_frame(
        BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM
    )
    if service._mahavistaar_hangup_timer_task is not None:
        await service._mahavistaar_hangup_timer_task
    assert any(isinstance(f, EndWorkerFrame) for f in pushed)


@pytest.mark.asyncio
async def test_vistaar_spoken_goodbye_cancelled_on_interruption(
    service: MahaVistaarLLMService, monkeypatch
):
    import asyncio

    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield b"thanks goodbye"

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    real_sleep = asyncio.sleep

    async def sleep_then_interrupt(_secs: float) -> None:
        await real_sleep(0)
        await service.process_frame(InterruptionFrame(), FrameDirection.UPSTREAM)

    monkeypatch.setattr(asyncio, "sleep", sleep_then_interrupt)

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    assert service._hangup_pending

    await service.process_frame(
        BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM
    )
    if service._mahavistaar_hangup_timer_task is not None:
        await service._mahavistaar_hangup_timer_task
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)


@pytest.mark.asyncio
async def test_bharat_end_interaction_defers_end_worker(monkeypatch):
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "bharat-token")
    service = BharatVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        base_url=DEFAULT_BHARAT_VISTAAR_DEV_URL,
        completions_path=BHARAT_VISTAAR_DEV_PATH,
        model=BHARAT_VISTAAR_DEV_MODEL,
        source_lang="hi",
    )

    delta = json.dumps(
        {"audio": "namaste", "end_interaction": True, "language": "hi"}
    )
    sse = (
        f'data: {{"choices":[{{"delta":{{"content":{json.dumps(delta)}}}}}]}}\n'
        "data: [DONE]\n"
    ).encode("utf-8")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield sse

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    assert any(isinstance(f, LLMFullResponseEndFrame) for f in pushed)
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)
    assert service._hangup_pending


def _bhili_goodbye_service(monkeypatch) -> MahaVistaarLLMService:
    monkeypatch.setattr(jwt, "encode", lambda *args, **kwargs: "signed-token")
    service = MahaVistaarLLMService(
        private_key=_TEST_PRIVATE_KEY,
        jwt_sub="+91-9000000000",
        voice_bhili_url=DEFAULT_VOICE_BHILI_DEV_URL,
        model=VISTAAR_DEV_MODEL,
        source_lang="bhb",
        target_lang="bhb",
    )
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"response": "thanks goodbye"}
    mock_response.text = ""
    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.get = AsyncMock(return_value=mock_response)
    service._client = mock_client
    return service


@pytest.mark.asyncio
async def test_voice_bhili_goodbye_hangup_after_clean_playback(monkeypatch):
    import asyncio

    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    service = _bhili_goodbye_service(monkeypatch)
    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    assert service._hangup_pending

    await service.process_frame(
        BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM
    )
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)
    if service._mahavistaar_hangup_timer_task is not None:
        await service._mahavistaar_hangup_timer_task
    assert any(isinstance(f, EndWorkerFrame) for f in pushed)


@pytest.mark.asyncio
async def test_voice_bhili_no_hangup_between_tts_chunks(monkeypatch):
    service = _bhili_goodbye_service(monkeypatch)
    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    await service.process_frame(
        BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM
    )
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)
    assert service._mahavistaar_hangup_timer_task is not None

    await service.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    assert service._mahavistaar_hangup_timer_task is None
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)


@pytest.mark.asyncio
async def test_voice_bhili_goodbye_cancelled_on_interruption(monkeypatch):
    service = _bhili_goodbye_service(monkeypatch)
    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    await service.process_frame(InterruptionFrame(), FrameDirection.UPSTREAM)
    await service.process_frame(
        BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM
    )
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)


@pytest.mark.asyncio
async def test_voice_bhili_user_started_during_playback_no_hangup(monkeypatch):
    service = _bhili_goodbye_service(monkeypatch)
    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    await service.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    await service.process_frame(UserStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    await service.process_frame(
        BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM
    )
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)
    assert not service._hangup_pending


@pytest.mark.asyncio
async def test_voice_bhili_bot_stopped_before_interruption_no_hangup(monkeypatch):
    import asyncio

    service = _bhili_goodbye_service(monkeypatch)
    pushed: list = []

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    service.push_frame = capture  # type: ignore[method-assign]
    service._push_llm_text = AsyncMock()  # type: ignore[method-assign]
    service.start_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_processing_metrics = AsyncMock()  # type: ignore[method-assign]
    service.start_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]
    service.stop_ttfb_metrics = AsyncMock()  # type: ignore[method-assign]

    real_sleep = asyncio.sleep

    async def sleep_then_interrupt(_secs: float) -> None:
        await real_sleep(0)
        await service.process_frame(InterruptionFrame(), FrameDirection.UPSTREAM)

    monkeypatch.setattr(asyncio, "sleep", sleep_then_interrupt)

    context = LLMContext(messages=[{"role": "user", "content": "bye"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    await service.process_frame(
        BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM
    )
    if service._mahavistaar_hangup_timer_task is not None:
        await service._mahavistaar_hangup_timer_task
    assert not any(isinstance(f, EndWorkerFrame) for f in pushed)