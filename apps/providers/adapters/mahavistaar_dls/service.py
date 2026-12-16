"""Build Pipecat services from MahaVISTAAR DLS configs."""

from __future__ import annotations

from ...registry import register_llm
from .catalog import resolve_base_url
from .config import MahaVistaarDlsLLMConfig


def _require_auth_pem(cfg: MahaVistaarDlsLLMConfig) -> str:
    private_key = str(getattr(cfg, "private_key", "") or "").strip()
    if not private_key:
        raise ValueError(
            "MahaVISTAAR DLS requires auth secret 'private_key' (RSA private key PEM)."
        )
    return private_key


@register_llm
def create_llm(cfg: MahaVistaarDlsLLMConfig):
    from .llm import MahaVistaarDlsLLMService

    return MahaVistaarDlsLLMService(
        private_key=_require_auth_pem(cfg),
        jwt_sub=cfg.jwt_sub,
        base_url=resolve_base_url(cfg.base_url),
        model=cfg.model,
    )
