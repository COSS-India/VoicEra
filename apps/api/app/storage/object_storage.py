"""S3 object storage client (boto3) for AWS S3 and S3-compatible stores.

Configuration comes from ``S3_*`` environment variables, falling back to the
older ``MINIO_*`` names so existing deployments keep working:

- ``S3_ENDPOINT`` (``MINIO_ENDPOINT``): ``host:port`` or a full URL. Empty means
  AWS S3 itself.
- ``S3_ACCESS_KEY`` / ``S3_SECRET_KEY`` (``MINIO_ACCESS_KEY`` / ``MINIO_SECRET_KEY``):
  static credentials. Both empty means the default AWS credential chain.
- ``S3_SECURE`` (``MINIO_SECURE``): scheme for a bare ``host:port`` endpoint.
- ``S3_REGION``: signing region (default ``us-east-1``).
- ``S3_BUCKET`` (``MINIO_BUCKET``): default bucket.
- ``S3_LEGACY_KEY_PREFIX``: where legacy ``minio://`` objects now live (see
  :meth:`ObjectStorage.parse_object_url`).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

DEFAULT_BUCKET = "voicera-local-dev"
DEFAULT_REGION = "us-east-1"

STORAGE_ERRORS: tuple[type[Exception], ...] = (ClientError, BotoCoreError)
_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NoSuchObject", "NotFound", "404"})
_MISSING_ON_DELETE_CODES = _NOT_FOUND_CODES | {"NoSuchBucket"}


def _env(*keys: str, default: str = "") -> str:
    """Return the first non-empty env value among ``keys``, else ``default``."""
    for key in keys:
        value = os.getenv(key)
        if value is not None and value != "":
            return value
    return default


def _env_bool(*keys: str, default: bool = False) -> bool:
    raw = _env(*keys, default="")
    if not raw:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def storage_bucket() -> str:
    return _env("S3_BUCKET", "MINIO_BUCKET", default=DEFAULT_BUCKET)


def endpoint_url() -> str | None:
    """``S3_ENDPOINT`` as a URL, or ``None`` for AWS S3."""
    endpoint = _env("S3_ENDPOINT", "MINIO_ENDPOINT").strip()
    if not endpoint:
        return None
    if "://" in endpoint:
        return endpoint
    scheme = "https" if _env_bool("S3_SECURE", "MINIO_SECURE") else "http"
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
    access_key = _env("S3_ACCESS_KEY", "MINIO_ACCESS_KEY")
    secret_key = _env("S3_SECRET_KEY", "MINIO_SECRET_KEY")
    credentials: dict[str, str] = {}
    if access_key or secret_key:
        credentials = {"aws_access_key_id": access_key, "aws_secret_access_key": secret_key}
    return boto3.session.Session().client(
        "s3",
        endpoint_url=endpoint_url(),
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


def error_code(exc: BaseException) -> str:
    """S3 error code of a ``ClientError`` (``NoSuchKey``, ``AccessDenied``...), else ``""``."""
    if isinstance(exc, ClientError):
        return str(exc.response.get("Error", {}).get("Code") or "")
    return ""


def is_not_found(exc: BaseException) -> bool:
    return error_code(exc) in _NOT_FOUND_CODES


def describe_storage_error(exc: BaseException) -> str:
    """One-line description of a storage failure for logs and stored errors.

    S3 errors carry the code, message and HTTP status; transport errors carry
    their own message. Never includes object contents.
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


@dataclass
class StoredObject:
    """An open GET response; close it when done."""

    body: Any
    content_length: int | None
    content_type: str | None

    def read(self, amt: int | None = None) -> bytes:
        return self.body.read(amt)

    def iter_chunks(self, chunk_size: int = 32 * 1024) -> Iterator[bytes]:
        yield from self.body.iter_chunks(chunk_size)

    def close(self) -> None:
        self.body.close()


class ObjectStorage:
    """Thin sync + async wrapper around a boto3 S3 client."""

    def __init__(
        self,
        *,
        connect_timeout: float = 10,
        read_timeout: float = 60,
        max_attempts: int = 5,
    ) -> None:
        self.client = build_client(
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            max_attempts=max_attempts,
        )
        self.default_bucket = storage_bucket()

    def open_object(self, bucket_name: str, object_name: str) -> StoredObject:
        response = self.client.get_object(Bucket=bucket_name, Key=object_name)
        return StoredObject(
            body=response["Body"],
            content_length=response.get("ContentLength"),
            content_type=response.get("ContentType"),
        )

    def read_object(self, bucket_name: str, object_name: str) -> bytes:
        obj = self.open_object(bucket_name, object_name)
        try:
            return obj.read()
        finally:
            obj.close()

    async def get_object_bytes(self, object_key: str, bucket_name: str | None = None) -> bytes:
        """Return the whole object's bytes, reading it off the event loop."""
        bucket = bucket_name or self.default_bucket
        return await asyncio.to_thread(self.read_object, bucket, object_key)

    def put_object(
        self,
        object_key: str,
        data: bytes,
        *,
        bucket_name: str | None = None,
        content_type: str = "application/octet-stream",
    ) -> None:
        self.client.put_object(
            Bucket=bucket_name or self.default_bucket,
            Key=object_key,
            Body=data,
            ContentLength=len(data),
            ContentType=content_type,
        )

    async def put_object_bytes(
        self,
        object_key: str,
        data: bytes,
        *,
        bucket_name: str | None = None,
        content_type: str = "text/csv",
    ) -> None:
        await asyncio.to_thread(
            self.put_object,
            object_key,
            data,
            bucket_name=bucket_name,
            content_type=content_type,
        )

    def presigned_put_url(
        self,
        object_key: str,
        *,
        bucket_name: str | None = None,
        expiration_seconds: int = 1800,
    ) -> str:
        return self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": bucket_name or self.default_bucket, "Key": object_key},
            ExpiresIn=expiration_seconds,
        )

    def presigned_get_url(
        self,
        object_key: str,
        *,
        bucket_name: str | None = None,
        expiration_seconds: int = 3600,
    ) -> str:
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket_name or self.default_bucket, "Key": object_key},
            ExpiresIn=expiration_seconds,
        )

    def object_exists(self, bucket_name: str, object_name: str) -> bool:
        try:
            self.client.head_object(Bucket=bucket_name, Key=object_name)
            return True
        except ClientError as exc:
            if is_not_found(exc):
                return False
            raise

    def remove_object(
        self,
        object_key: str,
        *,
        bucket_name: str | None = None,
    ) -> None:
        """Delete one object. Missing keys are ignored (idempotent)."""
        try:
            self.client.delete_object(Bucket=bucket_name or self.default_bucket, Key=object_key)
        except ClientError as exc:
            if error_code(exc) in _MISSING_ON_DELETE_CODES:
                return
            raise

    @staticmethod
    def parse_object_url(url: str) -> tuple[str, str] | None:
        """Parse an artifact URL into ``(bucket, key)``.

        ``s3://bucket/key`` is used as is. Legacy ``minio://bucket/key`` links
        also resolve: as is by default (the objects are still in that bucket),
        or, when ``S3_LEGACY_KEY_PREFIX`` is set because the MinIO objects were
        copied into ``S3_BUCKET``, to ``(S3_BUCKET, S3_LEGACY_KEY_PREFIX + key)``.
        """
        if not url:
            return None
        if url.startswith("s3://"):
            legacy = False
            path = url.removeprefix("s3://")
        elif url.startswith("minio://"):
            legacy = True
            path = url.removeprefix("minio://")
        else:
            return None
        parts = path.split("/", 1)
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return None
        bucket, key = parts
        legacy_prefix = _env("S3_LEGACY_KEY_PREFIX")
        if legacy and legacy_prefix:
            return storage_bucket(), f"{legacy_prefix}{key}"
        return bucket, key
