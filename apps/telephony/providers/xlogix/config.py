"""xlogix telephony provider configuration (auth + settings)."""

from __future__ import annotations

import os
from typing import Literal

from pydantic import Field

from apps.telephony.base import BaseTelephonyAuth, BaseTelephonyConfig, BaseTelephonySettings
from apps.telephony.registry import register_telephony


def default_base_url() -> str:
    """Partner API URL of the deployment. There is no shared public endpoint to default to."""
    return os.environ.get("XLOGIX_BASE_URL", "").strip()


class XlogixAuth(BaseTelephonyAuth):
    auth_id: str = Field(
        description="xlogix account ID, starts with XA (Integrations model: XlogixAuthId).",
        json_schema_extra={
            "secret": True,
            "integration_model": "XlogixAuthId",
        },
    )
    auth_token: str = Field(
        description="xlogix account token (Integrations model: XlogixAuthToken).",
        json_schema_extra={
            "secret": True,
            "integration_model": "XlogixAuthToken",
        },
    )


class XlogixSettings(BaseTelephonySettings):
    base_url: str = Field(
        default_factory=default_base_url,
        description="xlogix partner API base URL (from XLOGIX_BASE_URL).",
    )


@register_telephony
class XlogixConfig(XlogixAuth, XlogixSettings, BaseTelephonyConfig):
    """xlogix cloud PBX telephony."""

    name: str = "xlogix"
    provider: Literal["xlogix"] = "xlogix"
