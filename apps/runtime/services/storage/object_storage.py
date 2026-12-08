"""S3 object storage (boto3) for per-call transcripts and recordings.

Configuration uses ``S3_*`` environment variables, falling back to the older
``MINIO_*`` names (see ``apps/api/app/storage/object_storage.py``).

``S3_ENCRYPTION=sse-s3`` (``MINIO_ENCRYPTION``) requests server-side encryption
on every upload; :func:`verify_sse_support` checks at startup that the object
store applies it. SSE-S3 is supported for ``STORAGE_PROVIDER`` ``s3``, ``minio``
and ``rustfs`` only.
"""

from __future__ import annotations

import asyncio
import os
import socket
import uuid
from functools import lru_cache
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from loguru import logger

_SSE_MODES = frozenset({"none", "sse-s3"})
_BOOLEAN_LIKE = frozenset({"1", "true", "yes", "on", "0", "false", "no", "off"})
_SSE_PROVIDERS = frozenset({"s3", "minio", "rustfs"})
_SSE_PROBE_ATTEMPTS = 3
DEFAULT_BUCKET = "voicera-local-dev"
DEFAULT_REGION = "us-east-1"


def _safe_segment(value: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in value) or "unknown"


def _env(*keys: str, default: str = "") -> str:
    for key in keys:
        value = os.getenv(key)
        if value is not None and value != "":
            return value
    return default


def _env_bool(*keys: str, default: bool = False) -> bool:
    value = _env(*keys, default="").strip().lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on"}


def storage_provider() -> str:
    """Return the configured ``STORAGE_PROVIDER`` (default ``minio``)."""
    return (_env("STORAGE_PROVIDER", default="minio") or "minio").strip().lower()


def sse_mode() -> str:
    """Return encryption mode; raise ``ValueError`` if invalid."""
    mode = (_env("S3_ENCRYPTION", "MINIO_ENCRYPTION", default="none") or "none").strip().lower()
    if mode in _SSE_MODES:
        return mode
    hint = " S3_ENCRYPTION/MINIO_ENCRYPTION is not a boolean." if mode in _BOOLEAN_LIKE else ""
    raise ValueError(
        f"Invalid S3_ENCRYPTION/MINIO_ENCRYPTION={mode!r}; "
        f"expected one of {sorted(_SSE_MODES)}.{hint}"
    )


def _sse_args() -> dict[str, str]:
    return {"ServerSideEncryption": "AES256"} if sse_mode() == "sse-s3" else {}


def describe_storage_error(exc: BaseException) -> str:
    """One-line description of a storage failure (code, message, HTTP status)."""
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        text = str(error.get("Code") or "UnknownError")
        if error.get("Message"):
            text += f": {error['Message']}"
        if status_code:
            text += f" (HTTP {status_code})"
        return text
    return f"{type(exc).__name__}: {exc}"


def object_key(org_id: str, call_id: str, filename: str) -> str:
    return f"{_safe_segment(org_id)}/{_safe_segment(call_id)}/{filename}"


def object_uri(org_id: str, call_id: str, filename: str) -> str:
    """Return the ``s3://bucket/key`` URI stored on the CallLog for a call artifact."""
    return f"s3://{_storage_bucket()}/{object_key(org_id, call_id, filename)}"


def _storage_endpoint() -> str | None:
    endpoint = _env("S3_ENDPOINT", "MINIO_ENDPOINT").strip()
    if not endpoint:
        return None
    if "://" in endpoint:
        return endpoint
    scheme = "https" if _env_bool("S3_SECURE", "MINIO_SECURE") else "http"
    return f"{scheme}://{endpoint}"


def _storage_bucket() -> str:
    return _env("S3_BUCKET", "MINIO_BUCKET", default=DEFAULT_BUCKET)


def _build_s3_client(
    *, connect_timeout: float = 10, read_timeout: float = 60, max_attempts: int = 5
) -> Any:
    access_key = _env("S3_ACCESS_KEY", "MINIO_ACCESS_KEY")
    secret_key = _env("S3_SECRET_KEY", "MINIO_SECRET_KEY")
    credentials: dict[str, str] = {}
    if access_key or secret_key:
        credentials = {"aws_access_key_id": access_key, "aws_secret_access_key": secret_key}
    return boto3.session.Session().client(
        "s3",
        endpoint_url=_storage_endpoint(),
        region_name=_env("S3_REGION", "AWS_REGION", "AWS_DEFAULT_REGION", default=DEFAULT_REGION),
        verify=_env("S3_CA_BUNDLE", "SSL_CERT_FILE") or None,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            retries={"mode": "adaptive", "total_max_attempts": max_attempts},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
        ),
        **credentials,
    )


@lru_cache
def _s3_client() -> Any:
    return _build_s3_client()


def _s3_probe_client() -> Any:
    """Client with short timeouts and no retries, so a startup probe cannot hang."""
    return _build_s3_client(connect_timeout=5, read_timeout=10, max_attempts=1)


def _upload_bytes_sync(
    org_id: str,
    call_id: str,
    filename: str,
    data: bytes,
    content_type: str,
) -> str:
    _s3_client().put_object(
        Bucket=_storage_bucket(),
        Key=object_key(org_id, call_id, filename),
        Body=data,
        ContentLength=len(data),
        ContentType=content_type,
        **_sse_args(),
    )
    return object_uri(org_id, call_id, filename)


async def upload_bytes(
    org_id: str,
    call_id: str,
    filename: str,
    data: bytes,
    content_type: str,
) -> str | None:
    """Upload bytes to object storage; return the ``s3://`` URI on success."""
    uri = object_uri(org_id, call_id, filename)
    try:
        uploaded_uri = await asyncio.to_thread(
            _upload_bytes_sync,
            org_id,
            call_id,
            filename,
            data,
            content_type,
        )
        logger.info("Uploaded {} to object storage bucket={}", uploaded_uri, _storage_bucket())
        return uploaded_uri
    except Exception as exc:
        logger.error(
            "Failed to upload {} to object storage bucket={} endpoint={}: {}",
            uri,
            _storage_bucket(),
            _storage_endpoint() or "aws",
            describe_storage_error(exc),
        )
        return None


def verify_sse_support_sync(client: Any) -> None:
    """Write, stat and delete a 1-byte probe object; raise if it is not encrypted."""
    bucket = _storage_bucket()
    key = f"_system/sse-probe/{socket.gethostname()}-{uuid.uuid4().hex}"
    client.put_object(Bucket=bucket, Key=key, Body=b"\0", ContentLength=1, **_sse_args())
    head = client.head_object(Bucket=bucket, Key=key)
    try:
        client.delete_object(Bucket=bucket, Key=key)
    except (ClientError, BotoCoreError) as exc:
        logger.warning(
            "Could not delete SSE probe object {}/{}: {}", bucket, key, describe_storage_error(exc)
        )
    if head.get("ServerSideEncryption") != "AES256":
        raise RuntimeError(
            "S3_ENCRYPTION=sse-s3 but object storage stored the probe "
            "without server-side encryption."
        )


async def verify_sse_support() -> None:
    """Fail fast if encryption is on but storage cannot honour it."""
    if sse_mode() == "none":
        return
    provider = storage_provider()
    if provider not in _SSE_PROVIDERS:
        raise RuntimeError(
            f"S3_ENCRYPTION=sse-s3 is not supported for STORAGE_PROVIDER={provider!r}; "
            "use s3, minio or rustfs, or set S3_ENCRYPTION=none."
        )
    for attempt in range(1, _SSE_PROBE_ATTEMPTS + 1):
        try:
            await asyncio.to_thread(verify_sse_support_sync, _s3_probe_client())
            logger.info("Object storage SSE probe passed")
            return
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "NotImplemented":
                raise RuntimeError(
                    "S3_ENCRYPTION=sse-s3 but object storage has no KMS "
                    "configured. For bundled MinIO set MINIO_KMS_SECRET_KEY; for "
                    "RustFS set RUSTFS_SSE_S3_MASTER_KEY (see security-hardening guide)."
                ) from exc
            raise RuntimeError(
                "S3_ENCRYPTION=sse-s3 but object storage rejected the "
                f"encrypted probe: {describe_storage_error(exc)}"
            ) from exc
        except (BotoCoreError, OSError) as exc:
            if attempt == _SSE_PROBE_ATTEMPTS:
                raise RuntimeError(
                    "S3_ENCRYPTION=sse-s3 but object storage at "
                    f"{_storage_endpoint() or 'AWS S3'} is unreachable; cannot verify encryption."
                ) from exc
            delay = 2**attempt
            logger.warning(
                "SSE probe attempt {}/{} failed ({}); retrying in {}s",
                attempt,
                _SSE_PROBE_ATTEMPTS,
                exc,
                delay,
            )
            await asyncio.sleep(delay)
