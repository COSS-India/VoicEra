"""Evals service: the Run API (port 8100).

Run with ``uvicorn apps.evals.app:app --port 8100``. Each area owns its router file;
this module only mounts them.
"""

from __future__ import annotations

from fastapi import FastAPI

from apps.evals.runs.api import router as runs_router

API_PREFIX = "/api/v1/evals"

app = FastAPI(
    title="VoicEra Evals",
    description="Simulated calls against VoicEra agents",
    version="0.1.0",
)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "voicera-evals"}


app.include_router(runs_router, prefix=API_PREFIX)
