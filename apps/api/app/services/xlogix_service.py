"""xlogix tenants and numbers, managed with the deployment's distributor account.

An organisation has at most one xlogix tenant, found by ``reference`` = ``org_id``.
Its credentials go into ProviderAuth, so agents and phone numbers then work as with
any other telephony provider.
"""

from __future__ import annotations

import logging
from typing import Any

from app.config import settings
from app.services import auth_service, org_service, phone_number_service
from app.services.phone_number_service import PhoneNumberNotFoundError
from apps.telephony.providers.xlogix import XlogixDistributor
from apps.telephony.providers.xlogix.config import default_base_url

logger = logging.getLogger(__name__)

PROVIDER = "xlogix"


class XlogixServiceError(Exception):
    """A request VoicEra itself refuses."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _distributor() -> XlogixDistributor:
    distributor_id = settings.XLOGIX_DISTRIBUTOR_ID.strip()
    token = settings.XLOGIX_DISTRIBUTOR_TOKEN.strip()
    base_url = default_base_url()
    if not base_url or not distributor_id or not token:
        raise XlogixServiceError(
            "xlogix tenants are not enabled: set XLOGIX_BASE_URL, XLOGIX_DISTRIBUTOR_ID "
            "and XLOGIX_DISTRIBUTOR_TOKEN",
            status_code=503,
        )
    return XlogixDistributor(base_url, distributor_id, token)


async def _tenant(distributor: XlogixDistributor, org_id: str) -> dict[str, Any]:
    account = await distributor.find_account(org_id)
    if account is None:
        raise XlogixServiceError("This organisation has no xlogix tenant", status_code=404)
    return account


def _save_credentials(org_id: str, account_id: str, token: str) -> None:
    auth_service.upsert_provider_auth(
        org_id, PROVIDER, {"auth_id": account_id, "auth_token": token}
    )


async def list_tenants() -> list[dict[str, Any]]:
    return await _distributor().list_accounts()


async def get_tenant(org_id: str) -> dict[str, Any]:
    return await _tenant(_distributor(), org_id)


async def create_tenant(
    org_id: str, *, name: str, email: str, timezone: str | None
) -> dict[str, Any]:
    """Create the organisation's tenant and store its credentials."""
    distributor = _distributor()
    if org_service.get_organisation(org_id) is None:
        raise XlogixServiceError("Organisation not found", status_code=404)
    if auth_service.get_provider_auth(org_id, PROVIDER, mask_secrets=True):
        raise XlogixServiceError(
            "This organisation already has xlogix credentials", status_code=409
        )
    account = await distributor.create_account(
        reference=org_id, name=name, email=email, timezone=timezone
    )
    token = account.pop("auth_token")
    try:
        _save_credentials(org_id, account["account_id"], token)
    except Exception:
        # The token is shown once: a tenant whose token was not saved is of no use.
        logger.error("xlogix credentials not saved, deleting the new tenant org=%s", org_id)
        await distributor.delete_account(account["account_id"])
        raise
    logger.info("xlogix tenant created org=%s account=%s", org_id, account["account_id"])
    return account


async def update_tenant(org_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    distributor = _distributor()
    account = await _tenant(distributor, org_id)
    return await distributor.update_account(account["account_id"], changes)


async def rotate_token(org_id: str) -> dict[str, Any]:
    """Replace the tenant's token, here and at xlogix."""
    distributor = _distributor()
    account = await _tenant(distributor, org_id)
    token = await distributor.rotate_token(account["account_id"])
    _save_credentials(org_id, account["account_id"], token)
    return account


async def delete_tenant(org_id: str) -> None:
    """Delete the tenant with its extensions. Its numbers must be removed first."""
    distributor = _distributor()
    account = await _tenant(distributor, org_id)
    if await distributor.list_numbers(account["account_id"]):
        raise XlogixServiceError("Remove the tenant's numbers first", status_code=409)
    await distributor.delete_account(account["account_id"])
    auth_service.delete_provider_auth(org_id, PROVIDER)
    logger.info("xlogix tenant deleted org=%s account=%s", org_id, account["account_id"])


async def list_numbers(org_id: str) -> list[dict[str, Any]]:
    distributor = _distributor()
    account = await _tenant(distributor, org_id)
    return await distributor.list_numbers(account["account_id"])


async def add_number(org_id: str, number: str, name: str | None) -> dict[str, Any]:
    """Give a number to the tenant and add it to the organisation's inventory."""
    distributor = _distributor()
    account = await _tenant(distributor, org_id)
    added = await distributor.add_number(account["account_id"], number, name)
    try:
        await phone_number_service.attach(org_id, added["number"], PROVIDER)
    except Exception:
        await distributor.remove_number(account["account_id"], added["number"])
        raise
    return added


async def remove_number(org_id: str, number: str) -> None:
    """Detach the number from its agent and take it from the tenant."""
    distributor = _distributor()
    account = await _tenant(distributor, org_id)
    try:
        await phone_number_service.remove(org_id, number)
    except PhoneNumberNotFoundError:
        pass
    await distributor.remove_number(account["account_id"], number)
