"""sanoTTS voice and language roster for the slot.

Derived from the installed ``sanotts`` package registry
(``tables/voices.json``), which matches ampixa/sanoTTS on Hugging Face.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


def _lang_code(bcp47: str) -> str:
    # en_US -> en, pt_BR -> pt
    return (bcp47 or "en").split("_", 1)[0].lower()


@lru_cache(maxsize=1)
def load_registry() -> dict:
    import sanotts

    path = Path(sanotts.__file__).resolve().parent / "tables" / "voices.json"
    return json.loads(path.read_text(encoding="utf-8"))


def iter_voices() -> list[dict]:
    voices = load_registry().get("voices") or {}
    out: list[dict] = []
    for voice_id, meta in voices.items():
        if meta.get("alias_of"):
            continue
        if not isinstance(meta, dict):
            continue
        lang = _lang_code(str(meta.get("language", "en_US")))
        out.append(
            {
                "id": voice_id,
                "language": lang,
                "sample_rate": int(meta.get("sample_rate", 24000)),
                "requires_piper": bool(meta.get("requires_extra") == "piper"),
            }
        )
    out.sort(key=lambda r: (r["language"], r["id"]))
    return out


# Prefer the nano / tiny voice for each language when one exists.
_PREFERRED_SUFFIX = ("-nano", "-26k", "heart-nano", "heart-nano-s")


def default_voice_for_language(lang: str) -> str:
    lang = lang.lower()
    candidates = [v["id"] for v in iter_voices() if v["language"] == lang]
    if not candidates:
        raise KeyError(lang)
    if lang == "en" and "heart-nano" in candidates:
        return "heart-nano"
    for suffix in _PREFERRED_SUFFIX:
        for cid in candidates:
            if cid.endswith(suffix) or cid == "heart-nano":
                return cid
    return candidates[0]


def voices_for_language(lang: str) -> list[str]:
    lang = lang.lower()
    return [v["id"] for v in iter_voices() if v["language"] == lang]


def supported_languages() -> list[str]:
    return sorted({v["language"] for v in iter_voices()})


def voice_roster() -> list[dict]:
    rows = []
    for v in iter_voices():
        rows.append(
            {
                "id": v["id"],
                "language": v["language"],
                "sample_rate": v["sample_rate"],
            }
        )
    return rows