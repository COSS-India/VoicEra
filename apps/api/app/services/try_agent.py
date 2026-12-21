"""The no-login demo agent builder (/ and /try): build an agent in three
questions, test-call it in the browser, then sign in to keep it.

The agent itself is assembled by ``app.services.demo`` from the knowledge-base
snapshot (templates, sectors, cards, flows, guardrails). This module is the
public edge around it: the router and opening-line model calls, the hidden
preview workspace, the preview token, the fixed call stack and usage caps.

Everything here runs on platform keys, so it is bounded:

- Prompts are always assembled on the server from ids in the knowledge base;
  the browser can't send its own, so none of this is an open LLM or voice proxy.
- Preview agents expire after ``TRY_AGENT_TTL_MINUTES`` and need the random
  preview token returned when they were made.
- Usage caps per visitor IP per hour and across everyone per day, counted in
  ``TryTurns`` (shared by every API process; entries expire after a day):
  ``turn`` for text work (router, opening line, translation, call summary,
  added documents) and ``call`` for test calls.
- Preview calls store no audio and no transcript file; their state expires
  with the preview agent. A preview PHONE call keeps its (masked) turns on its
  call log, which is removed with the agent, so the builder can show them.
- Signed-out visitors are held to the allowances in ``try_allowance``
  (browser tries, one answered phone call), and their agents are kept as
  drafts to carry into the account they sign up for (``POST /try/claim``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from openai import AsyncOpenAI

from app.config import settings
from app.database import get_database
from app.services import auth_service, org_service, try_stack
from app.services.demo import builder, calls, kb, sources

logger = logging.getLogger(__name__)

COLLECTION = "TryTurns"
PREVIEW_ORG_ID = "voicera-preview"
PREVIEW_ORG_NAME = "Public preview (system)"
PREVIEW_CREATOR = "preview@voicera.internal"
MAX_TEXTS = 12
MAX_CHARS = 600
MAX_TRANSCRIPT_TURNS = 60
MAX_GREETING_CHARS = 400
MAX_REPLY_TOKENS = 600

LANGUAGES = builder.LANGUAGES
_LANGUAGE_NAMES = builder.LANGUAGE_NAMES

_BASE_URLS: dict[str, str | None] = {
    "openai": None,
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    # A team's own server (e.g. Gemma): its address is stored with its key
    # under Integrations, so it is read from there (see _compatible_base_url).
    "openai_compatible": None,
}
COMPATIBLE = "openai_compatible"
_DEFAULT_MODELS = try_stack.PREVIEW_LLM_MODELS

_TRANSLATE_TO_PROMPT = (
    "Translate each numbered line, from the start of a government helpline phone call, into natural "
    "spoken {language} in its own script. Keep names, numbers and scheme names.\n"
    # Every agent's voice is a woman's: the greeting and the short phrases she
    # says herself must use the feminine forms ("kar sakti hoon", not "sakta").
    "The speaker is a woman. Wherever a line has her speak about herself, use the feminine forms of "
    "{language}; if {language} has no gendered forms, translate normally.\n{gender}\n"
    "Reply with only the numbered translations, one per line.\n\n{lines}"
)
_TRANSLATE_FROM_PROMPT = (
    "Translate each numbered line from a phone call into plain English. Keep the "
    "numbers. Reply with only the numbered translations, one per line.\n\n{lines}"
)
_RECORDS_PROMPT = """A member of the public just had a test call with a government voice agent ({template}).
Fill in the call record from the transcript. Fields: {fields}.

Transcript:
{transcript}

Reply with only JSON: one key per field. Use "yes"/"no" for yes/no fields, a short
phrase or a list of short phrases otherwise, and null when the call didn't get to it."""


class TryError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class TryLimited(TryError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=429)


def _now() -> datetime:
    return datetime.now(timezone.utc)


_indexes_ready = False


def _collection():
    global _indexes_ready
    col = get_database()[COLLECTION]
    if not _indexes_ready:
        col.create_index([("key", 1), ("at", -1)], name="key_recent_index")
        col.create_index("at", name="at_ttl", expireAfterSeconds=int(timedelta(days=1).total_seconds()))
        _indexes_ready = True
    return col


# --- catalogue and agent text ----------------------------------------------------------


def snapshot() -> dict[str, Any]:
    return kb.current()


def catalogue() -> dict[str, Any]:
    """Templates, sectors and languages for the landing page and the questions."""
    data = builder.catalogue(snapshot())
    data["max_call_seconds"] = settings.TRY_CALL_MAX_SECONDS
    return data


def language_name(code: str) -> str:
    name = _LANGUAGE_NAMES.get(code)
    if not name:
        raise TryError("Pick one of the offered languages.")
    return name


def _build_error(exc: builder.BuildError) -> TryError:
    return TryError(str(exc), exc.status_code)


def sources_view(template_id: str, sector_id: str, topic: str = "") -> dict[str, Any]:
    """What Q1 and Q2 show for this template and sector."""
    try:
        return builder.sources(snapshot(), template_id, sector_id, topic)
    except builder.BuildError as exc:
        raise _build_error(exc) from exc


def assemble(answers: dict[str, Any], snap: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """(snapshot, agent config) for the visitor's answers, with any added documents."""
    snap = snap or snapshot()
    try:
        session_cards = sources.cards_for(list(answers.get("source_ids") or []))
    except sources.SourceError as exc:
        raise TryError(str(exc), exc.status_code) from exc
    try:
        return snap, builder.assemble(snap, answers, session_cards)
    except builder.BuildError as exc:
        raise _build_error(exc) from exc


def _clean_greeting(greeting: str | None) -> str | None:
    text = re.sub(r"\s+", " ", (greeting or "")).strip()
    if not text:
        return None
    if len(text) > MAX_GREETING_CHARS:
        raise TryError(f"Keep the greeting under {MAX_GREETING_CHARS} characters.")
    return text


# --- usage caps ------------------------------------------------------------------------


_BUCKETS = {
    "turn": ("TRY_TURNS_PER_IP_HOUR", "TRY_TURNS_PER_DAY"),
    "call": ("TRY_CALLS_PER_IP_HOUR", "TRY_CALLS_PER_DAY"),
}


def check_and_count(ip: str | None, bucket: str = "turn") -> None:
    """Refuse when this visitor or everyone together is over the bucket's budget; else count one."""
    per_ip, per_day = (getattr(settings, name) for name in _BUCKETS[bucket])
    if per_ip <= 0 and per_day <= 0:
        return  # 0 = no limit (the default); nothing to count
    col = _collection()
    now = _now()
    if per_day > 0 and col.count_documents({"key": f"all:{bucket}", "at": {"$gte": now - timedelta(days=1)}}) >= per_day:
        raise TryLimited("The free preview is busy today. Sign in to keep building your agent.")
    if ip and per_ip > 0:
        mine = col.count_documents({"key": f"ip:{bucket}:{ip}", "at": {"$gte": now - timedelta(hours=1)}})
        if mine >= per_ip:
            raise TryLimited("That's the end of the free preview for now. Sign in to keep testing your agent.")
        col.insert_one({"key": f"ip:{bucket}:{ip}", "at": now})
    col.insert_one({"key": f"all:{bucket}", "at": now})


# --- text model ------------------------------------------------------------------------


def _auth_key(stored: dict[str, Any] | None) -> str:
    raw = ((stored or {}).get("auth") or {}).get("api_key")
    if isinstance(raw, list):
        raw = raw[0] if raw else ""
    return str(raw or "").strip()


def _compatible_base_url() -> str:
    """Address of the OpenAI-compatible server the preview may use: the
    TRY_KEY_ORG_ID workspace's, else the one the platform lends."""
    stores: list[dict[str, Any] | None] = []
    if settings.TRY_KEY_ORG_ID.strip():
        try:
            stores.append(auth_service.get_provider_auth(settings.TRY_KEY_ORG_ID.strip(), COMPATIBLE, mask_secrets=False))
        except Exception:
            logger.warning("Try-agent couldn't read TRY_KEY_ORG_ID's %s address", COMPATIBLE)
    stores.append(auth_service.default_provider_auth(COMPATIBLE))
    for stored in stores:
        url = str(((stored or {}).get("auth") or {}).get("base_url") or "").strip()
        if url:
            return url
    return ""


def _org_key(org_id: str, provider: str) -> str:
    """The key an organisation connected for ``provider`` under Integrations."""
    try:
        return _auth_key(auth_service.get_provider_auth(org_id, provider, mask_secrets=False))
    except Exception:
        logger.warning("Try-agent couldn't read TRY_KEY_ORG_ID's %s key", provider)
        return ""


def _try_providers() -> list[str]:
    """TRY_LLM_PROVIDER in order of preference (it is a comma-separated list)."""
    return [p.strip().lower() for p in (settings.TRY_LLM_PROVIDER or "openai").split(",") if p.strip()] or ["openai"]


def text_model_candidates() -> list[str]:
    """Providers the preview may use for its own text, in order: TRY_LLM_PROVIDER,
    then any the platform lends (DEFAULT_PROVIDERS), then the Agent Builder's."""
    order = _try_providers()
    order += sorted(auth_service.lent_providers())
    order.append((settings.COPILOT_LLM_PROVIDER or "").strip().lower())
    return [p for p in dict.fromkeys(order) if p in _BASE_URLS]


def resolve_text_model() -> tuple[str, str, str, str] | None:
    """(provider, model, key, where the key came from) for the first candidate
    with a key, or None. Never logs or returns the key outside this module."""
    first = _try_providers()[0]
    for provider in text_model_candidates():
        if provider == COMPATIBLE and not _compatible_base_url():
            continue  # a key without the server's address is no use
        sources: list[tuple[str, str]] = []
        if provider == first:
            sources.append(("TRY_LLM_API_KEY", settings.TRY_LLM_API_KEY.strip()))
            if settings.TRY_KEY_ORG_ID.strip():
                sources.append(("TRY_KEY_ORG_ID workspace", _org_key(settings.TRY_KEY_ORG_ID.strip(), provider)))
        sources.append(("DEFAULT_PROVIDERS_ORG_ID workspace", _auth_key(auth_service.default_provider_auth(provider))))
        if provider == "openai":
            sources.append(("KB_EMBEDDING_API_KEY", settings.KB_EMBEDDING_API_KEY.strip()))
        if provider == (settings.COPILOT_LLM_PROVIDER or "").strip().lower():
            sources.append(("COPILOT_LLM_API_KEY", settings.COPILOT_LLM_API_KEY.strip()))
        for source, key in sources:
            if key:
                custom = (settings.TRY_LLM_MODEL or "").strip() if provider == first else ""
                return provider, custom or _DEFAULT_MODELS[provider], key, source
    return None


def _client() -> tuple[AsyncOpenAI, str, str]:
    found = resolve_text_model()
    if not found:
        logger.warning(
            "Try-agent has no AI model key: set DEFAULT_PROVIDERS_ORG_ID and DEFAULT_PROVIDERS, "
            "or TRY_LLM_API_KEY (run `python -m app.services.try_check` on the API server)"
        )
        raise TryError("The preview's AI model isn't set up on this server yet.", status_code=503)
    provider, model, key, _source = found
    kwargs: dict[str, Any] = {"api_key": key, "max_retries": 1, "timeout": 30}
    base_url = _compatible_base_url() if provider == COMPATIBLE else _BASE_URLS[provider]
    if base_url:
        kwargs["base_url"] = base_url
    return AsyncOpenAI(**kwargs), provider, model


async def _complete(prompt: str) -> str:
    client, provider, model = _client()
    extra: dict[str, Any] = {}
    if "gpt-oss" in model:
        extra = {"extra_body": {"reasoning": {"effort": "low"}}} if provider == "openrouter" else {"reasoning_effort": "low"}
    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=MAX_REPLY_TOKENS,
            temperature=0.2,
            **extra,
        )
    except Exception as exc:
        logger.warning("Try-agent text call failed provider=%s model=%s: %s", provider, model, type(exc).__name__)
        raise TryError("That didn't work just now. Try again in a moment.", status_code=502) from exc
    text = (response.choices[0].message.content or "").strip()
    if not text:
        raise TryError("That didn't work just now. Try again in a moment.", status_code=502)
    return text


async def _translate_lines(language: str, lines: list[str]) -> list[str]:
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(lines))
    name = language_name(language)
    text = await _complete(
        _TRANSLATE_TO_PROMPT.format(language=name, gender=builder.gender_examples(name), lines=numbered)
    )
    found: dict[int, str] = {}
    for row in text.splitlines():
        m = re.match(r"\s*(\d+)[.)]\s*(.+)", row)
        if m:
            found[int(m.group(1))] = m.group(2).strip().strip('"“”')
    if any(i + 1 not in found for i in range(len(lines))):
        raise TryError("That didn't work just now. Try again in a moment.", status_code=502)
    return [found[i + 1] for i in range(len(lines))]


# The AI and demo notice (G-01, G-02) in each language, translated once per
# process. It is always added on the server, so a visitor can edit the
# greeting but can't drop the notice.
_NOTICES: dict[str, str] = {"en": builder.NOTICE}


# Short lines the agent says itself (not the model): a filler while it looks
# something up, a "still there?" check and a goodbye. Translated once per
# language; if that fails the agent simply goes without them.
CALL_PHRASES_EN = [
    "One moment, let me check.",
    "Are you still there?",
    "I'll end the call now. Thank you for calling.",
]
_CALL_PHRASES: dict[str, list[str]] = {"en": CALL_PHRASES_EN}


async def call_phrases(language: str) -> list[str]:
    """[filler, still-there, goodbye] in ``language``, or [] if unavailable."""
    if language not in _CALL_PHRASES:
        try:
            _CALL_PHRASES[language] = await _translate_lines(language, CALL_PHRASES_EN)
        except Exception:
            logger.warning("Couldn't translate the call phrases into %s; the agent goes without them", language)
            return []
    return _CALL_PHRASES[language]


async def phrases_by_language(config: dict[str, Any]) -> dict[str, list[str]]:
    """The call phrases in each of the agent's languages (translated at once, then cached)."""
    codes = builder.languages(config)
    return dict(zip(codes, await asyncio.gather(*(call_phrases(code) for code in codes))))


async def notice_in(language: str) -> str:
    if language not in _NOTICES:
        _NOTICES[language] = (await _translate_lines(language, [builder.NOTICE]))[0]
    return _NOTICES[language]


async def build(answers: dict[str, Any], ip: str | None) -> dict[str, Any]:
    """What the "Creating your agent" and "Agent ready" screens show: the
    greeting (in the call language, with the English), the notice it always
    carries, what the agent loaded, who the tester plays and the call stack."""
    snap, config = assemble(answers)
    t = builder.template(snap, config["template_id"])
    s = builder.sector(snap, config["sector_id"])
    english = builder.opening_line(snap, config)
    language = config["language"]
    greeting, notice = english["greeting"], builder.NOTICE
    if language != "en":
        check_and_count(ip, "turn")
        if language in _NOTICES:
            greeting = (await _translate_lines(language, [english["greeting"]]))[0]
        else:
            greeting, notice = await _translate_lines(language, [english["greeting"], builder.NOTICE])
            _NOTICES[language] = notice
    result: dict[str, Any] = {
        "name": f"{t['name']} · {s['name']}",
        "template": {"template_id": t["template_id"], "name": t["name"], "job": t["job"]},
        "sector": {"sector_id": s["sector_id"], "name": s["name"]},
        "language": language,
        "greeting": greeting,
        "greeting_english": english["greeting"] if language != "en" else None,
        "notice": notice,
        "opening": builder.compose_opening(greeting, notice),
        "opening_english": english["opening"] if language != "en" else None,
        # What the visitor kept, plus their own; cards the flows need ride along uncounted.
        "cards": config.get("chosen_cards", len(config["card_ids"])) + len(config["session_cards"]),
        "session_cards": len(config["session_cards"]),
        "flows": len(config["flows"]),
        "role": config["role"],
        "kb_version": config["kb_version"],
    }
    try:
        result["stack"] = try_stack.describe(stack_for(language))
    except TryError as exc:
        result["stack"] = None
        result["stack_error"] = str(exc)
    return result


async def to_english(language: str, texts: list[str], ip: str | None) -> list[str | None]:
    """English lines for transcript lines spoken in ``language`` (None where empty)."""
    language_name(language)
    if not texts:
        return []
    if len(texts) > MAX_TEXTS:
        raise TryError(f"Send at most {MAX_TEXTS} lines at a time.")
    lines = [re.sub(r"\s+", " ", t or "").strip()[:MAX_CHARS] for t in texts]
    if language == "en":
        return [None for _ in lines]
    check_and_count(ip, "turn")
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(lines))
    text = await _complete(_TRANSLATE_FROM_PROMPT.format(lines=numbered))
    found: dict[int, str] = {}
    for row in text.splitlines():
        m = re.match(r"\s*(\d+)[.)]\s*(.+)", row)
        if m:
            found[int(m.group(1))] = m.group(2).strip()
    return [found.get(i + 1) if lines[i] else None for i in range(len(lines))]


async def route(text: str, ip: str | None) -> dict[str, Any]:
    """The router prompt: template, sector, topic and language for a typed description."""
    check_and_count(ip, "turn")
    try:
        return await builder.route(snapshot(), text, _complete)
    except builder.BuildError as exc:
        raise _build_error(exc) from exc


async def add_link(url: str, ip: str | None) -> dict[str, Any]:
    check_and_count(ip, "turn")
    try:
        return await sources.from_link(url)
    except sources.SourceError as exc:
        raise TryError(str(exc), exc.status_code) from exc


def add_upload(filename: str, data: bytes, ip: str | None) -> dict[str, Any]:
    check_and_count(ip, "turn")
    try:
        return sources.from_upload(filename, data)
    except sources.SourceError as exc:
        raise TryError(str(exc), exc.status_code) from exc


# --- test call -------------------------------------------------------------------------


def _ensure_preview_org() -> None:
    if not org_service.get_organisation(PREVIEW_ORG_ID):
        org_service.create_organisation(name=PREVIEW_ORG_NAME, created_by_email=PREVIEW_CREATOR, org_id=PREVIEW_ORG_ID)
        get_database()["Organizations"].update_one(
            {"org_id": PREVIEW_ORG_ID}, {"$set": {"status": "active", "system": "try_preview"}}
        )


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _sweep_expired() -> None:
    """Remove preview agents past their expiry with their call logs and call
    state (they're never shown to anyone, and the demo keeps nothing)."""
    db = get_database()
    expired = [
        d["agent_id"]
        for d in db["Agents"].find(
            {"org_id": PREVIEW_ORG_ID, "try_preview.expires_at": {"$lt": _now().isoformat()}}, {"agent_id": 1, "_id": 0}
        )
    ]
    if not expired:
        return
    # Phone test calls billed to a signed-in workspace keep their (masked) log:
    # it's what that workspace's test minutes are counted from.
    db["CallLogs"].delete_many(
        {"org_id": PREVIEW_ORG_ID, "agent_id": {"$in": expired}, "billed_org_id": {"$exists": False}}
    )
    calls.delete_for_agents(PREVIEW_ORG_ID, expired)
    db["Agents"].delete_many({"org_id": PREVIEW_ORG_ID, "agent_id": {"$in": expired}})


def stack_for(language: str, org_id: str = PREVIEW_ORG_ID) -> dict[str, dict[str, Any]]:
    try:
        return try_stack.build_models(language, set(auth_service.available_providers(org_id)))
    except try_stack.StackError as exc:
        # The fix is the operator's (see `python -m app.services.try_check`), not the visitor's.
        logger.warning("Try-agent has no call stack for %s: %s", language, exc)
        raise TryError(
            f"Test calls in {language_name(language)} aren't available yet. Pick another language.", status_code=503
        ) from exc


def call_languages() -> list[str]:
    """Languages a preview test call works in right now."""
    _ensure_preview_org()
    usable = set(auth_service.available_providers(PREVIEW_ORG_ID))
    ready = []
    for code, _name, _native in LANGUAGES:
        try:
            try_stack.build_models(code, usable)
        except try_stack.StackError:
            continue
        ready.append(code)
    return ready


def call_behaviour(phrases: list[str], *, preview: bool) -> dict[str, Any]:
    """How every builder agent handles the call itself (Package Builder and the
    public builder alike):

    - the greeting, which carries the AI notice, plays in full: a "hello?" as
      the caller picks up doesn't cut it off;
    - the caller interrupts with a word, not a noise (one transcribed word);
    - VAD thresholds are left to the runtime's phone-line defaults, and it ends
      the caller's turn by language (see the runtime's turn_taking.py);
    - a short filler if an answer takes over 1.8 s (a knowledge look-up);
    - "Are you still there?" after a silence, then a goodbye.
    """
    filler, still_there, goodbye = phrases if len(phrases) == 3 else ("", "", "")
    return {
        "interruption_min_words": 1,
        "user_silence_hangup_seconds": 20 if preview else 30,
        "call_timeout_seconds": settings.TRY_CALL_MAX_SECONDS if preview else None,
        "ignore_user_speech_before_greeting": True,
        "hold_messages": [filler] if filler else [],
        "hold_message_timeout_seconds": 1.8 if filler else None,
        "user_online_detection_enabled": bool(still_there),
        "user_online_detection_message": still_there,
        "user_online_detection_seconds": (10 if preview else 12) if still_there else None,
        "user_online_detection_repeats": 1 if still_there else None,
        "user_online_detection_closing_message": goodbye,
        # The demo's own end_call tool ends the call (and saves the call record).
        "automatic_call_ending": {"enabled": False, "graceful_llm_call_ending": False},
    }


def _language_models(
    config: dict[str, Any], build: Callable[[str], dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the opening language's stack, the agent's models). An agent that speaks
    several languages gets a stack per language, which the runtime switches
    between when the caller changes language."""
    primary = build(config["language"])
    extra = config.get("extra_languages") or []
    return primary, ({config["language"]: primary, **{code: build(code) for code in extra}} if extra else primary)


def _agent_config(
    snap: dict[str, Any],
    config: dict[str, Any],
    opening: str,
    models: dict[str, Any],
    *,
    preview: bool,
    phrases: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    _, state_text = builder.initial_state_text(snap, config, opening)
    demo = {k: v for k, v in config.items() if k != "values"} | {"preview": preview, "values": config["values"]}
    # Filler, still-there and goodbye are fixed text: the agent gets them in every
    # one of its languages (the runtime picks the caller's), or goes without.
    by_language = phrases or {}
    complete = bool(by_language) and all(len(p) == 3 for p in by_language.values())
    behaviour = call_behaviour(by_language[config["language"]] if complete else [], preview=preview)
    if complete and len(by_language) > 1:
        from app.models.schemas import LanguageMessages

        behaviour["messages_by_language"] = {
            code: {key: call_behaviour(p, preview=preview)[key] for key in LanguageMessages.model_fields}
            for code, p in by_language.items()
        }
    return {
        "schema_version": 1,
        "prompts": {"system_prompt": builder.system_prompt(snap, config, opening, state_text), "greeting_message": opening},
        "behaviour": behaviour,
        "language": {"primary": config["language"], "secondary": config.get("extra_languages") or []},
        "models": models,
        "knowledge_base": {"enabled": False, "mode": "context", "document_ids": [], "top_k": 5},
        "custom_variables": {},
        "use_case": None,
        "demo": demo,
    }


async def _create(org_id: str, email: str, name: str, config: dict[str, Any]) -> dict[str, Any]:
    from app.models.schemas import AgentCreateRequest
    from app.services import agent_service

    payload = AgentCreateRequest(name=name, agent_category="websocket", config=config)
    try:
        return await agent_service.create_agent(org_id, email, payload)
    except agent_service.AgentConfigValidationError as exc:
        logger.warning("Try-agent config rejected: %s", exc)
        raise TryError("Couldn't set up the agent's voice. Try another language.", status_code=503) from exc


async def _opening(config: dict[str, Any], greeting: str | None, snap: dict[str, Any]) -> str:
    """The spoken opening: the visitor's greeting (or the template's), always with the notice."""
    language = config["language"]
    text = _clean_greeting(greeting)
    if not text:
        english = builder.opening_line(snap, config)
        if language == "en":
            return english["opening"]
        text = (await _translate_lines(language, [english["greeting"]]))[0]
    return builder.compose_opening(text, await notice_in(language))


def _replaced_draft(replaces: dict[str, Any] | None, visitor: Any, delivery: str) -> str | None:
    """The draft of the preview agent this prepare replaces (the visitor edited
    its greeting), when that agent is still valid and was made for the same
    visitor and delivery; else None."""
    if not replaces or visitor is None:
        return None
    try:
        doc = _preview_agent(str(replaces.get("agent_id") or ""), str(replaces.get("preview_token") or ""))
    except TryError:
        return None
    meta = doc.get("try_preview") or {}
    if meta.get("visitor_key") != visitor.key or meta.get("delivery", "browser") != delivery:
        return None
    return str(meta.get("draft_id") or "") or None


async def prepare_call(
    answers: dict[str, Any],
    greeting: str | None,
    ip: str | None,
    *,
    delivery: str = "browser",
    visitor: Any = None,
    replaces: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A short-lived agent the browser can call, on the fixed preview stack.

    ``visitor`` (a signed-out visitor, see ``try_allowance``) is held to the
    visitor allowances: a browser agent uses one browser try; a phone agent
    uses nothing but needs the free phone call to be unused. Each visitor's
    agent is kept as a draft for ``POST /try/claim``. ``replaces`` is the
    visitor's previous agent for the same draft (an edited greeting): no new
    try, and its draft is updated instead. Signed-in callers pass no visitor."""
    from app.services import try_allowance

    snap, config = assemble(answers)
    _ensure_preview_org()
    stack, models = _language_models(config, stack_for)
    draft_id = _replaced_draft(replaces, visitor, delivery)
    taken: list[str] = []
    if visitor is not None:
        if delivery == "phone":
            try_allowance.check_phone_left(visitor)
        elif not draft_id:
            taken = try_allowance.take_browser_try(visitor)
    try:
        check_and_count(ip, "call")
        _sweep_expired()
        opening = await _opening(config, greeting, snap)
        t = builder.template(snap, config["template_id"])
        s = builder.sector(snap, config["sector_id"])
        created = await _create(
            # Every visitor's agent lives in the one preview workspace, where names
            # must be unique, so each gets a short random suffix.
            PREVIEW_ORG_ID,
            PREVIEW_CREATOR,
            f"{t['name']} · {s['name']} · {secrets.token_hex(3)}",
            _agent_config(snap, config, opening, models, preview=True, phrases=await phrases_by_language(config)),
        )
    except Exception:
        try_allowance.refund_browser_try(taken)
        raise
    name = f"{t['name']} · {s['name']}"
    meta: dict[str, Any] = {}
    if visitor is not None:
        clean = _clean_greeting(greeting)
        if not (draft_id and try_allowance.update_draft(draft_id, visitor, answers, clean, name)):
            draft_id = try_allowance.save_draft(visitor, delivery, answers, clean, name)
        meta = {"visitor_key": visitor.key, "delivery": delivery, "draft_id": draft_id}
    token = secrets.token_urlsafe(24)
    expires = _now() + timedelta(minutes=settings.TRY_AGENT_TTL_MINUTES)
    get_database()["Agents"].update_one(
        {"org_id": PREVIEW_ORG_ID, "agent_id": created["agent_id"]},
        {"$set": {"try_preview": {"token_hash": _token_hash(token), "expires_at": expires.isoformat(), **meta}}},
    )
    return {
        "org_id": PREVIEW_ORG_ID,
        "agent_id": created["agent_id"],
        "name": name,
        "preview_token": token,
        "expires_at": expires.isoformat(),
        "max_call_seconds": settings.TRY_CALL_MAX_SECONDS,
        "stack": try_stack.describe(stack),
        "opening": opening,
        "allowance": try_allowance.allowance(visitor) if visitor is not None else None,
    }


def stack_names(language: str) -> dict[str, str]:
    """What the preview call runs on for ``language`` (shown while it's being set up)."""
    language_name(language)
    _ensure_preview_org()
    return try_stack.describe(stack_for(language))


def _preview_agent(agent_id: str, preview_token: str) -> dict[str, Any]:
    doc = get_database()["Agents"].find_one(
        {"org_id": PREVIEW_ORG_ID, "agent_id": agent_id}, {"try_preview": 1, "config.demo": 1, "agent_category": 1, "_id": 0}
    )
    meta = (doc or {}).get("try_preview") or {}
    if not doc or not preview_token or not secrets.compare_digest(meta.get("token_hash", ""), _token_hash(preview_token)):
        raise TryError("This test agent has expired. Create it again.", status_code=404)
    if str(meta.get("expires_at") or "") < _now().isoformat():
        raise TryError("This test agent has expired. Create it again.", status_code=404)
    return doc


def register_call(agent_id: str, preview_token: str, billed_org_id: str | None = None) -> dict[str, Any]:
    """A call id for a preview agent this visitor made (checked by its token).
    ``billed_org_id`` is a signed-in builder's organisation: the call is held to
    its browser minutes and counted for it, like a workspace phone test."""
    from app.services import sandbox_limits, web_call_service

    doc = _preview_agent(agent_id, preview_token)
    if doc.get("agent_category") == "telephony":
        _set_category(agent_id, "websocket")  # back from a phone test call
    if billed_org_id:
        try:
            sandbox_limits.check_call_start(str(billed_org_id))
        except sandbox_limits.SandboxLimitError as exc:
            raise TryError(str(exc), status_code=exc.status_code) from exc
    try:
        call = web_call_service.register_web_call(PREVIEW_ORG_ID, agent_id)
    except web_call_service.WebCallError as exc:
        raise TryError(exc.message, exc.status_code) from exc
    if billed_org_id:
        get_database()["CallLogs"].update_one({"call_id": call["call_id"]}, {"$set": {"billed_org_id": billed_org_id}})
    calls.open_call(PREVIEW_ORG_ID, agent_id, call["call_id"])
    return {"org_id": PREVIEW_ORG_ID, "agent_id": agent_id, "call_id": call["call_id"]}


def _owned_call(agent_id: str, preview_token: str, call_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    doc = _preview_agent(agent_id, preview_token)
    call = calls.call_state(call_id)
    if call and call.get("agent_id") != agent_id:
        raise TryError("That call isn't this agent's.", status_code=404)
    return doc["config"]["demo"], call


def call_progress(agent_id: str, preview_token: str, call_id: str) -> dict[str, Any]:
    """Flow and step per tool call (the team's review build shows them as tags)."""
    _demo, call = _owned_call(agent_id, preview_token, call_id)
    state = (call or {}).get("state") or {}
    return {
        "active_flow": state.get("active_flow"),
        "step": state.get("step"),
        "turns": [{"at": t["at"], "tool": t["tool"], "flow_id": t.get("flow_id"), "step": t.get("step")} for t in (call or {}).get("turns", [])],
    }


async def summarise(
    agent_id: str, preview_token: str, call_id: str, transcript: list[dict[str, Any]], ip: str | None
) -> dict[str, Any]:
    """Screen 8: the template's call record. The agent fills it with end_call;
    if the visitor hung up first, it is read from the transcript instead."""
    demo, call = _owned_call(agent_id, preview_token, call_id)
    snap = kb.get(demo.get("kb_version"))
    out = calls.summary(snap, demo, call)
    if out["recorded_by_agent"]:
        return out
    turns = [
        (str(t.get("role")), re.sub(r"\s+", " ", str(t.get("text") or "")).strip()[:MAX_CHARS])
        for t in transcript[:MAX_TRANSCRIPT_TURNS]
        if t.get("role") in ("agent", "user")
    ]
    turns = [(r, t) for r, t in turns if t]
    if not any(r == "user" for r, _ in turns):
        return out
    check_and_count(ip, "turn")
    t = builder.template(snap, demo["template_id"])
    fields = [f"{f['key']} ({f['kind']})" for f in t["records_fields"]]
    try:
        text = await _complete(
            _RECORDS_PROMPT.format(
                template=t["name"],
                fields=", ".join(fields),
                transcript="\n".join(
                    f"Agent: {x}" if r == "agent" else f"Caller: {calls.mask_personal(x, calls.published(snap))}" for r, x in turns
                ),
            )
        )
        match = re.search(r"\{.*\}", text, re.S)
        data = json.loads(match.group(0)) if match else {}
    except (TryError, json.JSONDecodeError):
        return out
    for f in out["fields"]:
        value = data.get(f["key"]) if isinstance(data, dict) else None
        f["value"] = calls.clean_record_value(snap, value)
    return out


# --- after sign-in ---------------------------------------------------------------------


async def save_to_workspace(org_id: str, email: str, answers: dict[str, Any], greeting: str | None) -> dict[str, Any]:
    """Create the tried agent in the signed-in user's workspace, on the providers
    it can use there. It keeps its knowledge-base version, flows and tools."""
    snap, config = assemble(answers)
    usable = set(auth_service.available_providers(org_id))
    try:
        _, models = _language_models(config, lambda code: try_stack.build_models(code, usable))
    except try_stack.StackError as exc:
        raise TryError(str(exc), status_code=409) from exc
    opening = await _opening(config, greeting, snap)
    t = builder.template(snap, config["template_id"])
    s = builder.sector(snap, config["sector_id"])
    name = f"{t['name']} · {s['name']} · {', '.join(language_name(code) for code in builder.languages(config))}"
    phrases = await phrases_by_language(config)
    try:
        return await _create(org_id, email, name[:80], _agent_config(snap, config, opening, models, preview=False, phrases=phrases))
    except Exception as exc:
        from app.services import agent_service

        if isinstance(exc, agent_service.AgentConflictError):
            return await _create(
                org_id, email, f"{name[:70]} · {secrets.token_hex(2)}", _agent_config(snap, config, opening, models, preview=False, phrases=phrases)
            )
        raise


async def claim_drafts(org_id: str, email: str, visitor: Any) -> dict[str, Any]:
    """After sign-in: every agent this visitor made while signed out, created
    in the caller's workspace (see ``try_allowance.claim_drafts``)."""
    from app.services import try_allowance

    async def create(draft: dict[str, Any]) -> dict[str, Any]:
        return await save_to_workspace(org_id, email, dict(draft.get("answers") or {}), draft.get("greeting"))

    return await try_allowance.claim_drafts(visitor, org_id, create)


# --- phone test calls ------------------------------------------------------------------
#
# The visitor can take the test call on their own phone instead of in the
# browser: VoicEra's own telephony account (TRY_PHONE_*) calls them from a
# number kept for the public builder (TRY_PHONE_NUMBER). A signed-out visitor
# is held to the phone allowances in ``try_allowance`` (one answered call per
# visitor and per number, for life; a few per network; a daily cap on dials
# that don't connect); after that it's sign up. Signed-in workspaces call from
# SANDBOX_PHONE_NUMBER instead, with no free-call cap, billed to their test and
# phone minutes (billed_org_id on the call log).
#
# The visitor's number is used for the dial only: the call log keeps it
# masked, the dial record keeps a keyed hash, and nothing logs it.


def _keyed(kind: str, value: str) -> str:
    key = (settings.SECRET_KEY or "voicera-try").encode()
    return hashlib.sha256(key + f"|{kind}|{value}".encode()).hexdigest()


def _phone_provider() -> str:
    return (settings.TRY_PHONE_PROVIDER or "").strip().lower()


def phone_ready(signed_in: bool = False) -> bool:
    """Whether this server can place phone test calls (before or after sign-in)."""
    from app.services import agent_telephony_service

    provider = _phone_provider()
    number = settings.SANDBOX_PHONE_NUMBER if signed_in else settings.TRY_PHONE_NUMBER
    if not provider or not number.strip() or not (settings.VOICE_SERVER_BASE_URL or "").strip():
        return False
    if provider not in agent_telephony_service.supported_providers():
        return False
    return provider == "mock" or bool(settings.TRY_PHONE_AUTH_ID.strip() and settings.TRY_PHONE_AUTH_TOKEN.strip())


def phone_info() -> dict[str, Any]:
    """What the builder shows about phone test calls. Caller IDs are VoicEra's
    own numbers, shown masked all the same."""
    from apps.pii import mask_phone

    return {
        "available": phone_ready(False),
        "workspace_available": phone_ready(True),
        "caller_id": mask_phone(settings.TRY_PHONE_NUMBER) if phone_ready(False) else None,
        "workspace_caller_id": mask_phone(settings.SANDBOX_PHONE_NUMBER) if phone_ready(True) else None,
        "free_calls": max(0, settings.TRY_FREE_PHONE_CALLS),
    }


def _ensure_phone_auth(provider: str) -> None:
    """The preview workspace calls on VoicEra's telephony account (from settings)."""
    auth = {"auth_id": settings.TRY_PHONE_AUTH_ID.strip(), "auth_token": settings.TRY_PHONE_AUTH_TOKEN.strip()}
    if provider == "mock":
        auth = {"auth_id": auth["auth_id"] or "mock-account", "auth_token": auth["auth_token"] or "mock-token"}
    current = auth_service.get_provider_auth(PREVIEW_ORG_ID, provider, mask_secrets=False) or {}
    stored = current.get("auth") or {}
    if stored.get("auth_id") != auth["auth_id"] or stored.get("auth_token") != auth["auth_token"]:
        auth_service.upsert_provider_auth(PREVIEW_ORG_ID, provider, auth)


def _set_category(agent_id: str, category: str, provider: str | None = None) -> None:
    """Preview agents switch between a browser call and a phone call; the
    voice runtime answers a phone call only for a telephony agent."""
    patch: dict[str, Any] = {"agent_category": category, "telephony": {"provider": provider} if provider else None}
    get_database()["Agents"].update_one({"org_id": PREVIEW_ORG_ID, "agent_id": agent_id}, {"$set": patch})


async def phone_call(
    agent_id: str,
    preview_token: str,
    phone: str,
    ip: str | None,
    billed_org_id: str | None = None,
    visitor: Any = None,
) -> dict[str, Any]:
    """Call the visitor's phone with their preview agent. ``billed_org_id`` is
    the signed-in caller's organisation (no free-call cap; its minutes count);
    otherwise ``visitor`` is held to the phone allowances."""
    from apps.pii import mask_phone
    from app.services import outbound_call_service, sandbox_limits, try_allowance

    signed_in = bool(billed_org_id)
    if not signed_in and visitor is None:
        visitor = try_allowance.visitor_for(None, ip)
    _preview_agent(agent_id, preview_token)
    if not phone_ready(signed_in):
        raise TryError("Phone test calls aren't set up on this server yet. Test it in the browser.", status_code=503)
    try:
        number = outbound_call_service._normalize_destination(phone, field="phone number")
    except outbound_call_service.OutboundCallError as exc:
        raise TryError("Enter your mobile number with the country code, like +91 98765 43210.") from exc
    number_key = _keyed("phone", number)
    dial_id: str | None = None
    if signed_in:
        try:
            sandbox_limits.check_call_start(str(billed_org_id), phone=True)
        except sandbox_limits.SandboxLimitError as exc:
            raise TryError(str(exc), status_code=exc.status_code) from exc
    else:
        dial_id = try_allowance.begin_dial(visitor, number_key, agent_id)

    provider = _phone_provider()
    _ensure_preview_org()
    _ensure_phone_auth(provider)
    _set_category(agent_id, "telephony", provider)
    caller_id = settings.SANDBOX_PHONE_NUMBER if signed_in else settings.TRY_PHONE_NUMBER
    try:
        result = await outbound_call_service.initiate_outbound_call(
            PREVIEW_ORG_ID, agent_id, number, from_number=caller_id.strip()
        )
    except outbound_call_service.OutboundCallError as exc:
        logger.warning("Phone test call failed agent=%s status=%s", agent_id, exc.status_code)
        if dial_id:
            try_allowance.dial_failed(dial_id)  # refused by the provider: a failed dial, nothing used
        raise TryError("Couldn't place the call just now. Try again, or test it in the browser.", status_code=502) from exc
    call_id = str(result.get("call_id") or "")
    if signed_in and call_id:
        get_database()["CallLogs"].update_one({"call_id": call_id}, {"$set": {"billed_org_id": billed_org_id}})
    if dial_id:
        if call_id:
            try_allowance.dial_placed(dial_id, call_id)
        else:
            # No call log to follow (a provider that logs at stream start): count
            # the dial as answered rather than let it be redialled for free.
            try_allowance.dial_used(dial_id)
    return {
        "call_id": call_id,
        "status": result.get("status") or "ringing",
        "to": mask_phone(number),
        "caller_id": mask_phone(caller_id),
        "max_call_seconds": settings.TRY_CALL_MAX_SECONDS,
    }


_PHONE_DONE = ("completed", "failed", "busy", "no-answer", "no_answer", "canceled", "cancelled", "ended")


def _phone_transcript(doc: dict[str, Any]) -> list[dict[str, str]]:
    """The call's turns as ``[{role, text}]`` (kept on the call log, see :func:`runtime_event`)."""
    turns = []
    for turn in doc.get("transcript_inline") or []:
        if not isinstance(turn, dict):
            continue
        role = "agent" if str(turn.get("role") or "").lower() in ("agent", "assistant", "bot") else "user"
        text = str(turn.get("text") or "").strip()
        if text:
            turns.append({"role": role, "text": text})
    return turns


def phone_status(agent_id: str, preview_token: str, call_id: str, visitor: Any = None) -> dict[str, Any]:
    """Where the phone test call is: ringing, on the call, or over. Settles the
    visitor's dial (answered: the free call is used; ended unanswered: a failed
    dial), and once the call is over carries its transcript."""
    from app.services import try_allowance

    _preview_agent(agent_id, preview_token)
    doc = get_database()["CallLogs"].find_one(
        {"org_id": PREVIEW_ORG_ID, "agent_id": agent_id, "call_id": call_id},
        {
            "status": 1, "call_response": 1, "duration": 1, "end_time_utc": 1, "try_answered_at": 1,
            "telephony_provider": 1, "transcript_inline": 1, "_id": 0,
        },
    )
    if not doc:
        raise TryError("That call isn't this agent's.", status_code=404)
    status = str(doc.get("status") or "initiated").lower()
    response = str(doc.get("call_response") or "").lower()
    ended = bool(doc.get("end_time_utc")) or status in _PHONE_DONE
    duration = doc.get("duration")
    dial = try_allowance.settle_call(call_id)
    answered = (
        response == "answered"
        or bool(doc.get("try_answered_at"))
        or (isinstance(duration, (int, float)) and duration > 0 and status == "completed" and response not in try_allowance._UNANSWERED)
    )
    return {
        "status": status,
        # How it ended (busy, no_answer, failed...), so the screen can say why it wasn't answered.
        "response": response or None,
        "answered": answered,
        "ended": ended,
        "seconds": int(duration) if isinstance(duration, (int, float)) else None,
        "counted": bool(dial and dial.get("state") == "used"),
        "allowance": try_allowance.allowance(visitor) if visitor is not None else None,
        "transcript": _phone_transcript(doc) if ended else [],
    }


# --- what the voice runtime reports about preview phone calls ----------------------------
#
# Preview calls keep no audio and no transcript file. A preview PHONE call keeps
# its turns on its call log (``transcript_inline``, masked), so the builder can
# show what was said; the log is removed with the preview agent by
# ``_sweep_expired`` (a workspace's billed log stays, with its masked turns).

RUNTIME_EVENTS = ("call_answered", "transcript")
_MAX_PHONE_TURNS = MAX_TRANSCRIPT_TURNS * 2


def runtime_event(org_id: str, agent_id: str, call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """``call_answered`` (the call's pipeline started: the phone was picked up)
    and ``transcript`` (one turn) for a preview agent's phone call."""
    if org_id != PREVIEW_ORG_ID:
        return {"error": "Only preview calls report here."}
    col = get_database()["CallLogs"]
    query = {"org_id": PREVIEW_ORG_ID, "agent_id": agent_id, "call_id": call_id}
    log = col.find_one(query, {"transcript_inline": 1, "_id": 0})
    if log is None:
        return {"error": "Unknown call."}
    if name == "call_answered":
        col.update_one({**query, "try_answered_at": None}, {"$set": {"try_answered_at": _now().isoformat()}})
        return {"ok": True}
    role = "agent" if str(args.get("role") or "").lower() in ("agent", "assistant", "bot") else "user"
    text = re.sub(r"\s+", " ", str(args.get("text") or "")).strip()[: MAX_CHARS * 2]
    if not text:
        return {"ok": True}
    if len(log.get("transcript_inline") or []) >= _MAX_PHONE_TURNS:
        return {"ok": True}
    from apps.pii import redact_text

    agent = get_database()["Agents"].find_one({"org_id": PREVIEW_ORG_ID, "agent_id": agent_id}, {"config.demo": 1, "_id": 0})
    demo = ((agent or {}).get("config") or {}).get("demo") or {}
    try:
        keep = calls.published(kb.get(demo.get("kb_version")))
    except Exception:  # noqa: BLE001 - mask everything when the snapshot can't be read
        keep = frozenset()
    text = redact_text(calls.mask_personal(text, keep))
    col.update_one(
        query,
        {"$push": {"transcript_inline": {"role": role, "text": text}}, "$set": {"transcript_source": "preview_phone"}},
    )
    return {"ok": True}
