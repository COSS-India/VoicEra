"""Map model-native LID labels onto VoicERA canonical language ids."""

from __future__ import annotations

# Framewise/BhashaLID returns lowercase full names.
BHASHALID_LABELS: dict[str, str] = {
    "assamese": "as",
    "bengali": "bn",
    "bodo": "brx",
    "dogri": "doi",
    "english": "en",
    "gujarati": "gu",
    "hindi": "hi",
    "kannada": "kn",
    "kashmiri": "ks",
    "konkani": "kok",
    "maithili": "mai",
    "malayalam": "ml",
    "manipuri": "mni",
    "marathi": "mr",
    "nepali": "ne",
    "odia": "or",
    "punjabi": "pa",
    "sanskrit": "sa",
    "santali": "sat",
    "sindhi": "sd",
    "tamil": "ta",
    "telugu": "te",
    "urdu": "ur",
}


def resolve_configured_language(
    label: str,
    configured: list[str] | set[str] | tuple[str, ...],
    mapping: dict[str, str] | None = None,
) -> str | None:
    """Return a configured VoicERA language id for a model label, or ``None``.

    ``english`` prefers an exact ``en`` match, then any configured ``en-*``
    variant in the order they appear in ``configured``.
    """
    raw = (label or "").strip().lower()
    if not raw:
        return None

    allowed = [str(x).strip() for x in configured if str(x).strip()]
    if not allowed:
        return None
    allowed_set = set(allowed)

    table = mapping if mapping is not None else BHASHALID_LABELS
    canonical = table.get(raw)
    if canonical is None:
        if raw in allowed_set:
            return raw
        return None

    if canonical == "en":
        if "en" in allowed_set:
            return "en"
        for lang in allowed:
            if lang.lower().startswith("en"):
                return lang
        return None

    if canonical in allowed_set:
        return canonical
    return None
