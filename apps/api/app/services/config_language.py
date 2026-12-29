"""Language validation for persisted provider model configs."""

from __future__ import annotations

from typing import Any

from apps.providers.base import Kind
from apps.providers.languages import LANGUAGES

from app.services.language_code_migration import LANGUAGE_RENAMES


def _vendor_language_codes(cls: type[Any], data: dict[str, Any]) -> set[str]:
    """Vendor language codes the provider declares for the selected model."""
    field = cls.model_fields.get("language")
    extra = getattr(field, "json_schema_extra", None)
    by_model = extra.get("language_codes") if isinstance(extra, dict) else None
    if not isinstance(by_model, dict):
        return set()
    model = data.get("model")
    if not model:
        model_field = cls.model_fields.get("model")
        model = model_field.default if model_field is not None else None
    mappings = [by_model[model]] if model in by_model else list(by_model.values())
    return {code for mapping in mappings for code in mapping.values()}


def validate_config_language(
    kind: Kind, cls: type[Any], data: dict[str, Any]
) -> str | None:
    """Return an error message for legacy/invalid language values, else None."""
    raw = data.get("language")
    lang = str(raw).strip() if raw is not None else ""
    if not lang:
        return None
    if lang in LANGUAGE_RENAMES:
        return (
            f"{kind.value}_config.language {lang!r} is a legacy id, not a valid "
            f"BCP 47 language id; use {LANGUAGE_RENAMES[lang]!r}"
        )
    if lang in LANGUAGES or lang in _vendor_language_codes(cls, data):
        return None
    return f"{kind.value}_config.language {lang!r} is not a valid BCP 47 language id"
