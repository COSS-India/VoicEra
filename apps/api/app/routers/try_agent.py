"""Public demo builder: build a voice agent in three questions and test-call it
without signing up (the landing page and /try). See app/services/try_agent.py
and app/services/demo/."""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.auth import get_current_user, verify_api_key, verify_token
from app.config import settings
from app.services import try_agent, try_allowance
from app.services.demo import calls, sources

router = APIRouter(prefix="/try", tags=["try"])


class Answers(BaseModel):
    """The visitor's answers to the builder's questions (ids from the catalogue)."""

    template_id: str = Field(min_length=1, max_length=40)
    sector_id: str = Field(min_length=1, max_length=40)
    language: str = Field(min_length=1, max_length=8)
    # Languages it also follows the caller into, after the one it opens in.
    extra_languages: list[str] = Field(default_factory=list, max_length=2)
    topic: Optional[str] = Field(default=None, max_length=400)
    sample_knowledge: bool = True
    excluded_cards: list[str] = Field(default_factory=list, max_length=200)
    source_ids: list[str] = Field(default_factory=list, max_length=3)
    announcement: Optional[str] = Field(default=None, max_length=1400)
    audience: Optional[str] = Field(default=None, max_length=400)
    reminder: Optional[str] = Field(default=None, max_length=600)
    if_cant_make_it: Optional[Literal["reschedule", "helpline"]] = None
    survey_questions: Optional[list[str]] = Field(default=None, max_length=8)
    complaint_flows: Optional[list[str]] = Field(default=None, max_length=16)
    service_card_id: Optional[str] = Field(default=None, max_length=40)
    service_card_ids: Optional[list[str]] = Field(default=None, max_length=120)

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class AgentRequest(BaseModel):
    answers: Answers


class PrepareRequest(AgentRequest):
    greeting: Optional[str] = Field(default=None, max_length=try_agent.MAX_GREETING_CHARS * 2)


class Replaces(BaseModel):
    agent_id: str = Field(min_length=1, max_length=64)
    preview_token: str = Field(min_length=1, max_length=128)


class PrepareCallRequest(PrepareRequest):
    delivery: Literal["browser", "phone"] = "browser"
    # The visitor's previous agent for the same draft (they edited its greeting).
    replaces: Optional[Replaces] = None


class RouteRequest(BaseModel):
    text: str = Field(min_length=1, max_length=600)


class LinkRequest(BaseModel):
    url: str = Field(min_length=8, max_length=1000)


class CallRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=64)
    preview_token: str = Field(min_length=1, max_length=128)


class CallRef(CallRequest):
    call_id: str = Field(min_length=1, max_length=64)


class PhoneRequest(CallRequest):
    phone: str = Field(min_length=7, max_length=24)


class TranslateRequest(BaseModel):
    language: str = Field(min_length=1, max_length=8)
    texts: list[str] = Field(max_length=try_agent.MAX_TEXTS)


class TranscriptTurn(BaseModel):
    role: Literal["agent", "user"]
    text: str = Field(max_length=try_agent.MAX_CHARS * 4)


class SummaryRequest(CallRef):
    transcript: list[TranscriptTurn] = Field(default_factory=list, max_length=try_agent.MAX_TRANSCRIPT_TURNS * 2)


class ToolRequest(BaseModel):
    org_id: str = Field(min_length=1, max_length=64)
    agent_id: str = Field(min_length=1, max_length=64)
    call_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=40)
    args: dict[str, Any] = Field(default_factory=dict)


def _enabled() -> None:
    if not settings.TRY_ENABLED:
        raise HTTPException(status_code=404, detail="Not found")


def _client_ip(request: Request) -> str | None:
    """The visitor's IP. Behind TRY_TRUSTED_PROXY_HOPS proxies (the Next.js
    server is one), it is that many entries from the right of
    X-Forwarded-For; entries further left are client-supplied and ignored."""
    hops = settings.TRY_TRUSTED_PROXY_HOPS
    forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if hops > 0 and len(forwarded) >= hops:
        return forwarded[-hops]
    return request.client.host if request.client else None


def _raise(exc: try_agent.TryError) -> None:
    if isinstance(exc, try_allowance.AllowanceError):
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


_optional_bearer = HTTPBearer(auto_error=False)


async def optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_optional_bearer),
) -> Optional[dict[str, Any]]:
    """The signed-in member behind a public /try request, or None. A token that
    is invalid, has no organisation, or whose membership is gone counts as signed out."""
    from app import rbac

    payload = verify_token(credentials.credentials) if credentials else None
    if not payload or not payload.get("sub") or not payload.get("org_id"):
        return None
    email, org_id = str(payload["sub"]), str(payload["org_id"])
    if rbac.issued_before_password_change(email, payload):
        return None  # signed out by a password reset, as on every other route
    role = rbac.membership_role(email, org_id)
    if role is None:
        return None
    return {"email": email, "org_id": org_id, "role": role}


def _visitor(request: Request) -> try_allowance.Visitor:
    return try_allowance.visitor_for(request.headers.get(try_allowance.VISITOR_HEADER), _client_ip(request))


@router.get("/allowance")
async def allowance(request: Request) -> dict[str, Any]:
    """What this visitor has left: browser test agents and the free phone call."""
    _enabled()
    return try_allowance.allowance(_visitor(request))


@router.get("/catalogue")
async def catalogue() -> dict[str, Any]:
    """Templates, sectors and languages (with whether a test call works in each)."""
    _enabled()
    data = try_agent.catalogue()
    ready = set(try_agent.call_languages())
    data["languages"] = [{**lang, "call_ready": lang["code"] in ready} for lang in data["languages"]]
    data["phone"] = try_agent.phone_info()
    return data


@router.get("/sources")
async def sources_view(
    template_id: str = Query(min_length=1, max_length=40),
    sector_id: str = Query(min_length=1, max_length=40),
    topic: str = Query(default="", max_length=400),
) -> dict[str, Any]:
    """What the first two questions show for this template and sector."""
    _enabled()
    try:
        return try_agent.sources_view(template_id, sector_id, topic)
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/route")
async def route(body: RouteRequest, request: Request) -> dict[str, Any]:
    """The "Describe your agent" box: template, sector, topic and language."""
    _enabled()
    try:
        return await try_agent.route(body.text, _client_ip(request))
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/sources/upload")
async def add_upload(file: UploadFile, request: Request) -> dict[str, Any]:
    """A document whose text becomes session-only cards."""
    _enabled()
    data = await file.read(sources.MAX_UPLOAD_BYTES + 1)
    try:
        return try_agent.add_upload(file.filename or "document", data, _client_ip(request))
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/sources/link")
async def add_link(body: LinkRequest, request: Request) -> dict[str, Any]:
    """A public page whose text becomes session-only cards."""
    _enabled()
    try:
        return await try_agent.add_link(body.url, _client_ip(request))
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/agent")
async def agent(body: AgentRequest, request: Request) -> dict[str, Any]:
    """The agent for these answers: its greeting (in the call language, with
    the English), what it loaded, the tester's role card and the call stack.
    The prompt stays on the server."""
    _enabled()
    try:
        return await try_agent.build(body.answers.as_dict(), _client_ip(request))
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/prepare")
async def prepare(
    body: PrepareCallRequest, request: Request, user: Optional[dict[str, Any]] = Depends(optional_user)
) -> dict[str, Any]:
    """A short-lived agent to test-call, and the token that lets this visitor call it.
    Signed out, a browser agent uses one of the visitor's tries (``allowance``
    in the reply); signed in, nothing is counted (``allowance`` is null)."""
    _enabled()
    try:
        return await try_agent.prepare_call(
            body.answers.as_dict(),
            body.greeting,
            _client_ip(request),
            delivery=body.delivery,
            visitor=None if user else _visitor(request),
            replaces=body.replaces.model_dump() if body.replaces else None,
        )
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/call")
async def call(body: CallRequest, user: Optional[dict[str, Any]] = Depends(optional_user)) -> dict[str, Any]:
    """A browser test call. A signed-in builder's call counts for its organisation's browser minutes."""
    _enabled()
    try:
        return try_agent.register_call(body.agent_id, body.preview_token, str(user["org_id"]) if _can_build(user) else None)
    except try_agent.TryError as exc:
        _raise(exc)
        raise


def _can_build(user: Optional[dict[str, Any]]) -> bool:
    from app import rbac

    return bool(user) and rbac.has_permission(user.get("role"), "agents:write")


@router.post("/phone")
async def phone(
    body: PhoneRequest, request: Request, user: Optional[dict[str, Any]] = Depends(optional_user)
) -> dict[str, Any]:
    """Call the visitor's phone with their preview agent (one free answered
    call; 403 ``phone_call_used`` after that, which the builder turns into a
    sign-up offer). A signed-in builder is billed like ``/try/phone/workspace``."""
    _enabled()
    try:
        if _can_build(user):
            return await try_agent.phone_call(
                body.agent_id, body.preview_token, body.phone, _client_ip(request), str(user["org_id"])
            )
        return await try_agent.phone_call(
            body.agent_id, body.preview_token, body.phone, _client_ip(request), visitor=_visitor(request)
        )
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/phone/workspace")
async def phone_workspace(
    body: PhoneRequest, request: Request, current_user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """Signed in (the Package Builder in the sandbox): the same call, from the
    sandbox's number, counted against the organisation's test minutes."""
    _enabled()
    try:
        return await try_agent.phone_call(
            body.agent_id, body.preview_token, body.phone, _client_ip(request), str(current_user.get("org_id") or "")
        )
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/phone/status")
async def phone_status(
    body: CallRef, request: Request, user: Optional[dict[str, Any]] = Depends(optional_user)
) -> dict[str, Any]:
    """Ringing, on the call, or over (the builder polls this during a phone test
    call), whether the free call is now used, the visitor's allowance (null when
    signed in) and, once the call is over, its transcript."""
    _enabled()
    try:
        return try_agent.phone_status(
            body.agent_id, body.preview_token, body.call_id, None if user else _visitor(request)
        )
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/translate")
async def translate(body: TranslateRequest, request: Request) -> dict[str, Any]:
    """English lines for what was said on the test call."""
    _enabled()
    try:
        return {"english": await try_agent.to_english(body.language, body.texts, _client_ip(request))}
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/progress")
async def progress(body: CallRef) -> dict[str, Any]:
    """The flow and step the call is on (shown as tags in the team's review build)."""
    _enabled()
    try:
        return try_agent.call_progress(body.agent_id, body.preview_token, body.call_id)
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/summary")
async def summary(body: SummaryRequest, request: Request) -> dict[str, Any]:
    """The call record for "How your test call went"."""
    _enabled()
    try:
        return await try_agent.summarise(
            body.agent_id, body.preview_token, body.call_id, [t.model_dump() for t in body.transcript], _client_ip(request)
        )
    except try_agent.TryError as exc:
        _raise(exc)
        raise


@router.post("/save")
async def save(body: PrepareRequest, current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """After sign-in: create the tried agent in the caller's workspace."""
    try:
        agent_doc = await try_agent.save_to_workspace(
            str(current_user.get("org_id") or ""),
            str(current_user.get("email") or ""),
            body.answers.as_dict(),
            body.greeting,
        )
    except try_agent.TryError as exc:
        _raise(exc)
        raise
    return {"agent_id": agent_doc["agent_id"], "name": agent_doc.get("name")}


@router.post("/claim")
async def claim(request: Request, current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """After sign-in: every agent this browser (``X-Try-Visitor``) made while
    signed out, created in the caller's workspace. Safe to call again."""
    header = request.headers.get(try_allowance.VISITOR_HEADER)
    visitor = try_allowance.visitor_for(header, _client_ip(request))
    if not visitor.from_header:
        # Without the browser's id the network would stand in for it, and that
        # could pick up other people's agents on the same network.
        return {"saved": [], "failed": 0}
    return await try_agent.claim_drafts(
        str(current_user.get("org_id") or ""), str(current_user.get("email") or ""), visitor
    )


@router.post("/runtime/tool")
async def runtime_tool(body: ToolRequest, _: bool = Depends(verify_api_key)) -> dict[str, Any]:
    """The voice runtime's demo tools (internal API key). Refusals come back as
    ``{"error": ...}`` so the model can read them and recover. ``call_answered``
    and ``transcript`` are the runtime's reports on a preview phone call."""
    if body.name in try_agent.RUNTIME_EVENTS:
        return try_agent.runtime_event(body.org_id, body.agent_id, body.call_id, body.name, body.args)
    return calls.run_tool_safely(body.org_id, body.agent_id, body.call_id, body.name, body.args)
