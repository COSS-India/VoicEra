"""Download and verify the field-noise audio files listed in the manifest."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx

from apps.evals.caller.noise import (
    MANIFEST,
    NoiseFile,
    load_noise,
    read_manifest,
    sha256_bytes,
)


def _download(entry: NoiseFile, client: httpx.Client) -> bytes:
    """Fetch and verify one noise clip, returning its raw bytes."""
    try:
        response = client.get(entry.url)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError(f"{entry.file}: download failed: {exc}") from exc

    data = response.content
    if sha256_bytes(data) != entry.sha256:
        raise ValueError(f"{entry.file}: checksum mismatch")
    return data


def fetch(manifest: Path, client: httpx.Client) -> int:
    """Download any missing or mismatched noise files and return the count fetched."""
    entries = read_manifest(manifest)
    root = manifest.parent
    downloaded = 0

    for entry in entries:
        target = root / entry.file
        if target.is_file() and sha256_bytes(target.read_bytes()) == entry.sha256:
            continue

        data = _download(entry, client)
        target.parent.mkdir(parents=True, exist_ok=True)
        # The final name appears only once the whole file is written;
        # a leftover .part is overwritten next time.
        part = target.with_suffix(".part")
        part.write_bytes(data)
        part.replace(target)
        downloaded += 1

    return downloaded


def main() -> int:
    """CLI entry point for fetching the noise library."""
    try:
        with httpx.Client(follow_redirects=True, timeout=60) as client:
            downloaded = fetch(MANIFEST, client)
        clips = load_noise()
    except (ValueError, httpx.HTTPError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(
        f"{len(clips)} clips ready ({downloaded} downloaded) in {MANIFEST.parent / 'noise'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
