"""xlogix request schemas, used by the API routes."""

from __future__ import annotations

from pydantic import BaseModel, Field

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class XlogixTenantCreate(BaseModel):
    org_id: str = Field(min_length=1, description="VoicEra organisation that gets the tenant.")
    name: str = Field(min_length=2, max_length=100)
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    timezone: str | None = Field(default=None, max_length=64, examples=["Asia/Kolkata"])


class XlogixTenantUpdate(BaseModel):
    timezone: str | None = Field(default=None, max_length=64)
    active: bool | None = Field(default=None, description="false stops the tenant's calls.")


class XlogixNumberCreate(BaseModel):
    number: str = Field(pattern=r"^\+[0-9]{10,15}$", examples=["+918012345678"])
    name: str | None = Field(default=None, max_length=50)


class XlogixExtensionCreate(BaseModel):
    extension: str = Field(pattern=r"^[0-9]{2,10}$", examples=["1001"])
    name: str = Field(min_length=1, max_length=100)
    email: str | None = Field(default=None, pattern=EMAIL_PATTERN, max_length=254)


class XlogixExtensionUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
