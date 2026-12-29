"""boto3 S3 client builder and error helpers.

Configuration comes from ``S3_*`` environment variables, falling back to the
older ``MINIO_*`` names so existing deployments keep working.
"""

from __future__ import annotations

import os
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

DEFAULT_BUCKET = "voicera-local-dev"
DEFAULT_REGION = "us-east-1"

STORAGE_ERRORS: tuple[type[Exception], ...] = (ClientError, BotoCoreError)
_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NoSuchObject", "NotFound", "404"})
MISSING_ON_DELETE_CODES = _NOT_FOUND_CODES | {"NoSuchBucket"}


def env(*keys: str, default: str = "") -> str:
    """Return the first non-empty env value among ``keys``, else ``default``."""
    for key in keys:
        value = os.getenv(key)
        if value is not None and value != "":
            return value
    return default


def env_bool(*keys: str, default: bool = False) -> bool:
    raw = env(*keys, default="").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def storage_bucket() -> str:
    return env("S3_BUCKET", "MINIO_BUCKET", default=DEFAULT_BUCKET)


def storage_provider() -> str:
    """Return the configured ``STORAGE_PROVIDER`` (default ``minio``)."""
    return (env("STORAGE_PROVIDER", default="minio") or "minio").strip().lower()


def endpoint_url() -> str | None:
    """``S3_ENDPOINT`` as a URL, or ``None`` for AWS S3."""
    endpoint = env("S3_ENDPOINT", "MINIO_ENDPOINT").strip()
    if not endpoint:
        return None
    if "://" in endpoint:
        return endpoint
    scheme = "https" if env_bool("S3_SECURE", "MINIO_SECURE") else "http"
    return f"{scheme}://{endpoint}"


def build_client(
    *,
    connect_timeout: float = 10,
    read_timeout: float = 60,
    max_attempts: int = 5,
) -> Any:
    """boto3 S3 client: path-style addressing, adaptive retries, and checksums
    only when an operation requires them (S3-compatible stores reject the
    newer default CRC headers)."""
    access_key = env("S3_ACCESS_KEY", "MINIO_ACCESS_KEY")
    secret_key = env("S3_SECRET_KEY", "MINIO_SECRET_KEY")
    credentials: dict[str, str] = {}
    if access_key or secret_key:
        credentials = {
            "aws_access_key_id": access_key,
            "aws_secret_access_key": secret_key,
        }
    return boto3.session.Session().client(
        "s3",
        endpoint_url=endpoint_url(),
        region_name=env(
            "S3_REGION", "AWS_REGION", "AWS_DEFAULT_REGION", default=DEFAULT_REGION
        ),
        verify=env("S3_CA_BUNDLE", "SSL_CERT_FILE") or None,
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


def error_code(exc: BaseException) -> str:
    """S3 error code of a ``ClientError``, else ``""``."""
    if isinstance(exc, ClientError):
        return str(exc.response.get("Error", {}).get("Code") or "")
    return ""


def is_not_found(exc: BaseException) -> bool:
    return error_code(exc) in _NOT_FOUND_CODES


def describe_storage_error(exc: BaseException) -> str:
    """One-line description of a storage failure for logs and stored errors.

    Never includes object contents.
    """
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
