"""Runtime uploads for per-call transcripts and recordings.

Uses shared ``apps.storage`` for the boto3 client. SSE probe logic stays here.
"""

from __future__ import annotations

import asyncio
import socket
import uuid
from functools import lru_cache
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from loguru import logger

from apps.storage import (
    build_client,
    describe_storage_error,
    endpoint_url,
    sse_mode,
    sse_put_args,
    storage_bucket,
    storage_provider,
    supports_sse,
)

# Public aliases kept for tests and call sites that imported from this module.
_sse_args = sse_put_args
_build_s3_client = build_client

_SSE_PROBE_ATTEMPTS = 3


def _safe_segment(value: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in value) or "unknown"


def object_key(org_id: str, call_id: str, filename: str) -> str:
    return f"{_safe_segment(org_id)}/{_safe_segment(call_id)}/{filename}"


def object_uri(org_id: str, call_id: str, filename: str) -> str:
    """Return the ``s3://bucket/key`` URI stored on the CallLog for a call artifact."""
    return f"s3://{storage_bucket()}/{object_key(org_id, call_id, filename)}"


@lru_cache
def _s3_client() -> Any:
    return build_client()


def _s3_probe_client() -> Any:
    """Client with short timeouts and no retries, so a startup probe cannot hang."""
    return build_client(connect_timeout=5, read_timeout=10, max_attempts=1)


def _upload_bytes_sync(
    org_id: str,
    call_id: str,
    filename: str,
    data: bytes,
    content_type: str,
) -> str:
    _s3_client().put_object(
        Bucket=storage_bucket(),
        Key=object_key(org_id, call_id, filename),
        Body=data,
        ContentLength=len(data),
        ContentType=content_type,
        **sse_put_args(),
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
        logger.info(
            "Uploaded {} to object storage bucket={}",
            uploaded_uri,
            storage_bucket(),
        )
        return uploaded_uri
    except Exception as exc:
        logger.error(
            "Failed to upload {} to object storage bucket={} endpoint={}: {}",
            uri,
            storage_bucket(),
            endpoint_url() or "aws",
            describe_storage_error(exc),
        )
        return None


def verify_sse_support_sync(client: Any) -> None:
    """Write, stat and delete a 1-byte probe object; raise if it is not encrypted."""
    bucket = storage_bucket()
    key = f"_system/sse-probe/{socket.gethostname()}-{uuid.uuid4().hex}"
    client.put_object(
        Bucket=bucket, Key=key, Body=b"\0", ContentLength=1, **sse_put_args()
    )
    head = client.head_object(Bucket=bucket, Key=key)
    try:
        client.delete_object(Bucket=bucket, Key=key)
    except (ClientError, BotoCoreError) as exc:
        logger.warning(
            "Could not delete SSE probe object {}/{}: {}",
            bucket,
            key,
            describe_storage_error(exc),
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
    if not supports_sse(provider):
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
                    f"{endpoint_url() or 'AWS S3'} is unreachable; cannot verify encryption."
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
