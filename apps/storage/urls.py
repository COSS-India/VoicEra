"""Parse ``s3://`` and legacy ``minio://`` artifact URLs."""

from __future__ import annotations

from apps.storage.client import env, storage_bucket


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
    legacy_prefix = env("S3_LEGACY_KEY_PREFIX")
    if legacy and legacy_prefix:
        return storage_bucket(), f"{legacy_prefix}{key}"
    return bucket, key
