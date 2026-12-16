"""LID utterance-gate settings (model-server slot; optional threshold env)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from apps.providers.availability import lid_slot_deployed


@dataclass(frozen=True)
class LidSettings:
    """HTTP base URL that already includes the API prefix (e.g. ``.../v1``)."""

    url: str
    min_seconds: float = 1.0
    min_score: float = 0.4
    timeout_seconds: float = 5.0
    path: str = "/audio/lid"
    label_map: str = "bhashalid"


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _resolve_base_url() -> tuple[str, str] | None:
    """Return ``(base_url, path)`` for LID HTTP when the slot is deployed."""
    ms = (os.getenv("MODEL_SERVER_URL") or "").strip().rstrip("/")
    if not ms:
        return None
    if not lid_slot_deployed():
        return None
    return ms, "/audio/lid"


def load_lid_settings() -> LidSettings | None:
    """Return settings when a LID upstream is available; else ``None``."""
    resolved = _resolve_base_url()
    if resolved is None:
        return None
    url, default_path = resolved
    path = (os.getenv("LID_PATH") or default_path).strip() or default_path
    if not path.startswith("/"):
        path = "/" + path

    return LidSettings(
        url=url,
        min_seconds=max(0.5, _env_float("LID_MIN_SECONDS", 1.0)),
        min_score=min(1.0, max(0.0, _env_float("LID_MIN_SCORE", 0.4))),
        timeout_seconds=max(1.0, _env_float("LID_TIMEOUT_SECONDS", 5.0)),
        path=path,
        label_map=(os.getenv("LID_LABEL_MAP") or "bhashalid").strip().lower() or "bhashalid",
    )


def lid_enabled() -> bool:
    return load_lid_settings() is not None


_SWITCH_MODES = frozenset({"lid", "dls", "hybrid"})


def agent_switch_mode(agent: dict) -> str:
    """Return ``lid``, ``dls``, or ``hybrid`` (default ``dls``)."""
    config = agent.get("config") if isinstance(agent, dict) else None
    language = config.get("language") if isinstance(config, dict) else None
    if not isinstance(language, dict):
        return "dls"
    mode = str(language.get("switch_mode") or "dls").strip().lower()
    if mode == "llm_tool":
        mode = "dls"
    return mode if mode in _SWITCH_MODES else "dls"


def uses_lid_gate(mode: str) -> bool:
    return mode in {"lid", "hybrid"}


def uses_dls(mode: str) -> bool:
    return mode in {"dls", "hybrid"}
