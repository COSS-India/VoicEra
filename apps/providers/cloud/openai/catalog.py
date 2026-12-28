"""OpenAI model catalog."""

from ...capabilities import expand_settings

# gpt-4.1 and gpt-4.1-mini shut down on 2027-01-14 (replacement: gpt-6-luna,
# not yet tested here). The gpt-5 family is already gone.
LLM_MODELS: tuple[str, ...] = (
    "gpt-4.1",
    "gpt-4.1-mini",
)

DEFAULT_LLM_MODEL = "gpt-4.1"

TTS_VOICES: tuple[str, ...] = (
    "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse",
)

DEFAULT_TTS_VOICE = "alloy"

# Voice preview calls this directly (URL allowlist: never built from request data).
TTS_ENDPOINT = "https://api.openai.com/v1/audio/speech"

# gpt-4o-transcribe is multilingual (Whisper-class ISO 639-1).
_WHISPER = {
    "en": "en",
    "hi": "hi",
    "bn": "bn",
    "ta": "ta",
    "te": "te",
    "gu": "gu",
    "kn": "kn",
    "ml": "ml",
    "mr": "mr",
    "pa": "pa",
    "as": "as",
    "ur": "ur",
    "ne": "ne",
    "sa": "sa",
    "sd": "sd",
}

_TTS_LANGS = {
    "en": "en",
    "hi": "hi",
}

STT_CAPABILITIES: dict[str, dict] = {
    "gpt-4o-transcribe": {
        "languages": dict(_WHISPER),
        "settings": expand_settings(_WHISPER, {}),
    },
}

# Pipecat OpenAITTSSettings has no language field — voice set is global.
TTS_CAPABILITIES: dict[str, dict] = {
    "gpt-4o-mini-tts": {
        "languages": dict(_TTS_LANGS),
        "settings": expand_settings(
            _TTS_LANGS,
            {
                "voice": {
                    "default": DEFAULT_TTS_VOICE,
                    "options": list(TTS_VOICES),
                    "input_type": "dropdown",
                },
            },
        ),
    },
}
