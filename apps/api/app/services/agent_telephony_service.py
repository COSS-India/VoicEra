"""Telephony application lifecycle for org-scoped agents.

Provider-agnostic bridge: org credentials + voice webhook URLs in, registry
clients out. Vendor-specific HTTP lives in ``apps.telephony``.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from app.config import settings
from app.services import auth_service
from apps.telephony.registry import build_config, create_client, registered_providers

logger = logging.getLogger(__name__)


class AgentTelephonyError(Exception):
    """Raised when telephony provisioning or teardown fails."""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def supported_providers() -> frozenset[str]:
    """Telephony provider ids registered in ``apps.telephony``."""
    return registered_providers()


def _require_provider(provider: str) -> str:
    normalized = (provider or "").strip().lower()
    if normalized not in supported_providers():
        raise AgentTelephonyError(f"Unsupported telephony provider: {provider}")
    return normalized


def _require_voice_server_base_url() -> str:
    base = (settings.VOICE_SERVER_BASE_URL or "").strip().rstrip("/")
    if not base:
        raise AgentTelephonyError(
            "VOICE_SERVER_BASE_URL is not configured; required for telephony agents"
        )
    return base


def build_answer_urls(
    org_id: str,
    agent_id: str,
    call_id: str | None = None,
) -> tuple[str, str]:
    """Build answer and hangup webhook URLs for an org-scoped agent.

    Both use the same ``/answer`` endpoint; the voice server dispatches by
    ``org_id`` and ``agent_id``. When ``call_id`` is set (outbound), it is
    included for runtime correlation with CallLogs.
    """
    base = _require_voice_server_base_url()
    params: dict[str, str] = {"agent_id": agent_id, "org_id": org_id}
    if call_id:
        params["call_id"] = call_id
    query = urlencode(params)
    answer_url = f"{base}/answer?{query}"
    return answer_url, answer_url


# Catalog / registry metadata — never forwarded as dial credentials.
_CONFIG_META_KEYS = frozenset({"provider", "name", "kind"})


def _nonempty_config_fields(config: Any) -> dict[str, Any]:
    """Flatten a built telephony config into dial defaults (provider-agnostic).

    Provider-specific secrets flow through automatically via ``model_dump``;
    this layer never names vendors or field keys.
    """
    if hasattr(config, "model_dump"):
        raw = config.model_dump()
    else:
        raw = {
            key: getattr(config, key)
            for key in dir(config)
            if not key.startswith("_") and not callable(getattr(config, key, None))
        }
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key in _CONFIG_META_KEYS or value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        out[key] = value
    return out


def get_provider_dial_credentials(org_id: str, provider: str) -> dict[str, Any]:
    """Return auth secrets and base URL for outbound dialing.

    Merges stored ProviderAuth with built config defaults (any secret /
    settings fields the provider model exposes), then forces ``base_url``
    from the registered config.
    """
    config = _build_config(org_id, provider)
    stored = auth_service.get_provider_auth(org_id, provider, mask_secrets=False) or {}
    auth = dict(stored.get("auth") or {})
    for key, value in _nonempty_config_fields(config).items():
        auth.setdefault(key, value)
    result: dict[str, Any] = {
        key: value
        for key, value in auth.items()
        if value is not None and str(value).strip() != ""
    }
    result["base_url"] = str(config.base_url)
    return result


def _build_config(org_id: str, provider: str):
    provider = _require_provider(provider)

    stored = auth_service.get_provider_auth(org_id, provider, mask_secrets=False)
    if not stored or not stored.get("auth"):
        raise AgentTelephonyError(
            f"Telephony credentials for provider '{provider}' are not configured "
            f"for this organisation. Configure them via POST /auth."
        )

    auth = stored["auth"]

    # Pass all stored secret fields so provider-specific secrets reach
    # build_config without vendor branches here.
    config_kwargs: dict[str, Any] = {
        key: value
        for key, value in auth.items()
        if value is not None and str(value).strip() != ""
    }

    try:
        config = build_config(provider, **config_kwargs)
    except (ValueError, TypeError) as exc:
        raise AgentTelephonyError(str(exc)) from exc

    auth_id = str(getattr(config, "auth_id", None) or "").strip()
    auth_token = str(getattr(config, "auth_token", None) or "").strip()
    if not auth_id or not auth_token:
        raise AgentTelephonyError(
            f"Incomplete telephony credentials for provider '{provider}' "
            f"(auth_id and auth_token required)."
        )
    return config


def load_telephony_client(org_id: str, provider: str):
    """Return a configured telephony client for ``provider``."""
    config = _build_config(org_id, provider)
    return create_client(config)


def _attachment_from_result(
    provider: str,
    org_id: str,
    agent_id: str,
    application_id: str,
) -> dict[str, Any]:
    answer_url, hangup_url = build_answer_urls(org_id, agent_id)
    return {
        "provider": provider,
        "application_id": application_id,
        "answer_url": answer_url,
        "hangup_url": hangup_url,
    }


def _raise_on_fail(result: dict[str, Any], action: str) -> None:
    if result.get("status") == "success":
        return
    message = str(result.get("message") or f"Telephony {action} failed")
    raise AgentTelephonyError(message, status_code=502)


async def provision_application(
    org_id: str,
    provider: str,
    agent_id: str,
) -> dict[str, Any]:
    """Create a provider application named by ``agent_id`` and return the attachment.

    Using the stable UUID ``agent_id`` as ``app_name`` keeps names valid for
    typical Letters/Numbers/-/_ provider rules (spaces are often rejected).

    When the client returns ``answer_url`` / ``hangup_url`` (e.g. DIY WSS media),
    those override the default ``/answer`` webhook URLs.
    """
    provider = _require_provider(provider)
    answer_url, hangup_url = build_answer_urls(org_id, agent_id)
    client = load_telephony_client(org_id, provider)
    result = await client.create_application(agent_id, answer_url)
    _raise_on_fail(result, "application creation")
    application_id = result.get("app_id")
    if not application_id:
        raise AgentTelephonyError(
            "Telephony provider did not return an application id",
            status_code=502,
        )
    attachment = _attachment_from_result(
        provider, org_id, agent_id, str(application_id)
    )
    if result.get("answer_url"):
        attachment["answer_url"] = str(result["answer_url"])
    if "hangup_url" in result:
        attachment["hangup_url"] = str(result.get("hangup_url") or "")
    else:
        attachment["hangup_url"] = hangup_url
    return attachment


async def delete_application(org_id: str, attachment: dict[str, Any]) -> None:
    """Best-effort delete of a provider application."""
    provider = str(attachment.get("provider") or "").strip()
    application_id = str(attachment.get("application_id") or "").strip()
    if not provider or not application_id:
        return
    try:
        client = load_telephony_client(org_id, provider)
        result = await client.delete_application(application_id)
        if result.get("status") != "success":
            logger.warning(
                "Failed to delete telephony application org=%s provider=%s app_id=%s: %s",
                org_id,
                provider,
                application_id,
                result.get("message"),
            )
    except AgentTelephonyError as exc:
        logger.warning(
            "Skipping telephony application delete org=%s provider=%s app_id=%s: %s",
            org_id,
            provider,
            application_id,
            exc.message,
        )
    except Exception:
        logger.exception(
            "Unexpected error deleting telephony application org=%s provider=%s app_id=%s",
            org_id,
            provider,
            application_id,
        )


async def rename_application(
    org_id: str,
    attachment: dict[str, Any],
    new_name: str,
) -> None:
    """Rename an existing provider application when the agent name changes."""
    provider = str(attachment.get("provider") or "").strip()
    application_id = str(attachment.get("application_id") or "").strip()
    if not provider or not application_id:
        return
    client = load_telephony_client(org_id, provider)
    result = await client.update_application_name(application_id, new_name)
    _raise_on_fail(result, "application rename")


async def list_provider_numbers(org_id: str, provider: str) -> list[str]:
    """List phone numbers on the org's provider account."""
    provider = _require_provider(provider)
    client = load_telephony_client(org_id, provider)
    result = await client.list_numbers()
    _raise_on_fail(result, "list numbers")
    numbers = result.get("numbers") or []
    return [str(n) for n in numbers if n]


async def link_number(
    org_id: str,
    provider: str,
    phone_number: str,
    application_id: str,
    *,
    stream_url: str | None = None,
) -> None:
    """Bind a phone number to a provider application.

    ``stream_url`` is optional media/WSS endpoint for providers that map DIDs
    to a websocket (ignored by providers that only need application binding).
    """
    provider = _require_provider(provider)
    client = load_telephony_client(org_id, provider)
    result = await client.link_number(
        phone_number,
        application_id,
        stream_url=(stream_url or "").strip() or None,
    )
    _raise_on_fail(result, "link number")


async def unlink_number(org_id: str, provider: str, phone_number: str) -> None:
    """Unbind a phone number from its provider application."""
    provider = _require_provider(provider)
    client = load_telephony_client(org_id, provider)
    result = await client.unlink_number(phone_number)
    _raise_on_fail(result, "unlink number")


def _attachment_urls_for_provider(
    provider: str,
    answer_url: str,
    hangup_url: str,
) -> tuple[str, str]:
    """Map HTTPS webhooks to what we store on the agent telephony attachment."""
    normalized = provider.strip().lower()
    if normalized == "vi":
        from apps.telephony.providers.vi.auth_helpers import answer_url_to_vi_stream

        return answer_url_to_vi_stream(answer_url), ""
    if normalized == "go2market":
        from apps.telephony.providers.go2market.helpers import answer_url_to_agent_wss

        return answer_url_to_agent_wss(answer_url), ""
    return answer_url, hangup_url


def desired_telephony_attachment_urls(
    org_id: str,
    agent_id: str,
    provider: str,
) -> tuple[str, str]:
    """Answer/hangup URLs that should be stored for this agent today."""
    answer_url, hangup_url = build_answer_urls(org_id, agent_id)
    return _attachment_urls_for_provider(provider, answer_url, hangup_url)


async def refresh_application_webhooks(
    org_id: str,
    agent_id: str,
    attachment: dict[str, Any],
) -> dict[str, Any]:
    """Push current ``VOICE_SERVER_BASE_URL`` webhooks to the provider when stale.

    Returns an updated attachment dict (same object fields if already current).
    """
    provider = str(attachment.get("provider") or "").strip().lower()
    application_id = str(attachment.get("application_id") or "").strip()
    if not provider or not application_id:
        return attachment

    https_answer, https_hangup = build_answer_urls(org_id, agent_id)
    desired_answer, desired_hangup = _attachment_urls_for_provider(
        provider,
        https_answer,
        https_hangup,
    )
    current_answer = str(attachment.get("answer_url") or "").strip()
    current_hangup = str(attachment.get("hangup_url") or "").strip()
    if current_answer == desired_answer and current_hangup == (
        desired_hangup or current_hangup
    ):
        return attachment

    client = load_telephony_client(org_id, provider)
    updater = getattr(client, "update_application_webhooks", None)
    if callable(updater) and provider in ("plivo", "vobiz"):
        if provider == "plivo":
            result = await updater(application_id, https_answer, https_hangup)
        else:
            result = await updater(application_id, https_answer, "")
        _raise_on_fail(result, "application webhook update")

    updated = dict(attachment)
    updated["answer_url"] = desired_answer
    if provider == "plivo":
        updated["hangup_url"] = https_hangup
    elif desired_hangup:
        updated["hangup_url"] = desired_hangup
    logger.info(
        "Refreshed telephony webhooks org_id=%s agent_id=%s provider=%s",
        org_id,
        agent_id,
        provider,
    )
    return updated


async def refresh_all_application_webhooks() -> int:
    """Sync every telephony agent's provider application to ``VOICE_SERVER_BASE_URL``."""
    try:
        _require_voice_server_base_url()
    except AgentTelephonyError:
        logger.info(
            "Skipping telephony webhook refresh: VOICE_SERVER_BASE_URL is not set"
        )
        return 0

    from datetime import datetime, timezone

    from app.database import get_database

    collection = get_database()["Agents"]
    query = {
        "agent_category": "telephony",
        "telephony.application_id": {"$exists": True, "$nin": [None, ""]},
    }
    refreshed = 0
    for doc in collection.find(query):
        org_id = str(doc.get("org_id") or "").strip()
        agent_id = str(doc.get("agent_id") or "").strip()
        attachment = doc.get("telephony")
        if not org_id or not agent_id or not isinstance(attachment, dict):
            continue
        try:
            new_attachment = await refresh_application_webhooks(
                org_id,
                agent_id,
                attachment,
            )
        except AgentTelephonyError as exc:
            logger.warning(
                "Telephony webhook refresh failed org_id=%s agent_id=%s: %s",
                org_id,
                agent_id,
                exc.message,
            )
            continue
        except Exception:
            logger.exception(
                "Telephony webhook refresh error org_id=%s agent_id=%s",
                org_id,
                agent_id,
            )
            continue

        if new_attachment == attachment:
            continue

        collection.update_one(
            {"org_id": org_id, "agent_id": agent_id},
            {
                "$set": {
                    "telephony": new_attachment,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            },
        )
        refreshed += 1

        linked = str(doc.get("linked_phone_number") or "").strip()
        provider = str(new_attachment.get("provider") or "").strip()
        if linked and provider == "go2market":
            try:
                await link_number(
                    org_id,
                    provider,
                    linked,
                    str(new_attachment.get("application_id") or ""),
                    stream_url=str(new_attachment.get("answer_url") or ""),
                )
            except AgentTelephonyError as exc:
                logger.warning(
                    "Go2Market DID re-link after webhook refresh failed "
                    "org_id=%s agent_id=%s phone=%s: %s",
                    org_id,
                    agent_id,
                    linked,
                    exc.message,
                )

    return refreshed
