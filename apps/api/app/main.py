"""Voicera FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import close_mongo_connection, connect_to_mongo, ping_database
from app.database_init import initialize_database
from app.routers import (
    agents,
    audit_log,
    auth,
    calls,
    callback_requests,
    campaign,
    configuration,
    contact_lists,
    copilot,
    events,
    knowledge,
    languages,
    members,
    organisations,
    phone_numbers,
    platform,
    rag,
    sandbox,
    secure,
    sla,
    try_agent,
    tts_preview,
    use_cases,
    users,
)
from app.routers import rbac as rbac_router
from app.rbac import authorize
from app.services.secure.request_context import RequestContextMiddleware
from app.services.secure.startup import configure_secure_runtime

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# VoicEra Secure: redact phone numbers / emails in every log line, and
# register the mock telephony provider when TELEPHONY_MOCK_ENABLED is set.
configure_secure_runtime()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Connect to FerretDB and ensure auth collections/indexes on startup."""
    logger.info("Starting up application...")
    try:
        connect_to_mongo()
        initialize_database()
        from app.rbac import migrate_legacy_roles

        migrate_legacy_roles()
        from app.services import mail

        mail.check_configuration()
        from app.services.user_service import remove_legacy_reset_tokens

        remove_legacy_reset_tokens()
        logger.info("Application started successfully")
    except Exception as exc:
        logger.error("Failed to start application: %s", exc)
        raise

    # Background nvidia-smi sampler (every 5s) + restart readiness clock.
    try:
        from app.services.sla.gpu import start_gpu_sampler

        start_gpu_sampler()
    except Exception as exc:
        logger.warning("SLA GPU sampler not started: %s", exc)

    yield

    logger.info("Shutting down application...")
    try:
        from app.services.sla.gpu import stop_gpu_sampler

        await stop_gpu_sampler()
    except Exception:
        pass
    close_mongo_connection()
    logger.info("Application shut down successfully")


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description=(
        "Voicera Backend API — auth, organisations, agents, "
        "provider catalogs, and credentials"
    ),
    contact={
        "name": "VoicEra",
        "url": "https://github.com/COSS-India/VoicEra",
        "email": "noreply@voicera.com",
    },
    servers=[
        {
            "url": "http://localhost:8000",
            "description": "Local VoicEra API",
        }
    ],
    openapi_tags=[
        {
            "name": "users",
            "description": "Signup, login, profile, and password reset.",
        },
        {
            "name": "members",
            "description": "Organisation membership, invites, and role changes.",
        },
        {
            "name": "organisations",
            "description": "Organisation lifecycle for the active tenant.",
        },
        {
            "name": "languages",
            "description": "Canonical language ids used by the agent builder.",
        },
        {
            "name": "configuration",
            "description": "STT, TTS, LLM, and telephony provider catalogs and settings.",
        },
        {
            "name": "auth",
            "description": "Provider credential schemas and stored organisation secrets.",
        },
        {
            "name": "agents",
            "description": "Voice agent create, read, update, and delete.",
        },
        {
            "name": "phone-numbers",
            "description": "Phone-number inventory and attachment to agents.",
        },
        {
            "name": "calls",
            "description": "Outbound, inbound, and browser calls, plus artifacts and metrics.",
        },
        {
            "name": "campaign",
            "description": "CSV-driven outbound campaigns, progress, and reports.",
        },
        {
            "name": "knowledge",
            "description": "Organisation knowledge-base documents.",
        },
        {
            "name": "rag",
            "description": "Retrieval over an organisation knowledge base.",
        },
        {
            "name": "system",
            "description": "Service metadata and health checks.",
        },
    ],
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(RequestContextMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

# Every router is guarded by central RBAC + adopter checks (app.rbac). Routes
# without an entry in rbac.ROUTE_POLICY are refused.
_guard = [Depends(authorize)]
for _router in (
    users.router,
    members.router,
    organisations.router,
    languages.router,
    configuration.router,
    auth.router,
    agents.router,
    phone_numbers.router,
    calls.router,
    campaign.router,
    sla.router,
    contact_lists.router,
    knowledge.router,
    rag.router,
    events.router,
    copilot.router,
    audit_log.router,
    secure.router,
    platform.router,
    rbac_router.router,
    tts_preview.router,
    use_cases.router,
    try_agent.router,
    sandbox.router,
    callback_requests.router,
    callback_requests.platform_router,
):
    app.include_router(_router, prefix=settings.API_V1_PREFIX, dependencies=_guard)

@app.exception_handler(RequestValidationError)
async def _validation_errors(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Standard 422 body, with a plain message for invalid email addresses."""
    errors = []
    for err in exc.errors():
        if err.get("loc") and str(err["loc"][-1]).endswith("email"):
            err = {**err, "msg": "Enter a valid email address (for example name@organisation.gov.in)."}
        errors.append(err)
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


@app.get("/", tags=["system"])
async def root() -> dict[str, str]:
    """Root welcome endpoint."""
    return {
        "message": f"Welcome to {settings.PROJECT_NAME}",
        "version": settings.VERSION,
        "docs": "/docs",
    }


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    """Liveness/readiness probe including database ping."""
    db_ok = ping_database()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "up" if db_ok else "down",
    }
