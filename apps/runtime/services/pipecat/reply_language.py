"""Tell the LLM which language to speak and which script to write it in.

The agent's language selection configures STT and TTS. Without this the LLM never
hears about it and is free to write Hindi in English letters ("aap kaise hain"),
which the TTS then reads aloud and call history shows.
"""

from __future__ import annotations

from typing import Any

from apps.providers.languages import label
from apps.runtime.services.language_switch.pool import configured_languages

# The script each language is written in. Same table as the Indic Transcribe STT
# (model-server/stt/indic-transcribe/app.py), so both sides of a transcript match.
SCRIPTS: dict[str, str] = {
    "as": "Bengali-Assamese",
    "bgc": "Devanagari",
    "bhb": "Devanagari",
    "bho": "Devanagari",
    "bn": "Bengali",
    "brx": "Devanagari",
    "doi": "Devanagari",
    "en": "Latin",
    "gu": "Gujarati",
    "hi": "Devanagari",
    "hne": "Devanagari",
    "kn": "Kannada",
    "kok": "Devanagari",
    "ks": "Perso-Arabic",
    "mai": "Devanagari",
    "ml": "Malayalam",
    "mni": "Meetei Mayek",
    "mr": "Devanagari",
    "ne": "Devanagari",
    "or": "Odia",
    "pa": "Gurmukhi",
    "sa": "Devanagari",
    "sat": "Ol Chiki",
    "sd": "Perso-Arabic",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Perso-Arabic",
}
# Ids agents may still carry from before the BCP 47 rename.
_LEGACY = {"od": "or", "bh": "bhb"}

_NO_LATIN = (
    "Write English words and names inside an Indian-language sentence in that "
    "language's script too. Never write an Indian language in English (Latin) "
    "letters, even if these instructions or the caller do. Say each word once: do "
    "not repeat it in brackets or in another script."
)


def _spoken(agent: dict[str, Any]) -> list[str]:
    """Agent languages, primary first; every English variant counts as ``en``."""
    codes: list[str] = []
    for raw in configured_languages(agent):
        code = "en" if raw.split("-")[0] == "en" else _LEGACY.get(raw, raw)
        if code not in codes:
            codes.append(code)
    return codes


def reply_language_rule(agent: dict[str, Any]) -> str:
    """Language and script instructions for ``agent``; empty if it has no language."""
    codes = _spoken(agent)
    if not codes:
        return ""
    if "multi" in codes:
        return (
            "# Language\nReply in the language the caller speaks, written in that "
            f"language's own script. {_NO_LATIN}"
        )

    names = [label(code) for code in codes]
    if len(names) == 1:
        lines = [f"Speak {names[0]} for the whole call."]
    else:
        lines = [
            f"Start the call in {names[0]}. Change to {' or '.join(names[1:])} only "
            "when the caller speaks it or asks for it."
        ]
    if codes != ["en"]:
        scripts = "; ".join(
            f"{label(code)} in {SCRIPTS[code]} script" for code in codes if code in SCRIPTS
        )
        if scripts:
            lines.append(f"Your replies are read aloud by a voice, so write {scripts}.")
        lines.append(_NO_LATIN)
    return "# Language\n" + " ".join(lines)


def with_reply_language(system_prompt: str, agent: dict[str, Any]) -> str:
    """``system_prompt`` followed by the language rule."""
    return "\n\n".join(part for part in (system_prompt, reply_language_rule(agent)) if part)
