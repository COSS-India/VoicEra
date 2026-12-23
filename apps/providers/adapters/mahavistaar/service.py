"""Build Pipecat services from MahaVISTAAR configs."""

from __future__ import annotations

from ...registry import register_llm
from .catalog import (
    BHARAT_VISTAAR_DEV_MODEL,
    MODEL_VOICE_BHILI_URLS,
    resolve_auth_secret,
    resolve_backend,
    resolve_base_url,
    resolve_completions_path,
    resolve_languages,
)
from .config import MahaVistaarLLMConfig


def _require_auth_pem(cfg: MahaVistaarLLMConfig, model: str) -> str:
    """Load the catalog-mapped PEM for this model (Vistaar or Bharat prod/dev)."""
    auth_secret = resolve_auth_secret(model)
    private_key = str(getattr(cfg, auth_secret, "") or "").strip()
    if not private_key:
        raise ValueError(
            f"MahaVISTAAR model {model!r} requires auth secret {auth_secret!r} "
            "(RSA private key PEM)."
        )
    return private_key


@register_llm
def create_llm(cfg: MahaVistaarLLMConfig):
    backend = resolve_backend(cfg.model)
    allowed = resolve_languages(cfg.model)
    if cfg.source_lang not in allowed:
        raise ValueError(
            f"MahaVISTAAR source_lang {cfg.source_lang!r} is not supported for "
            f"model {cfg.model!r}; expected one of {allowed}"
        )

    base_url = resolve_base_url(cfg.model, cfg.base_url)
    # Dev chat completions accept the session headers with no bearer token.
    # Prod still verifies an RS256 JWT.
    private_key = (
        ""
        if backend == "bharatvistaar" and cfg.model == BHARAT_VISTAAR_DEV_MODEL
        else _require_auth_pem(cfg, cfg.model)
    )

    if backend == "bharatvistaar":
        from .bharat_vistaar_llm import BharatVistaarLLMService

        return BharatVistaarLLMService(
            private_key=private_key,
            base_url=base_url,
            completions_path=resolve_completions_path(cfg.model),
            model=cfg.model,
            source_lang=cfg.source_lang,
        )

    from .llm import MahaVistaarLLMService

    return MahaVistaarLLMService(
        private_key=private_key,
        jwt_sub=cfg.jwt_sub,
        base_url=base_url,
        voice_bhili_url=MODEL_VOICE_BHILI_URLS.get(cfg.model, ""),
        model=cfg.model,
        source_lang=cfg.source_lang,
        target_lang=cfg.target_lang,
        send_greeting_to_llm=cfg.send_greeting_to_llm,
        use_participant_phone=cfg.send_phone_number_to_llm,
    )
