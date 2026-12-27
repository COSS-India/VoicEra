"""Whether a provider is usable for configuration ``authenticated`` flags.

Cloud / adapter / telephony: org has stored credentials, or the platform
supplies them on the org's behalf.
Local: always usable — the deployment ships the model-server, so these need no
credential and are offered to every organisation for free.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import AbstractSet

# provider_id -> model-server slot id (GET /v1/models ``data[].id``).
LOCAL_GATEWAY_MODELS: dict[str, str] = {}


def register_local(provider: str, gateway_model_id: str) -> None:
    """Mark a provider as served by the model-server, under this slot id."""
    LOCAL_GATEWAY_MODELS[provider] = gateway_model_id


def clear_local_registrations() -> None:
    """Test helper: drop registered local providers."""
    LOCAL_GATEWAY_MODELS.clear()


def is_authenticated(
    provider: str,
    configured: AbstractSet[str],
    platform: AbstractSet[str] = frozenset(),
) -> bool:
    """Return whether ``provider`` should show as authenticated (selectable)."""
    return auth_source(provider, configured, platform) is not None


def auth_source(
    provider: str,
    configured: AbstractSet[str],
    platform: AbstractSet[str] = frozenset(),
) -> str | None:
    """Why ``provider`` is usable: ``"local"``, ``"org"``, ``"platform"``, or None.

    Local first (needs no credential at all), then the org's own credentials,
    then the platform's — an org that connected its own key should read as
    "Connected", not "Included".

    Local providers are offered when the model-server lists their slot id
    (GET /v1/models, cached 10 s). A failed probe keeps the last good list, and
    a model-server that has never answered shows them all, so a momentarily
    unreachable model-server does not make them vanish from the UI.
    """
    if provider in LOCAL_GATEWAY_MODELS:
        deployed = _deployed_ids()
        if deployed is None or LOCAL_GATEWAY_MODELS[provider] in deployed:
            return "local"
        return None
    if provider in configured:
        return "org"
    if provider in platform:
        return "platform"
    return None


_CACHE_TTL_S = 10.0
_cache_at = 0.0
_last_good: frozenset[str] | None = None  # None: model-server never answered


def _deployed_ids() -> frozenset[str] | None:
    """Slot ids the model-server serves; last good list on failure; None if never reached."""
    global _cache_at, _last_good
    now = time.monotonic()
    if _cache_at and (now - _cache_at) < _CACHE_TTL_S:
        return _last_good
    _cache_at = now
    fetched = _fetch_deployed_ids()
    if fetched is not None:
        _last_good = fetched
    return _last_good


def _fetch_deployed_ids() -> frozenset[str] | None:
    base = (os.getenv("MODEL_SERVER_URL") or "").strip().rstrip("/")
    if not base:
        return None
    try:
        with urllib.request.urlopen(f"{base}/models", timeout=2.0) as resp:
            payload = json.loads(resp.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return None
    return frozenset(
        e["id"] for e in data
        if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"]
    )
