"""Tests for the field-noise manifest reader and loader."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from apps.evals.caller.noise import MANIFEST, NoiseFile, load_noise, read_manifest

AUDIO = b"RIFFtest-wav-bytes"
LOADERS: list[Callable[[Path], list[NoiseFile]]] = [read_manifest, load_noise]


def make_entry(file: str = "noise/tractor-01.wav", data: bytes = AUDIO, **over: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "file": file,
        "kind": "field_noise",
        "url": "https://example.com/tractor.wav",
        "source": {"origin": "Test archive, clip 1", "recorded_by": "someone", "recorded_on": "2026-01-15"},
        "licence": {"name": "CC0 1.0", "reference": "https://creativecommons.org/publicdomain/zero/1.0/"},
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    entry.update(over)
    return entry


def write_lib(tmp_path: Path, entries: list[dict[str, Any]], audio: dict[str, bytes] | None = None) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(yaml.safe_dump(entries, sort_keys=False), encoding="utf-8")
    for rel, raw in (audio or {}).items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return manifest


def _mut(d: dict[str, Any], path: tuple[str, ...], val: Any = ...) -> dict[str, Any]:
    cur = d
    for k in path[:-1]:
        cur = cur[k]
    if val is ...:
        del cur[path[-1]]
    else:
        cur[path[-1]] = val
    return d


def test_read_manifest_order_without_audio(tmp_path: Path) -> None:
    manifest = write_lib(tmp_path, [make_entry("noise/b.wav", b"two"), make_entry("noise/a.wav", b"one")])
    assert [e.file for e in read_manifest(manifest)] == ["noise/b.wav", "noise/a.wav"]


def test_load_noise_keeps_source_and_licence(tmp_path: Path) -> None:
    manifest = write_lib(tmp_path, [make_entry()], {"noise/tractor-01.wav": AUDIO})
    loaded = load_noise(manifest)
    assert len(loaded) == 1
    e = loaded[0]
    assert e.source is not None and e.licence is not None
    assert (e.source.origin, e.source.recorded_by, e.source.recorded_on) == (
        "Test archive, clip 1", "someone", date(2026, 1, 15),
    )
    assert (e.licence.name, e.licence.reference) == (
        "CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/",
    )


def test_recorded_on_is_optional(tmp_path: Path) -> None:
    manifest = write_lib(tmp_path, [_mut(make_entry(), ("source", "recorded_on"))], {"noise/tractor-01.wav": AUDIO})
    for loader in LOADERS:
        loaded = loader(manifest)
        assert len(loaded) == 1 and loaded[0].source is not None and loaded[0].source.recorded_on is None


BAD_CASES: list[tuple[str, tuple[str, ...], Any]] = [
    ("source_missing", ("source",), ...),
    ("licence_missing", ("licence",), ...),
    ("source_null", ("source",), None),
    ("licence_null", ("licence",), None),
    *[
        (f"{s}_{f}_{t}", (s, f), v)
        for s, f in [("source", "origin"), ("source", "recorded_by"), ("licence", "name"), ("licence", "reference")]
        for t, v in [("missing", ...), ("empty", ""), ("spaces", "  ")]
    ],
    ("extra_key", ("extra",), "nope"),
    ("wrong_kind", ("kind",), "music"),
    ("sha_short", ("sha256",), "abcd"),
    ("sha_upper", ("sha256",), "A" * 64),
    ("sha_non_hex", ("sha256",), "g" * 64),
    ("url_http", ("url",), "http://example.com/tractor.wav"),
    ("file_parent", ("file",), "../x.wav"),
    ("file_abs", ("file",), "/etc/x.wav"),
    ("file_escape", ("file",), "noise/../x.wav"),
    ("file_other_dir", ("file",), "other/x.wav"),
    ("file_not_wav", ("file",), "noise/tractor-01.mp3"),
]


@pytest.mark.parametrize("loader", LOADERS, ids=["read_manifest", "load_noise"])
@pytest.mark.parametrize(("case", "path", "val"), BAD_CASES, ids=[c for c, _, _ in BAD_CASES])
def test_bad_entry_refused(
    tmp_path: Path, loader: Callable[[Path], list[NoiseFile]], case: str, path: tuple[str, ...], val: Any
) -> None:
    manifest = write_lib(tmp_path, [_mut(make_entry(), path, val)], {"noise/tractor-01.wav": AUDIO})
    with pytest.raises(ValueError, match=re.escape(manifest.name)):
        loader(manifest)


@pytest.mark.parametrize("loader", LOADERS, ids=["read_manifest", "load_noise"])
@pytest.mark.parametrize(
    "raw",
    [
        "",
        "file: noise/a.wav\n",
        "[]\n",
        "- file: [unclosed\n",
    ],
    ids=["empty_file", "mapping", "empty_list", "broken_yaml"],
)
def test_bad_yaml_refused(tmp_path: Path, loader: Callable[[Path], list[NoiseFile]], raw: str) -> None:
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(manifest.name)):
        loader(manifest)


@pytest.mark.parametrize("loader", LOADERS, ids=["read_manifest", "load_noise"])
def test_duplicate_yaml_key_refused(tmp_path: Path, loader: Callable[[Path], list[NoiseFile]]) -> None:
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        (
            "- file: noise/a.wav\n  kind: field_noise\n  kind: field_noise\n"
            "  url: https://example.com/a.wav\n  source: {origin: x, recorded_by: y}\n"
            "  licence: {name: CC0, reference: https://creativecommons.org/publicdomain/zero/1.0/}\n"
            f"  sha256: '{'0' * 64}'\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate key"):
        loader(manifest)


@pytest.mark.parametrize("loader", LOADERS, ids=["read_manifest", "load_noise"])
@pytest.mark.parametrize(
    "entries",
    [
        [make_entry(), make_entry()],
        [make_entry("noise/good.wav", AUDIO), _mut(make_entry("noise/bad.wav", b"b"), ("licence",))],
    ],
    ids=["duplicate_file", "one_bad_among_good"],
)
def test_bad_library_refused(
    tmp_path: Path, loader: Callable[[Path], list[NoiseFile]], entries: list[dict[str, Any]]
) -> None:
    audio = {"noise/tractor-01.wav": AUDIO, "noise/good.wav": AUDIO, "noise/bad.wav": b"b"}
    manifest = write_lib(tmp_path, entries, audio)
    with pytest.raises(ValueError, match=re.escape(manifest.name)):
        loader(manifest)


def test_load_noise_missing_and_wrong_checksum(tmp_path: Path) -> None:
    missing = write_lib(tmp_path / "m", [make_entry()])
    with pytest.raises(ValueError) as exc:
        load_noise(missing)
    assert "noise/tractor-01.wav" in str(exc.value) and "make evals-noise" in str(exc.value)

    wrong = write_lib(tmp_path / "w", [make_entry()], {"noise/tractor-01.wav": b"wrong"})
    with pytest.raises(ValueError) as exc:
        load_noise(wrong)
    assert "noise/tractor-01.wav" in str(exc.value) and "checksum" in str(exc.value)


def test_committed_manifest() -> None:
    entries = read_manifest(MANIFEST)
    assert len(entries) >= 10
    for entry in entries:
        assert entry.licence is not None
        ref = entry.licence.reference
        assert ref.startswith("https://creativecommons.org/")
        assert "/by-nc" not in ref.lower() and "sampling" not in ref.lower()
