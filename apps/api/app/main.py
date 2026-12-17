"""Voicera FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import close_mongo_connection, connect_to_mongo, ping_database
from app.database_init import initialize_database
from app.routers import (
    agents,
    auth,
    calls,
    campaign,
    configuration,
    events,
    knowledge,
    languages,
    members,
    organisations,
    phone_numbers,
    rag,
    sla,
    tts_preview,
    users,
)

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Connect to FerretDB and ensure auth collections/indexes on startup."""
    logger.info("Starting up application...")
    try:
        connect_to_mongo()
        initialize_database()
        from app.services.agent_telephony_service import refresh_all_application_webhooks

        refreshed = await refresh_all_application_webhooks()
        logger.info(
            "Application started successfully (telephony webhooks refreshed=%s)",
            refreshed,
        )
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

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(users.router, prefix=settings.API_V1_PREFIX)
app.include_router(members.router, prefix=settings.API_V1_PREFIX)
app.include_router(organisations.router, prefix=settings.API_V1_PREFIX)
app.include_router(languages.router, prefix=settings.API_V1_PREFIX)
app.include_router(configuration.router, prefix=settings.API_V1_PREFIX)
app.include_router(auth.router, prefix=settings.API_V1_PREFIX)
app.include_router(agents.router, prefix=settings.API_V1_PREFIX)
app.include_router(phone_numbers.router, prefix=settings.API_V1_PREFIX)
app.include_router(calls.router, prefix=settings.API_V1_PREFIX)
app.include_router(campaign.router, prefix=settings.API_V1_PREFIX)
app.include_router(sla.router, prefix=settings.API_V1_PREFIX)
app.include_router(knowledge.router, prefix=settings.API_V1_PREFIX)
app.include_router(rag.router, prefix=settings.API_V1_PREFIX)
app.include_router(events.router, prefix=settings.API_V1_PREFIX)
app.include_router(tts_preview.router, prefix=settings.API_V1_PREFIX)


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
