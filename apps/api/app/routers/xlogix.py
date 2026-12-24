"""xlogix tenants, numbers and extensions.

Tenants and numbers belong to the deployment's distributor account, so they take the
internal API key and not a user token: anyone can sign up as an organisation admin.
Organisation admins manage their own extensions, and route numbers to agents with
``/phone-numbers/attach`` and ``/phone-numbers/detach``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import get_current_user, verify_api_key
from app.database_init import ROLE_ADMIN, ROLE_SUPER_ADMIN
from app.services import agent_telephony_service, xlogix_service
from app.services.agent_telephony_service import AgentTelephonyError
from app.services.phone_number_service import PhoneNumberError
from app.services.xlogix_service import XlogixServiceError
from apps.telephony.providers.xlogix import XlogixApiError, XlogixClient
from apps.telephony.providers.xlogix.schemas import (
    XlogixExtensionCreate,
    XlogixExtensionUpdate,
    XlogixNumberCreate,
    XlogixTenantCreate,
    XlogixTenantUpdate,
)

router = APIRouter(prefix="/xlogix", tags=["xlogix"])

_operator = [Depends(verify_api_key)]
_PASSED_ON = frozenset({400, 404, 409, 422})


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except (XlogixServiceError, PhoneNumberError, AgentTelephonyError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except XlogixApiError as exc:
        # A 401 or 403 from xlogix is about our credentials, not the caller's.
        code = exc.status_code if exc.status_code in _PASSED_ON else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(status_code=code, detail=exc.message) from exc


def _org_client(current_user: dict[str, Any] = Depends(get_current_user)) -> XlogixClient:
    """xlogix client with the credentials of the caller's organisation."""
    if current_user.get("role") not in (ROLE_SUPER_ADMIN, ROLE_ADMIN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can manage extensions",
        )
    org_id = current_user.get("org_id")
    if not org_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active organisation in token",
        )
    with _http_errors():
        return agent_telephony_service.load_telephony_client(str(org_id), "xlogix")


# --- Tenants (operator) ---


@router.get("/tenants", dependencies=_operator)
async def list_tenants() -> list[dict[str, Any]]:
    """Every xlogix tenant of this deployment. ``reference`` is the organisation id."""
    with _http_errors():
        return await xlogix_service.list_tenants()


@router.post("/tenants", status_code=status.HTTP_201_CREATED, dependencies=_operator)
async def create_tenant(body: XlogixTenantCreate) -> dict[str, Any]:
    """Create an organisation's tenant and store its credentials in Integrations."""
    with _http_errors():
        return await xlogix_service.create_tenant(
            body.org_id, name=body.name, email=body.email, timezone=body.timezone
        )


@router.get("/tenants/{org_id}", dependencies=_operator)
async def get_tenant(org_id: str) -> dict[str, Any]:
    """One organisation's tenant."""
    with _http_errors():
        return await xlogix_service.get_tenant(org_id)


@router.patch("/tenants/{org_id}", dependencies=_operator)
async def update_tenant(org_id: str, body: XlogixTenantUpdate) -> dict[str, Any]:
    """Change the time zone, or switch the tenant on or off."""
    with _http_errors():
        return await xlogix_service.update_tenant(org_id, body.model_dump(exclude_none=True))


@router.post("/tenants/{org_id}/token", dependencies=_operator)
async def rotate_tenant_token(org_id: str) -> dict[str, Any]:
    """Replace the tenant's token and store the new one."""
    with _http_errors():
        return await xlogix_service.rotate_token(org_id)


@router.delete(
    "/tenants/{org_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=_operator
)
async def delete_tenant(org_id: str) -> None:
    """Delete the tenant for good, with its extensions. Remove its numbers first."""
    with _http_errors():
        await xlogix_service.delete_tenant(org_id)


# --- Numbers (operator) ---


@router.get("/tenants/{org_id}/numbers", dependencies=_operator)
async def list_numbers(org_id: str) -> list[dict[str, Any]]:
    """The tenant's numbers, whether they are ready, and the answer URL of each."""
    with _http_errors():
        return await xlogix_service.list_numbers(org_id)


@router.post(
    "/tenants/{org_id}/numbers", status_code=status.HTTP_201_CREATED, dependencies=_operator
)
async def add_number(org_id: str, body: XlogixNumberCreate) -> dict[str, Any]:
    """Give a number to the tenant and add it to the organisation's inventory."""
    with _http_errors():
        return await xlogix_service.add_number(org_id, body.number, body.name)


@router.delete(
    "/tenants/{org_id}/numbers/{number}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=_operator,
)
async def remove_number(org_id: str, number: str) -> None:
    """Detach the number from its agent and take it from the tenant."""
    with _http_errors():
        await xlogix_service.remove_number(org_id, number)


# --- Extensions (organisation admins) ---


@router.get("/extensions")
async def list_extensions(client: XlogixClient = Depends(_org_client)) -> list[dict[str, Any]]:
    """Phones of the caller's organisation."""
    with _http_errors():
        return await client.list_extensions()


@router.post("/extensions", status_code=status.HTTP_201_CREATED)
async def add_extension(
    body: XlogixExtensionCreate, client: XlogixClient = Depends(_org_client)
) -> dict[str, Any]:
    """Add a phone. ``sip_password`` is only in this answer and is not stored."""
    with _http_errors():
        return await client.add_extension(body.extension, body.name, body.email)


@router.patch("/extensions/{extension}")
async def rename_extension(
    extension: str, body: XlogixExtensionUpdate, client: XlogixClient = Depends(_org_client)
) -> dict[str, Any]:
    """Rename a phone."""
    with _http_errors():
        return await client.rename_extension(extension, body.name)


@router.delete("/extensions/{extension}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_extension(
    extension: str, client: XlogixClient = Depends(_org_client)
) -> None:
    """Delete a phone."""
    with _http_errors():
        await client.delete_extension(extension)
