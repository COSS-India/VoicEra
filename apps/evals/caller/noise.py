"""Manifest and loader for the field-noise library.

Every clip must record its source and licence; a clip with no source or licence
is refused (PRD S4-R2).
"""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field, TypeAdapter, ValidationError

from apps.evals.common.config import _UniqueKeyLoader
from apps.evals.contracts import ContractModel

MANIFEST = Path(__file__).resolve().parents[1] / "assets" / "manifest.yaml"

NonBlankStr = Annotated[str, Field(min_length=1, pattern=r"\S")]


class NoiseSource(ContractModel):
    """Where a noise clip came from."""

    origin: NonBlankStr
    recorded_by: NonBlankStr
    recorded_on: date | None = None


class NoiseLicence(ContractModel):
    """Licence under which a noise clip may be used."""

    name: NonBlankStr
    reference: NonBlankStr


class NoiseFile(ContractModel):
    """One entry in the noise manifest; requires source and licence (PRD S4-R2)."""

    file: Annotated[str, Field(pattern=r"^noise/[a-z0-9][a-z0-9-]*\.wav$")]
    kind: Literal["field_noise"]
    url: Annotated[str, Field(pattern=r"^https://\S")]
    source: NoiseSource
    licence: NoiseLicence
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


_MANIFEST_ADAPTER: TypeAdapter[list[NoiseFile]] = TypeAdapter(
    Annotated[list[NoiseFile], Field(min_length=1)]
)


def sha256_bytes(data: bytes) -> str:
    """Return the lower-case SHA-256 hex digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def read_manifest(manifest: Path = MANIFEST) -> list[NoiseFile]:
    """Read and validate the noise manifest without touching audio files.

    A clip with no source or licence is refused (PRD S4-R2).
    """
    raw = manifest.read_bytes()
    try:
        entries = _MANIFEST_ADAPTER.validate_python(
            yaml.load(raw, Loader=_UniqueKeyLoader)
        )
    except (yaml.YAMLError, ValidationError) as exc:
        raise ValueError(f"{manifest.name}: {exc}") from exc

    seen: set[str] = set()
    for entry in entries:
        if entry.file in seen:
            raise ValueError(f"{manifest.name}: duplicate file {entry.file!r}")
        seen.add(entry.file)
    return entries


def load_noise(manifest: Path = MANIFEST) -> list[NoiseFile]:
    """Read the manifest and verify every listed audio file on disk.

    A clip with no source or licence is refused (PRD S4-R2).
    """
    entries = read_manifest(manifest)
    root = manifest.parent
    for entry in entries:
        path = root / entry.file
        if not path.is_file():
            raise ValueError(
                f"{manifest.name}: missing {entry.file}; run `make evals-noise`"
            )
        if sha256_bytes(path.read_bytes()) != entry.sha256:
            raise ValueError(f"{manifest.name}: checksum mismatch for {entry.file}")
    return entries
