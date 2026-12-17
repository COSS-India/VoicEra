"""Every VoicEra agent speaks as a woman.

All agent voices are female, and the builder's own agents already carry this
rule in their prompt (apps/api/app/services/demo/data/prompts/base.md). An
agent made in the workspace wizard runs on the prompt its builder wrote, so
the rule is added here, at the start of every call: in Hindi it says
"main kar sakti hoon", never "sakta".

The examples are a copy of apps/api/app/services/demo/data/prompts/
gender_examples.json (this container doesn't ship the API's files); a test
keeps the two the same.
"""

from __future__ import annotations

from typing import Any

# A prompt that already says this needs nothing more (the builder's agents).
MARKER = "feminine forms when you speak about yourself"

RULE = (
    "You are a woman. Always use feminine forms when you speak about yourself. "
    "Address the caller with respect and never assume their gender."
)

# language code: (name, how to speak about herself, what never to say)
EXAMPLES: dict[str, tuple[str, str, str]] = {
    "hi": ("Hindi", "मैं आपकी मदद कर सकती हूँ। मैं समझ गई।", "कर सकता हूँ, समझ गया, बोल रहा हूँ"),
    "mr": ("Marathi", "मी तुम्हाला मदत करू शकते. मी समजले.", "करू शकतो, मी समजलो, बोलतो"),
    "gu": ("Gujarati", "હું સમજી ગઈ.", "હું સમજી ગયો, બોલતો"),
    "pa": ("Punjabi", "ਮੈਂ ਤੁਹਾਡੀ ਮਦਦ ਕਰ ਸਕਦੀ ਹਾਂ। ਮੈਂ ਸਮਝ ਗਈ।", "ਕਰ ਸਕਦਾ ਹਾਂ, ਸਮਝ ਗਿਆ, ਬੋਲ ਰਿਹਾ ਹਾਂ"),
    "kn": ("Kannada", "ನಾನು ನಿಮ್ಮ ಸಹಾಯಕಿ.", "ನಾನು ನಿಮ್ಮ ಸಹಾಯಕ"),
    "te": ("Telugu", "నేను మీ సహాయకురాలిని.", "నేను మీ సహాయకుడిని"),
    "ta": ("Tamil", "நான் உங்கள் உதவியாளர். (respectful, neutral)", "நான் உங்கள் உதவியாளன்"),
    "ml": ("Malayalam", "ഞാൻ നിങ്ങളുടെ സഹായിയാണ്. (neutral)", "Masculine self-descriptions"),
    "bn": ("Bengali", "Verbs carry no gender; use neutral self-descriptions.", "Masculine self-descriptions"),
    "as": ("Assamese", "Verbs carry no gender; use neutral self-descriptions.", "Masculine self-descriptions"),
    "or": ("Odia", "Verbs carry no gender; use neutral self-descriptions.", "Masculine self-descriptions"),
    "en": ("English", "I'm your assistant.", "Spokesman, chairman and other masculine titles for yourself"),
}
# Odia is "or" (BCP 47); agents saved before the rename may still say "od".
ALIASES = {"od": "or"}


def _code(value: Any) -> str:
    code = str(value or "").strip().lower().replace("_", "-").split("-")[0]
    return ALIASES.get(code, code)


def with_voice_rule(system_prompt: str, agent: dict[str, Any]) -> str:
    """``system_prompt`` with the woman's-voice rule and the call languages'
    examples at the end, unless it already has the rule."""
    if MARKER in system_prompt:
        return system_prompt
    language = (agent.get("config") or {}).get("language") or {}
    secondary = language.get("secondary") if isinstance(language.get("secondary"), list) else []
    codes: list[str] = []
    for value in [language.get("primary"), *secondary]:
        code = _code(value)
        if code in EXAMPLES and code not in codes:
            codes.append(code)
    lines = ["# Voice", RULE]
    for code in codes:
        name, say, never = EXAMPLES[code]
        lines.append(f"{name}: say \"{say}\"; never \"{never}\".")
    block = "\n".join(lines)
    return f"{system_prompt}\n\n{block}" if system_prompt else block
