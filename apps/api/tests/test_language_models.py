"""API-level tests for language-keyed agent ``models`` configuration."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.models.schemas import AgentConfigPayload, AgentCreateRequest
from apps.providers.base import Kind

from app.services.agent_config_validation import (
    AgentConfigValidationError,
    validate_agent_config,
    validate_persisted_model_config,
)


def _openai_stack(*, language: str, voice: str) -> dict[str, Any]:
    return {
        "stt_config": {
            "provider": "openai",
            "model": "gpt-4o-transcribe",
            "language": language,
        },
        "tts_config": {
            "provider": "openai",
            "model": "gpt-4o-mini-tts",
            "voice": voice,
            "language": language,
        },
        "llm_config": {"provider": "openai", "model": "gpt-4o-mini"},
    }


def test_validate_hi_ml_models():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Namaste",
            },
            "language": {"primary": "hi", "secondary": ["ml"]},
            "models": {
                "hi": _openai_stack(language="hi", voice="alloy"),
                "ml": _openai_stack(language="ml", voice="shimmer"),
            },
        }
    )
    validated = validate_agent_config(config)
    assert validated.language.primary == "hi"
    assert validated.language.switch_mode == "dls"
    assert set(validated.models) == {"hi", "ml"}
    assert validated.models["hi"].tts_config["voice"] == "alloy"
    assert validated.models["ml"].tts_config["voice"] == "shimmer"
    dumped = validated.model_dump(mode="python")
    assert "language_models" not in dumped
    assert "stt_config" not in dumped["models"]


def test_language_switch_mode_lid():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Namaste",
            },
            "language": {
                "primary": "hi",
                "secondary": ["ml"],
                "switch_mode": "lid",
            },
            "models": {
                "hi": _openai_stack(language="hi", voice="alloy"),
                "ml": _openai_stack(language="ml", voice="shimmer"),
            },
        }
    )
    validated = validate_agent_config(config)
    assert validated.language.switch_mode == "lid"


def test_language_switch_mode_hybrid():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Namaste",
            },
            "language": {
                "primary": "hi",
                "secondary": ["ml"],
                "switch_mode": "hybrid",
            },
            "models": {
                "hi": _openai_stack(language="hi", voice="alloy"),
                "ml": _openai_stack(language="ml", voice="shimmer"),
            },
        }
    )
    validated = validate_agent_config(config)
    assert validated.language.switch_mode == "hybrid"
    assert validated.language.lid_min_seconds == 1.0


def test_language_lid_min_seconds():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Namaste",
            },
            "language": {
                "primary": "hi",
                "secondary": ["ml"],
                "switch_mode": "lid",
                "lid_min_seconds": 2.5,
            },
            "models": {
                "hi": _openai_stack(language="hi", voice="alloy"),
                "ml": _openai_stack(language="ml", voice="shimmer"),
            },
        }
    )
    validated = validate_agent_config(config)
    assert validated.language.lid_min_seconds == 2.5


def test_language_switch_mode_legacy_llm_tool_maps_to_dls():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Namaste",
            },
            "language": {
                "primary": "hi",
                "secondary": ["ml"],
                "switch_mode": "llm_tool",
            },
            "models": {
                "hi": _openai_stack(language="hi", voice="alloy"),
                "ml": _openai_stack(language="ml", voice="shimmer"),
            },
        }
    )
    validated = validate_agent_config(config)
    assert validated.language.switch_mode == "dls"


def test_validate_legacy_flat_models_only():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Hello",
            },
            "language": {"primary": "en", "secondary": []},
            "models": _openai_stack(language="en", voice="alloy"),
        }
    )
    validated = validate_agent_config(config)
    assert set(validated.models) == {"en"}
    assert validated.models["en"].tts_config["voice"] == "alloy"


def test_legacy_language_models_folded_into_models():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Namaste",
            },
            "language": {"primary": "hi", "secondary": ["ml"]},
            "language_models": {
                "hi": _openai_stack(language="hi", voice="alloy"),
                "ml": _openai_stack(language="ml", voice="shimmer"),
            },
            # Flat primary alias from older documents — ignored when the map exists.
            "models": _openai_stack(language="hi", voice="alloy"),
        }
    )
    validated = validate_agent_config(config)
    assert set(validated.models) == {"hi", "ml"}
    dumped = validated.model_dump(mode="python")
    assert "language_models" not in dumped


def test_models_missing_secondary_rejected_at_schema():
    with pytest.raises(ValidationError):
        AgentConfigPayload.model_validate(
            {
                "prompts": {
                    "system_prompt": "Helpful agent",
                    "greeting_message": "Namaste",
                },
                "language": {"primary": "hi", "secondary": ["ml"]},
                "models": {
                    "hi": _openai_stack(language="hi", voice="alloy"),
                },
            }
        )


def test_create_example_uses_language_keyed_models():
    extras = AgentCreateRequest.model_config.get("json_schema_extra") or {}
    example = extras["examples"][0]
    payload = AgentCreateRequest.model_validate(example)
    assert "language_models" not in example["config"]
    assert "en" in payload.config.models
    assert payload.config.models["en"].stt_config["provider"] == "deepgram"


def test_persisted_configs_omit_kind_and_name():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {
                "system_prompt": "Helpful agent",
                "greeting_message": "Hello",
            },
            "language": {"primary": "en", "secondary": []},
            "models": {"en": _openai_stack(language="en", voice="alloy")},
        }
    )
    validated = validate_agent_config(config)
    stt = validated.models["en"].stt_config
    assert "kind" not in stt
    assert "name" not in stt
    assert stt["provider"] == "openai"


def test_validate_rejects_empty_greeting():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {"system_prompt": "x", "greeting_message": "  "},
            "language": {"primary": "en", "secondary": []},
            "models": {"en": _openai_stack(language="en", voice="alloy")},
        }
    )
    with pytest.raises(AgentConfigValidationError):
        validate_agent_config(config)


@pytest.mark.parametrize("legacy_id", ["od", "bh"])
def test_validate_rejects_legacy_non_bcp47_language_ids(legacy_id: str):
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {"system_prompt": "x", "greeting_message": "Hello"},
            "language": {"primary": legacy_id, "secondary": []},
            "models": {legacy_id: _openai_stack(language=legacy_id, voice="alloy")},
        }
    )
    with pytest.raises(AgentConfigValidationError, match="BCP 47"):
        validate_agent_config(config)


def test_validate_accepts_bcp47_odia_and_bhili():
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {"system_prompt": "x", "greeting_message": "Hello"},
            "language": {"primary": "or", "secondary": ["bhb"]},
            "models": {
                "or": _openai_stack(language="or", voice="alloy"),
                "bhb": _openai_stack(language="bhb", voice="alloy"),
            },
        }
    )
    validated = validate_agent_config(config)
    assert validated.language.primary == "or"
    assert validated.language.secondary == ["bhb"]
    assert set(validated.models) == {"or", "bhb"}


@pytest.mark.parametrize("legacy_id", ["od", "bh"])
def test_validate_rejects_legacy_nested_model_language(legacy_id: str):
    """Top-level keys can be BCP 47 while nested stt/tts language is still legacy."""
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {"system_prompt": "x", "greeting_message": "Hello"},
            "language": {"primary": "or", "secondary": []},
            "models": {
                "or": _openai_stack(language=legacy_id, voice="alloy"),
            },
        }
    )
    with pytest.raises(AgentConfigValidationError, match="legacy"):
        validate_agent_config(config)


def test_validate_accepts_vendor_wire_code_in_nested_language():
    """Wizard stores vendor codes (e.g. Sarvam hi-IN) in stt/tts language fields."""
    config = AgentConfigPayload.model_validate(
        {
            "prompts": {"system_prompt": "x", "greeting_message": "Hello"},
            "language": {"primary": "hi", "secondary": []},
            "models": {
                "hi": {
                    "stt_config": {
                        "provider": "sarvam",
                        "model": "saaras:v3",
                        "language": "hi-IN",
                    },
                    "tts_config": {
                        "provider": "sarvam",
                        "model": "bulbul:v3",
                        "voice": "shubh",
                        "language": "hi-IN",
                    },
                    "llm_config": {"provider": "openai", "model": "gpt-4o-mini"},
                }
            },
        }
    )
    validated = validate_agent_config(config)
    assert validated.models["hi"].tts_config["language"] == "hi-IN"


def test_persisted_sarvam_tts_accepts_vendor_code():
    out = validate_persisted_model_config(
        Kind.TTS,
        {"provider": "sarvam", "model": "bulbul:v3", "language": "hi-IN", "voice": "shubh"},
    )
    assert out["language"] == "hi-IN"


def test_persisted_sarvam_stt_accepts_vendor_code():
    validate_persisted_model_config(
        Kind.STT, {"provider": "sarvam", "model": "saaras:v3", "language": "en-IN"}
    )


def test_persisted_sarvam_tts_accepts_canonical_id():
    validate_persisted_model_config(
        Kind.TTS,
        {"provider": "sarvam", "model": "bulbul:v3", "language": "hi", "voice": "shubh"},
    )


def test_persisted_openai_tts_rejects_foreign_vendor_code():
    with pytest.raises(AgentConfigValidationError, match="BCP 47"):
        validate_persisted_model_config(
            Kind.TTS,
            {
                "provider": "openai",
                "model": "gpt-4o-mini-tts",
                "language": "hi-IN",
                "voice": "alloy",
            },
        )


def test_persisted_sarvam_tts_rejects_unknown_language():
    with pytest.raises(AgentConfigValidationError, match="BCP 47"):
        validate_persisted_model_config(
            Kind.TTS,
            {"provider": "sarvam", "model": "bulbul:v3", "language": "xx-YY", "voice": "shubh"},
        )


def test_persisted_sarvam_tts_rejects_legacy_id():
    with pytest.raises(AgentConfigValidationError, match="legacy"):
        validate_persisted_model_config(
            Kind.TTS,
            {"provider": "sarvam", "model": "bulbul:v3", "language": "od", "voice": "shubh"},
        )
