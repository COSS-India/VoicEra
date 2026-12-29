"""Shared S3-compatible object storage helpers (boto3)."""

from apps.storage.client import (
    DEFAULT_BUCKET,
    DEFAULT_REGION,
    STORAGE_ERRORS,
    build_client,
    describe_storage_error,
    endpoint_url,
    env,
    env_bool,
    error_code,
    is_not_found,
    storage_bucket,
    storage_provider,
)
from apps.storage.sse import sse_mode, sse_put_args, supports_sse
from apps.storage.urls import parse_object_url

__all__ = [
    "DEFAULT_BUCKET",
    "DEFAULT_REGION",
    "STORAGE_ERRORS",
    "build_client",
    "describe_storage_error",
    "endpoint_url",
    "env",
    "env_bool",
    "error_code",
    "is_not_found",
    "parse_object_url",
    "sse_mode",
    "sse_put_args",
    "storage_bucket",
    "storage_provider",
    "supports_sse",
]
