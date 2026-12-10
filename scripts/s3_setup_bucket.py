#!/usr/bin/env python3
"""Create and verify Voicera's S3 buckets.

Reads the same ``S3_*`` settings as the API (``MINIO_*`` as fallback), from the
environment or the repo's ``.env``. For each bucket: create it if missing,
then write, read back, and delete a probe object. Applies the 7-day expiry rule
to the TTS preview bucket. Exits non-zero if any step fails.

    python3 scripts/s3_setup_bucket.py                 # S3_BUCKET + TTS_PREVIEW_BUCKET
    python3 scripts/s3_setup_bucket.py --verify-only   # never create
    make s3-setup-bucket ARGS="--bucket my-prod-bucket"

Needs boto3 (``pip install boto3``); ``make s3-setup-bucket`` runs it inside the
API image instead, on the Compose network.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for candidate in (ROOT / "apps" / "api", Path("/app")):
    if (candidate / "app" / "storage" / "object_storage.py").is_file():
        sys.path.insert(0, str(candidate))
        break

from botocore.exceptions import BotoCoreError, ClientError  # noqa: E402

from app.storage.object_storage import (  # noqa: E402
    DEFAULT_REGION,
    build_client,
    describe_storage_error,
    endpoint_url,
    error_code,
    storage_bucket,
)


def load_env_file(path: Path) -> None:
    """Set variables from a dotenv file without overriding the environment."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def ensure_bucket(client, bucket: str, *, create: bool) -> bool:
    try:
        client.head_bucket(Bucket=bucket)
        print(f"  bucket exists: {bucket}")
        return True
    except ClientError as exc:
        code = error_code(exc)
        if code not in {"404", "NoSuchBucket", "NotFound"}:
            print(f"  ERROR: cannot access bucket {bucket}: {describe_storage_error(exc)}")
            return False
    if not create:
        print(f"  ERROR: bucket {bucket} does not exist (--verify-only)")
        return False
    region = (
        os.getenv("S3_REGION")
        or os.getenv("AWS_REGION")
        or os.getenv("AWS_DEFAULT_REGION")
        or DEFAULT_REGION
    )
    params: dict = {"Bucket": bucket}
    if endpoint_url() is None and region != "us-east-1":
        params["CreateBucketConfiguration"] = {"LocationConstraint": region}
    try:
        client.create_bucket(**params)
    except ClientError as exc:
        if error_code(exc) not in {"BucketAlreadyOwnedByYou"}:
            print(f"  ERROR: could not create bucket {bucket}: {describe_storage_error(exc)}")
            return False
    print(f"  created bucket: {bucket}")
    return True


def verify_bucket(client, bucket: str, *, sse: bool) -> bool:
    key = f"_system/setup-probe/{uuid.uuid4().hex}"
    body = b"voicera-s3-setup-probe"
    extra = {"ServerSideEncryption": "AES256"} if sse else {}
    try:
        client.put_object(Bucket=bucket, Key=key, Body=body, ContentLength=len(body), **extra)
        head = client.head_object(Bucket=bucket, Key=key)
        data = client.get_object(Bucket=bucket, Key=key)["Body"].read()
    except (ClientError, BotoCoreError) as exc:
        print(f"  ERROR: read/write probe failed on {bucket}: {describe_storage_error(exc)}")
        return False
    finally:
        try:
            client.delete_object(Bucket=bucket, Key=key)
        except (ClientError, BotoCoreError) as exc:
            print(f"  WARNING: could not delete probe {bucket}/{key}: {describe_storage_error(exc)}")
    if data != body:
        print(f"  ERROR: probe object read back from {bucket} did not match what was written")
        return False
    if sse and head.get("ServerSideEncryption") != "AES256":
        print(f"  ERROR: S3_ENCRYPTION=sse-s3 but {bucket} stored the probe unencrypted")
        return False
    print(f"  read/write/delete OK: {bucket}" + (" (SSE-S3)" if sse else ""))
    return True


def apply_expiry(client, bucket: str, days: int) -> None:
    rule = {"ID": "tts-preview-7d", "Status": "Enabled", "Filter": {}, "Expiration": {"Days": days}}
    try:
        client.put_bucket_lifecycle_configuration(
            Bucket=bucket, LifecycleConfiguration={"Rules": [rule]}
        )
        print(f"  lifecycle: objects in {bucket} expire after {days} days")
    except (ClientError, BotoCoreError) as exc:
        print(f"  WARNING: could not set lifecycle on {bucket}: {describe_storage_error(exc)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env-file", default=str(ROOT / ".env"), help="dotenv file to read")
    parser.add_argument("--bucket", help="main bucket (default: S3_BUCKET)")
    parser.add_argument("--tts-bucket", help="TTS preview bucket (default: TTS_PREVIEW_BUCKET)")
    parser.add_argument("--no-tts", action="store_true", help="skip the TTS preview bucket")
    parser.add_argument("--verify-only", action="store_true", help="fail instead of creating")
    parser.add_argument(
        "--tts-expiry-days", type=int, default=7, help="TTS preview expiry; 0 leaves it unset"
    )
    args = parser.parse_args()

    load_env_file(Path(args.env_file))
    buckets = [args.bucket or storage_bucket()]
    if not args.no_tts:
        buckets.append(args.tts_bucket or os.getenv("TTS_PREVIEW_BUCKET") or "voicera-tts-preview")
    sse = (os.getenv("S3_ENCRYPTION") or os.getenv("MINIO_ENCRYPTION") or "none").lower() == "sse-s3"

    client = build_client(connect_timeout=5, read_timeout=30, max_attempts=3)
    print(f"S3 endpoint: {endpoint_url() or 'AWS S3'}")
    ok = True
    for index, bucket in enumerate(buckets):
        print(f"{bucket}:")
        if not ensure_bucket(client, bucket, create=not args.verify_only):
            ok = False
            continue
        ok = verify_bucket(client, bucket, sse=sse) and ok
        if index == 1 and args.tts_expiry_days > 0:
            apply_expiry(client, bucket, args.tts_expiry_days)
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
