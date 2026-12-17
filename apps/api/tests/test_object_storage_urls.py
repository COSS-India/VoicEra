"""Object storage client config, URI parsing and error description tests."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from app.storage import object_storage
from app.storage.object_storage import ObjectStorage, describe_storage_error, is_not_found

_S3_VARS = (
    "S3_ENDPOINT",
    "S3_ACCESS_KEY",
    "S3_SECRET_KEY",
    "S3_BUCKET",
    "S3_SECURE",
    "S3_REGION",
    "S3_LEGACY_KEY_PREFIX",
    "MINIO_ENDPOINT",
    "MINIO_ACCESS_KEY",
    "MINIO_SECRET_KEY",
    "MINIO_BUCKET",
    "MINIO_SECURE",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _S3_VARS:
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("minio://voicera-calls/org/call/a.txt", ("voicera-calls", "org/call/a.txt")),
        ("s3://voicera-local-dev/org/call/a.txt", ("voicera-local-dev", "org/call/a.txt")),
        ("s3://bucket/nested/key.wav", ("bucket", "nested/key.wav")),
        ("", None),
        ("https://example.com/x", None),
        ("minio://", None),
        ("minio://bucketonly", None),
        ("s3://", None),
    ],
)
def test_parse_object_url(url: str, expected: tuple[str, str] | None) -> None:
    assert ObjectStorage.parse_object_url(url) == expected


def test_legacy_minio_links_resolve_under_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_BUCKET", "voicera-prod")
    monkeypatch.setenv("S3_LEGACY_KEY_PREFIX", "legacy/voicera-calls/")

    assert ObjectStorage.parse_object_url("minio://voicera-calls/org/call/rec.wav") == (
        "voicera-prod",
        "legacy/voicera-calls/org/call/rec.wav",
    )
    # New links are never rewritten.
    assert ObjectStorage.parse_object_url("s3://voicera-prod/org/call/rec.wav") == (
        "voicera-prod",
        "org/call/rec.wav",
    )


def test_s3_vars_win_over_minio_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINIO_BUCKET", "old-bucket")
    monkeypatch.setenv("MINIO_ENDPOINT", "minio:9000")
    assert object_storage.storage_bucket() == "old-bucket"
    assert object_storage.endpoint_url() == "http://minio:9000"

    monkeypatch.setenv("S3_BUCKET", "new-bucket")
    monkeypatch.setenv("S3_ENDPOINT", "s3.example.com")
    monkeypatch.setenv("S3_SECURE", "true")
    assert object_storage.storage_bucket() == "new-bucket"
    assert object_storage.endpoint_url() == "https://s3.example.com"


def test_defaults_are_dev_bucket_and_aws() -> None:
    assert object_storage.storage_bucket() == "voicera-local-dev"
    assert object_storage.endpoint_url() is None


def test_client_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_ENDPOINT", "object-storage:9000")
    monkeypatch.setenv("S3_ACCESS_KEY", "key")
    monkeypatch.setenv("S3_SECRET_KEY", "secret")

    client = object_storage.build_client(max_attempts=3)

    config = client.meta.config
    assert client.meta.endpoint_url == "http://object-storage:9000"
    assert config.s3["addressing_style"] == "path"
    assert config.retries == {"mode": "adaptive", "total_max_attempts": 3}
    assert config.request_checksum_calculation == "when_required"
    assert config.response_checksum_validation == "when_required"


def test_presigned_url_is_path_style(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_ENDPOINT", "object-storage:9000")
    monkeypatch.setenv("S3_ACCESS_KEY", "key")
    monkeypatch.setenv("S3_SECRET_KEY", "secret")

    url = ObjectStorage().presigned_get_url("campaigns/a.csv", bucket_name="voicera-local-dev")

    assert url.startswith("http://object-storage:9000/voicera-local-dev/campaigns/a.csv?")


def test_describe_storage_error() -> None:
    denied = ClientError(
        {
            "Error": {"Code": "AccessDenied", "Message": "Access Denied"},
            "ResponseMetadata": {"HTTPStatusCode": 403},
        },
        "PutObject",
    )
    assert describe_storage_error(denied) == "AccessDenied: Access Denied (HTTP 403)"
    assert not is_not_found(denied)
    assert describe_storage_error(
        EndpointConnectionError(endpoint_url="http://object-storage:9000")
    ).startswith("EndpointConnectionError: Could not connect")
    assert is_not_found(ClientError({"Error": {"Code": "404"}}, "HeadObject"))
