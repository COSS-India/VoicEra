"""Tests for the Amul voice LLM adapter."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.providers.adapters.amul.catalog import (
    DEFAULT_LLM_MODEL,
    DEFAULT_URL,
    DEFAULT_USER_ID,
    VOICE_LANG_CODES,
    VOICE_PATH,
    resolve_base_url,
)
from apps.providers.adapters.amul.config import AmulLLMConfig
from apps.providers.adapters.amul.llm import AmulLLMService, extract_last_user_message
from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from pipecat.frames.frames import LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection


def test_resolve_base_url_default_and_override():
    assert resolve_base_url(None) == DEFAULT_URL
    assert resolve_base_url("https://dev.amulai.in/") == "https://dev.amulai.in"


def test_voice_lang_codes_include_telugu():
    assert "te" in VOICE_LANG_CODES


def test_extract_last_user_message_joins_trailing_users():
    context = MagicMock()
    context.get_messages.return_value = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "how many"},
        {"role": "user", "content": "animals"},
    ]
    assert extract_last_user_message(context) == "how many animals"


def test_create_llm_requires_token():
    from apps.providers.adapters.amul.service import create_llm

    missing = AmulLLMConfig.model_validate({})
    with pytest.raises(ValueError, match="bearer_token"):
        create_llm(missing)


def test_create_llm_uses_fixed_eval_defaults():
    from apps.providers.adapters.amul.llm import AmulLLMService
    from apps.providers.adapters.amul.service import create_llm

    service = create_llm(AmulLLMConfig.model_validate({"bearer_token": "eval-token"}))
    assert isinstance(service, AmulLLMService)
    assert service._base_url == DEFAULT_URL
    assert service._user_id == DEFAULT_USER_ID


@pytest.mark.asyncio
async def test_stream_voice_sends_bearer_and_reuses_call_id():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
        user_id=DEFAULT_USER_ID,
    )
    service.set_call_id("eval-gu-1")

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        text = "ભાવેશ પટેલ"
        raw = text.encode("utf-8")
        yield raw[:4]
        yield raw[4:]

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    chunks = [chunk async for chunk in service._stream_voice("મારી પાસે કેટલા પશુ છે?")]
    assert "".join(chunks) == "ભાવેશ પટેલ"

    mock_client.stream.assert_called_once()
    call = mock_client.stream.call_args
    assert call.args == ("GET", f"{DEFAULT_URL}{VOICE_PATH}")
    assert call.kwargs["follow_redirects"] is True
    assert call.kwargs["headers"]["Authorization"] == "Bearer eval-token"
    params = call.kwargs["params"]
    assert params["query"] == "મારી પાસે કેટલા પશુ છે?"
    assert params["session_id"] == "eval-gu-1"
    assert "source_lang" not in params
    assert "target_lang" not in params
    assert params["user_id"] == DEFAULT_USER_ID

    mock_client.stream.reset_mock()
    _ = [chunk async for chunk in service._stream_voice("ફરી")]
    later = mock_client.stream.call_args.kwargs["params"]
    assert "source_lang" not in later
    assert "target_lang" not in later
    assert later["session_id"] == "eval-gu-1"


@pytest.mark.asyncio
async def test_stream_voice_non_200_raises():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 401
    response.aread = AsyncMock(return_value=b"unauthorized")
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None

    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    with pytest.raises(RuntimeError, match="Amul API Error 401"):
        async for _ in service._stream_voice("How many animals do I have?"):
            pass
    assert "source_lang" not in mock_client.stream.call_args.kwargs["params"]


def _mock_stream(service: AmulLLMService, payload: bytes) -> None:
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


def _bind_pipeline(service: AmulLLMService) -> AsyncMock:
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
    return worker.queue_frame


@pytest.mark.asyncio
async def test_lang_marker_queues_switch_and_is_not_spoken():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    _mock_stream(service, b"<lang:hi> aapke paas 4 pashu hain")
    queue_frame = _bind_pipeline(service)

    context = LLMContext(messages=[{"role": "user", "content": "I want to speak in Hindi"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    frame, direction = queue_frame.await_args.args
    assert isinstance(frame, LanguageSwitchFrame)
    assert frame.language == "hi"
    assert direction == FrameDirection.DOWNSTREAM
    pushed_switch = next(
        call.args[0]
        for call in service.push_frame.await_args_list
        if isinstance(call.args[0], LanguageSwitchFrame)
    )
    assert pushed_switch.language == "hi"
    spoken = "".join(call.args[0] for call in service._push_llm_text.await_args_list)
    assert "lang" not in spoken.lower()
    assert "aapke" in spoken


@pytest.mark.asyncio
async def test_repeat_marker_does_not_switch_again():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "hello"}])

    _mock_stream(service, b"<lang:en> you have five animals")
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    _mock_stream(service, b"<lang:en> anything else")
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    assert queue_frame.await_count == 1
    frame, _ = queue_frame.await_args_list[0].args
    assert frame.language == "en"


@pytest.mark.asyncio
async def test_split_marker_is_held_until_complete():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )

    stream_cm = AsyncMock()
    response = AsyncMock()
    response.status_code = 200

    async def aiter_bytes():
        yield b"<lang:k"
        yield b"n> nimage bali 4 pranigalu"

    response.aiter_bytes = aiter_bytes
    stream_cm.__aenter__.return_value = response
    stream_cm.__aexit__.return_value = None
    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.stream.return_value = stream_cm
    service._client = mock_client

    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "kannada"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    frame, _ = queue_frame.await_args.args
    assert frame.language == "kn"
    spoken = "".join(call.args[0] for call in service._push_llm_text.await_args_list)
    assert "<" not in spoken
    assert "nimage" in spoken


@pytest.mark.asyncio
async def test_te_lang_marker_switches_tts():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model=DEFAULT_LLM_MODEL,
    )
    service.set_allowed_languages(["te", "hi", "en"])

    _mock_stream(
        service,
        "<lang:te> మీ వద్ద నాలుగు పశువులు ఉన్నాయి.".encode(),
    )
    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "telugu turn"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    frame, _ = queue_frame.await_args.args
    assert frame.language == "te"
    spoken = _spoken(service)
    assert "పశువులు" in spoken
    assert "<lang:" not in spoken


@pytest.mark.asyncio
async def test_unknown_marker_is_not_a_language_switch():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    _mock_stream(service, b"<lang:bhb> hello")
    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "hello"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    queue_frame.assert_not_awaited()
    spoken = "".join(call.args[0] for call in service._push_llm_text.await_args_list)
    assert spoken == ""


def _spoken(service: AmulLLMService) -> str:
    return "".join(call.args[0] for call in service._push_llm_text.await_args_list)


@pytest.mark.asyncio
async def test_reply_without_marker_is_spoken_in_the_current_language():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    service.set_allowed_languages(["hi", "en"])
    _mock_stream(service, "નમસ્તે. કૃપા કરીને મને જણાવો.".encode())
    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "hello"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    queue_frame.assert_not_awaited()
    assert "નમસ્તે" in _spoken(service)
    assert not any(isinstance(call.args[0], LanguageSwitchFrame) for call in service.push_frame.await_args_list)


@pytest.mark.asyncio
async def test_disallowed_marker_is_not_spoken_or_switched():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    service.set_allowed_languages(["hi", "en"])
    _mock_stream(service, "<lang:gu> નમસ્તે.".encode())
    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "hello"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    queue_frame.assert_not_awaited()
    assert _spoken(service) == ""


@pytest.mark.asyncio
async def test_marker_in_the_agent_list_switches_and_is_spoken():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    service.set_allowed_languages(["hi", "en"])
    _mock_stream(service, "<lang:hi> નમસ્તે.".encode())
    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "hello"}])
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    frame, _ = queue_frame.await_args.args
    assert frame.language == "hi"
    assert "નમસ્તે" in _spoken(service)
    assert "lang" not in _spoken(service).lower()


@pytest.mark.asyncio
async def test_hindi_and_english_still_speak_when_those_are_enabled():
    service = AmulLLMService(
        bearer_token="eval-token",
        base_url=DEFAULT_URL,
        model="amul-dev (Hindi, Marathi, Gujarati, English, Kannada)",
    )
    service.set_allowed_languages(["hi", "en"])
    queue_frame = _bind_pipeline(service)
    context = LLMContext(messages=[{"role": "user", "content": "hello"}])

    _mock_stream(service, "<lang:en> you have five animals".encode())
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    _mock_stream(service, "नमस्ते। आपके पशु को क्या समस्या है?".encode())
    await service.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    spoken = _spoken(service)
    assert "five animals" in spoken
    assert "नमस्ते" in spoken
    assert queue_frame.await_count == 1
    frame, _ = queue_frame.await_args_list[0].args
    assert frame.language == "en"
