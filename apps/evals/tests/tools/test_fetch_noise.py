"""Tests for the field-noise downloader."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from apps.evals.caller.noise import load_noise
from apps.evals.tools.fetch_noise import fetch

CLIP_A = b"RIFFclip-a"
CLIP_B = b"RIFFclip-b"


def make_entry(file: str, url: str, data: bytes) -> dict[str, Any]:
    return {
        "file": file,
        "kind": "field_noise",
        "url": url,
        "source": {"origin": "Test archive", "recorded_by": "someone"},
        "licence": {"name": "CC0 1.0", "reference": "https://creativecommons.org/publicdomain/zero/1.0/"},
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def write_manifest(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(yaml.safe_dump(entries, sort_keys=False), encoding="utf-8")
    return manifest


def make_client(responses: dict[str, httpx.Response]) -> tuple[httpx.Client, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return responses.get(str(request.url), httpx.Response(404))

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True), seen


def files_under(root: Path) -> set[Path]:
    return {p for p in root.rglob("*") if p.is_file()}


def test_fetch_downloads_follows_redirect_skips_valid_and_loads(tmp_path: Path) -> None:
    manifest = write_manifest(
        tmp_path,
        [
            make_entry("noise/a.wav", "https://example.com/a.wav", CLIP_A),
            make_entry("noise/b.wav", "https://example.com/b.wav", CLIP_B),
        ],
    )
    client, seen = make_client(
        {
            "https://example.com/a.wav": httpx.Response(200, content=CLIP_A),
            "https://example.com/b.wav": httpx.Response(302, headers={"Location": "https://cdn.example.com/b.wav"}),
            "https://cdn.example.com/b.wav": httpx.Response(200, content=CLIP_B),
        }
    )
    with client:
        assert fetch(manifest, client) == 2
        assert fetch(manifest, client) == 0
    assert seen == ["https://example.com/a.wav", "https://example.com/b.wav", "https://cdn.example.com/b.wav"]
    assert (tmp_path / "noise" / "a.wav").read_bytes() == CLIP_A
    assert (tmp_path / "noise" / "b.wav").read_bytes() == CLIP_B
    assert len(load_noise(manifest)) == 2


def test_replaces_existing_file_with_wrong_checksum(tmp_path: Path) -> None:
    manifest = write_manifest(tmp_path, [make_entry("noise/a.wav", "https://example.com/a.wav", CLIP_A)])
    target = tmp_path / "noise" / "a.wav"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"corrupt")
    client, seen = make_client({"https://example.com/a.wav": httpx.Response(200, content=CLIP_A)})
    with client:
        assert fetch(manifest, client) == 1
    assert seen == ["https://example.com/a.wav"] and target.read_bytes() == CLIP_A
    assert len(load_noise(manifest)) == 1


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500, content=CLIP_A), httpx.Response(200, content=b"wrong-bytes")],
    ids=["http_error", "wrong_checksum"],
)
def test_bad_download_leaves_no_final_or_temp_file(tmp_path: Path, response: httpx.Response) -> None:
    manifest = write_manifest(tmp_path, [make_entry("noise/a.wav", "https://example.com/a.wav", CLIP_A)])
    client, _ = make_client({"https://example.com/a.wav": response})
    with client, pytest.raises(ValueError, match="noise/a.wav"):
        fetch(manifest, client)
    assert files_under(tmp_path) == {manifest}


@pytest.mark.parametrize(
    "response",
    [httpx.Response(404, content=CLIP_A), httpx.Response(200, content=b"also-wrong")],
    ids=["http_error", "wrong_checksum"],
)
def test_bad_redownload_keeps_existing_file_untouched(tmp_path: Path, response: httpx.Response) -> None:
    manifest = write_manifest(tmp_path, [make_entry("noise/a.wav", "https://example.com/a.wav", CLIP_A)])
    target = tmp_path / "noise" / "a.wav"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old-corrupt")
    client, _ = make_client({"https://example.com/a.wav": response})
    with client, pytest.raises(ValueError, match="noise/a.wav"):
        fetch(manifest, client)
    assert target.read_bytes() == b"old-corrupt" and files_under(tmp_path) == {manifest, target}


def test_missing_licence_makes_no_request(tmp_path: Path) -> None:
    entry = make_entry("noise/a.wav", "https://example.com/a.wav", CLIP_A)
    del entry["licence"]
    manifest = write_manifest(tmp_path, [entry])
    client, seen = make_client({})
    with client, pytest.raises(ValueError):
        fetch(manifest, client)
    assert seen == []
