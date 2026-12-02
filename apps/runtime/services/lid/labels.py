"""Map Anuvani-LID labels onto VoicERA canonical language ids."""

from __future__ import annotations

# Anuvani returns lowercase full names; VoicERA uses short BCP-47-ish ids.
ANUVANI_TO_CANONICAL: dict[str, str] = {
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
    anuvani_label: str,
    configured: list[str] | set[str] | tuple[str, ...],
) -> str | None:
    """Return a configured VoicERA language id for an Anuvani label, or ``None``.

    ``english`` prefers an exact ``en`` match, then any configured ``en-*`` variant
    in the order they appear in ``configured``.
    """
    label = (anuvani_label or "").strip().lower()
    if not label:
        return None

    allowed = [str(x).strip() for x in configured if str(x).strip()]
    if not allowed:
        return None
    allowed_set = set(allowed)

    canonical = ANUVANI_TO_CANONICAL.get(label)
    if canonical is None:
        # Already a canonical id, or unknown label
        if label in allowed_set:
            return label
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
