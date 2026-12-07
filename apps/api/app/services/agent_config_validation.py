"""Validate agent model configs: reject secrets, validate settings via providers."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from apps.providers.base import Kind
from apps.providers.languages import LANGUAGES
from apps.providers.schema import (
    UnknownProviderError,
    _auth_field_names,
    _config_catalog,
    _config_class,
)

from app.models.schemas import AgentConfigPayload, AgentKnowledgeBase, AgentModels
from app.services.language_code_migration import LANGUAGE_RENAMES

KB_TOOL_LLM_PROVIDERS = frozenset({"openai", "groq", "azure_openai", "anthropic"})
# Discriminator / display fields from provider config classes — not agent settings.
_PERSISTED_OMIT = frozenset({"kind", "name"})
# Nested stt/tts language may be a vendor wire code (e.g. Sarvam ``hi-IN``).
# Only reject retired VoicEra ids there; top-level keys still require LANGUAGES.


class AgentConfigValidationError(ValueError):
    """Raised when agent config fails validation."""


def _forbidden_field_names(cls: type[Any]) -> set[str]:
    catalog = _config_catalog(cls)
    return _auth_field_names(cls) | set(catalog.get("secrets") or [])


def _placeholder_value(annotation: Any) -> Any:
    origin = getattr(annotation, "__origin__", None)
    if origin is list:
        return ["x"]
    args = getattr(annotation, "__args__", ())
    if args and any(
        getattr(a, "__origin__", None) is list or a is list for a in args
    ):
        # e.g. str | list[str]
        return "x"
    return "x"


def validate_persisted_model_config(kind: Kind, data: dict[str, Any]) -> dict[str, Any]:
    """Validate one STT/TTS/LLM blob and return secret-free dump."""
    if not isinstance(data, dict):
        raise AgentConfigValidationError(f"{kind.value}_config must be an object")
    provider = data.get("provider")
    if not provider or not isinstance(provider, str):
        raise AgentConfigValidationError(
            f"{kind.value}_config.provider is required"
        )

    if "language" in data and data["language"] is not None:
        lang = str(data["language"]).strip()
        if lang in LANGUAGE_RENAMES:
            canonical = LANGUAGE_RENAMES[lang]
            raise AgentConfigValidationError(
                f"{kind.value}_config.language {lang!r} is a legacy id; "
                f"use {canonical!r} (or the vendor wire code for this model)"
            )

    try:
        cls = _config_class(kind, provider)
    except UnknownProviderError as exc:
        raise AgentConfigValidationError(str(exc)) from exc

    forbidden = _forbidden_field_names(cls)
    present_secrets = sorted(forbidden & set(data))
    if present_secrets:
        raise AgentConfigValidationError(
            f"{kind.value}_config must not include secret/auth fields: "
            + ", ".join(present_secrets)
        )

    payload = dict(data)
    for name in forbidden:
        field = cls.model_fields.get(name)
        if field is None or name in payload:
            continue
        if field.is_required():
            payload[name] = _placeholder_value(field.annotation)

    try:
        validated = cls.model_validate(payload)
    except ValidationError as exc:
        raise AgentConfigValidationError(
            f"Invalid {kind.value}_config: {exc.errors()}"
        ) from exc

    dumped = validated.model_dump(
        mode="python", exclude=forbidden | _PERSISTED_OMIT
    )
    # Drop None-only noise; keep provider/model/settings (not kind/name).
    return {key: value for key, value in dumped.items() if value is not None}


def _validate_agent_models(models: AgentModels, *, label: str) -> AgentModels:
    try:
        return AgentModels(
            stt_config=validate_persisted_model_config(Kind.STT, models.stt_config),
            tts_config=validate_persisted_model_config(Kind.TTS, models.tts_config),
            llm_config=validate_persisted_model_config(Kind.LLM, models.llm_config),
        )
    except AgentConfigValidationError as exc:
        raise AgentConfigValidationError(f"{label}: {exc}") from exc


def _validate_knowledge_base(
    kb: AgentKnowledgeBase,
    *,
    org_id: str | None,
    llm_provider: str | None,
) -> AgentKnowledgeBase:
    """Validate knowledge-base settings when enabled."""
    if not kb.enabled:
        return kb

    document_ids = [d.strip() for d in kb.document_ids if d and d.strip()]
    if not document_ids:
        raise AgentConfigValidationError(
            "knowledge_base.document_ids must be non-empty when enabled"
        )

    if kb.mode == "tool":
        provider = (llm_provider or "").strip().lower()
        if provider not in KB_TOOL_LLM_PROVIDERS:
            raise AgentConfigValidationError(
                "knowledge_base.mode 'tool' requires an LLM provider that supports "
                f"function calling ({', '.join(sorted(KB_TOOL_LLM_PROVIDERS))}); "
                f"got {llm_provider!r}"
            )

    if org_id:
        from app.services import knowledge_service

        try:
            knowledge_service.assert_documents_ready(org_id, document_ids)
        except knowledge_service.KnowledgeDocumentNotReadyError as exc:
            raise AgentConfigValidationError(exc.message) from exc

    return kb.model_copy(update={"document_ids": document_ids})


def validate_agent_config(
    config: AgentConfigPayload,
    *,
    org_id: str | None = None,
) -> AgentConfigPayload:
    """Validate prompts/language and strip/validate model configs."""
    greeting = (config.prompts.greeting_message or "").strip()
    if not greeting:
        raise AgentConfigValidationError("prompts.greeting_message is required")

    primary = (config.language.primary or "").strip()
    if not primary:
        raise AgentConfigValidationError("language.primary is required")
    if primary not in LANGUAGES:
        raise AgentConfigValidationError(
            f"language.primary {primary!r} is not a valid BCP 47 language id"
        )

    secondary: list[str] = []
    for raw in config.language.secondary or []:
        sid = str(raw or "").strip()
        if not sid:
            continue
        if sid not in LANGUAGES:
            raise AgentConfigValidationError(
                f"language.secondary contains invalid language id {sid!r}"
            )
        if sid not in secondary and sid != primary:
            secondary.append(sid)

    for key in config.custom_variables:
        if not isinstance(key, str) or not key.strip():
            raise AgentConfigValidationError(
                "custom_variables keys must be non-empty strings"
            )

    # Schema already normalized legacy shapes into language-keyed models.
    models = config.models or {}
    if not models:
        raise AgentConfigValidationError("models is required")

    if primary not in models:
        raise AgentConfigValidationError(
            f"models must include an entry for primary language {primary!r}"
        )

    validated_models: dict[str, AgentModels] = {}
    for lang_id, stack in models.items():
        cleaned = (lang_id or "").strip()
        if not cleaned:
            raise AgentConfigValidationError(
                "models keys must be non-empty language ids"
            )
        if cleaned not in LANGUAGES:
            raise AgentConfigValidationError(
                f"models key {cleaned!r} is not a valid BCP 47 language id"
            )
        validated_models[cleaned] = _validate_agent_models(
            stack, label=f"models[{cleaned!r}]"
        )

    primary_models = validated_models[primary]
    llm_provider = str(primary_models.llm_config.get("provider") or "")
    knowledge_base = _validate_knowledge_base(
        config.knowledge_base,
        org_id=org_id,
        llm_provider=llm_provider,
    )

    return config.model_copy(
        update={
            "prompts": config.prompts.model_copy(
                update={"greeting_message": greeting}
            ),
            "language": config.language.model_copy(
                update={"primary": primary, "secondary": secondary}
            ),
            "models": validated_models,
            "knowledge_base": knowledge_base,
        }
    )
