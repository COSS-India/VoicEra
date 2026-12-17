"""Server-side encryption helpers for S3-compatible stores."""

from __future__ import annotations

from apps.storage.client import env

_SSE_MODES = frozenset({"none", "sse-s3"})
_BOOLEAN_LIKE = frozenset({"1", "true", "yes", "on", "0", "false", "no", "off"})
_SSE_PROVIDERS = frozenset({"s3", "minio", "rustfs"})


def supports_sse(provider: str) -> bool:
    """Return True when ``STORAGE_PROVIDER`` can honour ``S3_ENCRYPTION=sse-s3``."""
    return (provider or "").strip().lower() in _SSE_PROVIDERS


def sse_mode() -> str:
    """Return encryption mode; raise ``ValueError`` if invalid."""
    mode = (
        env("S3_ENCRYPTION", "MINIO_ENCRYPTION", default="none") or "none"
    ).strip().lower()
    if mode in _SSE_MODES:
        return mode
    hint = (
        " S3_ENCRYPTION/MINIO_ENCRYPTION is not a boolean."
        if mode in _BOOLEAN_LIKE
        else ""
    )
    raise ValueError(
        f"Invalid S3_ENCRYPTION/MINIO_ENCRYPTION={mode!r}; "
        f"expected one of {sorted(_SSE_MODES)}.{hint}"
    )


def sse_put_args() -> dict[str, str]:
    """Extra kwargs for ``put_object`` when SSE-S3 is enabled."""
    return {"ServerSideEncryption": "AES256"} if sse_mode() == "sse-s3" else {}
