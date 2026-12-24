"""xlogix telephony service registrations."""

from __future__ import annotations

from typing import Any

from apps.telephony.providers.xlogix.client import XlogixClient
from apps.telephony.providers.xlogix.config import XlogixConfig
from apps.telephony.registry import register_answer_xml, register_client

from . import xml as xml_mod


@register_client
def create_client(cfg: XlogixConfig) -> XlogixClient:
    return XlogixClient(cfg.auth_id, cfg.auth_token, cfg.base_url)


@register_answer_xml("xlogix")
def build_answer_stream_xml(
    websocket_url: str, *, sample_rate: int = 16000, **kwargs: Any
) -> str:
    return xml_mod.build_answer_stream_xml(websocket_url, sample_rate=sample_rate, **kwargs)
