"""Object storage SSE configuration, upload and startup-probe tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from fastapi.testclient import TestClient

from apps.runtime.services.storage import object_storage as storage

_MODULE = "apps.runtime.services.storage.object_storage"


@pytest.fixture(autouse=True)
def _no_sleep():
    with patch(f"{_MODULE}.asyncio.sleep", new_callable=AsyncMock) as sleep:
        yield sleep


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("S3_ENCRYPTION", "MINIO_ENCRYPTION", "S3_BUCKET", "S3_ENDPOINT", "MINIO_BUCKET", "MINIO_ENDPOINT"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def sse_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_PROVIDER", "minio")
    monkeypatch.setenv("S3_ENCRYPTION", "sse-s3")


def _s3_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "boom"}}, "PutObject")


def _probe_client(encryption: str | None = "AES256") -> MagicMock:
    client = MagicMock()
    client.head_object.return_value = {} if encryption is None else {"ServerSideEncryption": encryption}
    return client


@pytest.mark.parametrize("value", [None, "", "none", "NONE", " none "])
def test_sse_disabled(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    monkeypatch.delenv("MINIO_ENCRYPTION", raising=False)
    if value is not None:
        monkeypatch.setenv("S3_ENCRYPTION", value)
    assert storage._sse_args() == {}


@pytest.mark.parametrize("value", ["sse-s3", "SSE-S3"])
def test_sse_enabled(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("S3_ENCRYPTION", value)
    assert storage._sse_args() == {"ServerSideEncryption": "AES256"}


def test_sse_falls_back_to_minio_encryption(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINIO_ENCRYPTION", "sse-s3")
    assert storage.sse_mode() == "sse-s3"


@pytest.mark.parametrize("value", ["aes", "sse-kms"])
def test_sse_invalid_value(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("S3_ENCRYPTION", value)
    with pytest.raises(ValueError, match="expected one of") as exc:
        storage.sse_mode()
    assert "not a boolean" not in str(exc.value)


@pytest.mark.parametrize("value", ["true", "1"])
def test_sse_boolean_value_hint(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("S3_ENCRYPTION", value)
    with pytest.raises(ValueError, match="not a boolean"):
        storage.sse_mode()


@pytest.mark.parametrize(
    ("mode", "expected"), [("none", None), ("sse-s3", "AES256")]
)
def test_upload_passes_sse(
    monkeypatch: pytest.MonkeyPatch, mode: str, expected: str | None
) -> None:
    monkeypatch.setenv("S3_ENCRYPTION", mode)
    monkeypatch.setenv("S3_BUCKET", "voicera-local-dev")
    client = MagicMock()
    with patch(f"{_MODULE}._s3_client", return_value=client):
        uri = storage._upload_bytes_sync("org", "call", "a.wav", b"x", "audio/wav")
    assert uri == "s3://voicera-local-dev/org/call/a.wav"
    kwargs = client.put_object.call_args.kwargs
    assert (kwargs["Bucket"], kwargs["Key"]) == ("voicera-local-dev", "org/call/a.wav")
    assert kwargs.get("ServerSideEncryption") == expected


def test_object_uri_falls_back_to_minio_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINIO_BUCKET", "voicera-calls")
    assert storage.object_uri("org", "call", "t.txt") == "s3://voicera-calls/org/call/t.txt"


@pytest.mark.asyncio
async def test_upload_failure_logs_the_storage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    client = MagicMock()
    client.put_object.side_effect = ClientError(
        {
            "Error": {"Code": "NoSuchBucket", "Message": "The specified bucket does not exist"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        },
        "PutObject",
    )
    with (
        patch(f"{_MODULE}._s3_client", return_value=client),
        patch(f"{_MODULE}.logger") as logger,
    ):
        assert await storage.upload_bytes("org", "call", "a.wav", b"x", "audio/wav") is None
    message = logger.error.call_args.args[-1]
    assert message == "NoSuchBucket: The specified bucket does not exist (HTTP 404)"


def test_client_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_ENDPOINT", "object-storage:9000")
    monkeypatch.setenv("S3_SECRET_KEY", "test")
    client = storage._build_s3_client()
    config = client.meta.config
    assert client.meta.endpoint_url == "http://object-storage:9000"
    assert config.s3["addressing_style"] == "path"
    assert config.retries == {"mode": "adaptive", "total_max_attempts": 5}
    assert config.request_checksum_calculation == "when_required"
    assert config.response_checksum_validation == "when_required"


def test_probe_client_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_SECRET_KEY", "test")
    config = storage._s3_probe_client().meta.config
    assert config.connect_timeout == 5
    assert config.read_timeout == 10
    assert config.retries["total_max_attempts"] == 1


@pytest.mark.asyncio
async def test_probe_noop_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MINIO_ENCRYPTION", raising=False)
    with patch(f"{_MODULE}._s3_probe_client") as factory:
        await storage.verify_sse_support()
    factory.assert_not_called()


@pytest.mark.asyncio
async def test_probe_happy_path(sse_on: None) -> None:
    client = _probe_client()
    with patch(f"{_MODULE}._s3_probe_client", return_value=client):
        await storage.verify_sse_support()
    put = client.put_object.call_args.kwargs
    assert put["Key"].startswith("_system/sse-probe/")
    assert put["ServerSideEncryption"] == "AES256"
    client.head_object.assert_called_once()
    client.delete_object.assert_called_once_with(Bucket=put["Bucket"], Key=put["Key"])


@pytest.mark.asyncio
async def test_probe_no_kms_not_retried(sse_on: None) -> None:
    client = _probe_client()
    client.put_object.side_effect = _s3_error("NotImplemented")
    with (
        patch(f"{_MODULE}._s3_probe_client", return_value=client),
        pytest.raises(RuntimeError, match="MINIO_KMS_SECRET_KEY"),
    ):
        await storage.verify_sse_support()
    assert client.put_object.call_count == 1


@pytest.mark.asyncio
async def test_probe_other_s3_error_not_retried(sse_on: None) -> None:
    client = _probe_client()
    client.put_object.side_effect = _s3_error("AccessDenied")
    with (
        patch(f"{_MODULE}._s3_probe_client", return_value=client),
        pytest.raises(RuntimeError, match="AccessDenied"),
    ):
        await storage.verify_sse_support()
    assert client.put_object.call_count == 1


@pytest.mark.asyncio
async def test_probe_unreachable_retries_then_fails(
    sse_on: None, _no_sleep: AsyncMock
) -> None:
    client = _probe_client()
    client.put_object.side_effect = EndpointConnectionError(endpoint_url="http://x:9000")
    with (
        patch(f"{_MODULE}._s3_probe_client", return_value=client),
        pytest.raises(RuntimeError, match="unreachable"),
    ):
        await storage.verify_sse_support()
    assert client.put_object.call_count == 3
    assert [c.args[0] for c in _no_sleep.await_args_list] == [2, 4]


@pytest.mark.asyncio
async def test_probe_recovers_after_connection_error(sse_on: None) -> None:
    client = _probe_client()
    client.put_object.side_effect = [ConnectionRefusedError(), None]
    with patch(f"{_MODULE}._s3_probe_client", return_value=client):
        await storage.verify_sse_support()
    assert client.put_object.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("encryption", [None, "aws:kms"])
async def test_probe_rejects_unencrypted_object(
    sse_on: None, encryption: str | None
) -> None:
    client = _probe_client(encryption)
    with (
        patch(f"{_MODULE}._s3_probe_client", return_value=client),
        pytest.raises(RuntimeError, match="without server-side encryption"),
    ):
        await storage.verify_sse_support()
    client.delete_object.assert_called_once()


@pytest.mark.asyncio
async def test_probe_cleanup_failure_is_not_fatal(sse_on: None) -> None:
    client = _probe_client()
    client.delete_object.side_effect = _s3_error("AccessDenied")
    with (
        patch(f"{_MODULE}._s3_probe_client", return_value=client),
        patch(f"{_MODULE}.logger") as logger,
    ):
        await storage.verify_sse_support()
    logger.warning.assert_called_once()


def test_app_startup_fails_when_probe_fails(sse_on: None) -> None:
    from apps.runtime.app import app

    probe = AsyncMock(side_effect=RuntimeError("no kms"))
    with (
        patch("apps.runtime.app.verify_sse_support", probe),
        pytest.raises(RuntimeError, match="no kms"),
        TestClient(app),
    ):
        pass


def test_app_startup_rejects_invalid_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.runtime.app import app

    monkeypatch.setenv("S3_ENCRYPTION", "bogus")
    with (
        pytest.raises(ValueError, match="Invalid S3_ENCRYPTION/MINIO_ENCRYPTION"),
        TestClient(app),
    ):
        pass


def test_app_starts_without_sse(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.runtime.app import app

    monkeypatch.delenv("MINIO_ENCRYPTION", raising=False)
    with patch(f"{_MODULE}._s3_probe_client") as factory, TestClient(app):
        pass
    factory.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["seaweedfs", "ceph"])
async def test_probe_rejects_unsupported_provider(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setenv("STORAGE_PROVIDER", provider)
    monkeypatch.setenv("S3_ENCRYPTION", "sse-s3")
    with pytest.raises(RuntimeError, match="not supported"):
        await storage.verify_sse_support()


@pytest.mark.asyncio
async def test_probe_allows_external_s3(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_PROVIDER", "s3")
    monkeypatch.setenv("S3_ENCRYPTION", "sse-s3")
    client = _probe_client()
    with patch(f"{_MODULE}._s3_probe_client", return_value=client):
        await storage.verify_sse_support()
    client.put_object.assert_called_once()
