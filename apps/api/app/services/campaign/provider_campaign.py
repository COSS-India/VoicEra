"""Lookup optional provider campaign hooks without importing a vendor package."""

from __future__ import annotations

from typing import Any

from apps.telephony.registry import get_campaign_hooks


def hooks_for_provider(provider: str) -> Any | None:
    return get_campaign_hooks(provider)


def hooks_for(campaign: dict[str, Any]) -> Any | None:
    return hooks_for_provider(str(campaign.get("telephony_provider") or ""))


def is_provider_campaign(campaign: dict[str, Any]) -> bool:
    hooks = hooks_for(campaign)
    checker = getattr(hooks, "is_campaign", None)
    return bool(callable(checker) and checker(campaign))


def uses_direct_submit(campaign: dict[str, Any]) -> bool:
    hooks = hooks_for(campaign)
    checker = getattr(hooks, "is_direct_submit", None)
    return bool(callable(checker) and checker(campaign))


def uses_direct_path(campaign: dict[str, Any]) -> bool:
    hooks = hooks_for(campaign)
    checker = getattr(hooks, "uses_direct_path", None)
    if callable(checker):
        return bool(checker(campaign))
    return uses_direct_submit(campaign) or is_provider_campaign(campaign)


def campaign_submitted(campaign: dict[str, Any]) -> bool:
    hooks = hooks_for(campaign)
    checker = getattr(hooks, "submitted", None)
    return bool(callable(checker) and checker(campaign))
