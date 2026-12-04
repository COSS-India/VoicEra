"""Telephony application lifecycle for org-scoped agents.

Provider-agnostic bridge: org credentials + voice webhook URLs in, registry
clients out. Vendor-specific HTTP lives in ``apps.telephony``.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from app.config import settings
from app.services import auth_service, platform_auth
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
    config, _ = _build_config(org_id, provider)
    auth = dict(_resolve_auth(org_id, _require_provider(provider))[0])
    for key, value in _nonempty_config_fields(config).items():
        auth.setdefault(key, value)
    result: dict[str, Any] = {
        key: value
        for key, value in auth.items()
        if value is not None and str(value).strip() != ""
    }
    result["base_url"] = str(config.base_url)
    return result


def _resolve_auth(org_id: str, provider: str) -> tuple[dict[str, Any], str]:
    """Org credentials first, then the sandbox platform key (plivo only)."""
    resolved = platform_auth.resolve(org_id, provider)
    if resolved is None:
        raise AgentTelephonyError(
            f"Telephony credentials for provider '{provider}' are not configured "
            f"for this organisation. Configure them via POST /auth."
        )
    return resolved


def _build_config(org_id: str, provider: str):
    provider = _require_provider(provider)
    auth, source = _resolve_auth(org_id, provider)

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
    return config, source


def credential_source(org_id: str, provider: str) -> str:
    """``"org"`` or ``"platform"`` — whose credentials this org's calls use."""
    return _build_config(org_id, provider)[1]


def _require_org_source(org_id: str, provider: str) -> None:
    if credential_source(org_id, provider) == platform_auth.SOURCE_PLATFORM:
        raise AgentTelephonyError(
            "Phone numbers are managed by the sandbox", status_code=409
        )


def load_telephony_client(org_id: str, provider: str):
    """Return a configured telephony client for ``provider``."""
    config, _ = _build_config(org_id, provider)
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
    _, source = _resolve_auth(org_id, provider)
    if source == platform_auth.SOURCE_PLATFORM:
        # Shared sandbox account: nothing is created on it.
        return {
            "provider": provider,
            "application_id": None,
            "answer_url": answer_url,
            "hangup_url": hangup_url,
            "source": source,
        }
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
    attachment["source"] = source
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
    _require_org_source(org_id, provider)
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
    _require_org_source(org_id, provider)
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
    _require_org_source(org_id, provider)
    client = load_telephony_client(org_id, provider)
    result = await client.unlink_number(phone_number)
    _raise_on_fail(result, "unlink number")
