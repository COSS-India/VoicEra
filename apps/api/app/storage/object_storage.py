"""API object-storage wrapper around shared ``apps.storage`` (boto3)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import ClientError

from apps.storage import (
    STORAGE_ERRORS,
    build_client,
    describe_storage_error,
    endpoint_url,
    error_code,
    is_not_found,
    parse_object_url,
    storage_bucket,
)
from apps.storage.client import MISSING_ON_DELETE_CODES

# Re-export shared helpers so existing `from app.storage.object_storage import …`
# and `object_storage.storage_bucket()` call sites keep working.
__all__ = [
    "STORAGE_ERRORS",
    "ObjectStorage",
    "StoredObject",
    "build_client",
    "describe_storage_error",
    "endpoint_url",
    "error_code",
    "is_not_found",
    "parse_object_url",
    "storage_bucket",
]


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

    async def get_object_bytes(
        self, object_key: str, bucket_name: str | None = None
    ) -> bytes:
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
            Params={
                "Bucket": bucket_name or self.default_bucket,
                "Key": object_key,
            },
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
            Params={
                "Bucket": bucket_name or self.default_bucket,
                "Key": object_key,
            },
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
            self.client.delete_object(
                Bucket=bucket_name or self.default_bucket, Key=object_key
            )
        except ClientError as exc:
            if error_code(exc) in MISSING_ON_DELETE_CODES:
                return
            raise

    @staticmethod
    def parse_object_url(url: str) -> tuple[str, str] | None:
        return parse_object_url(url)
