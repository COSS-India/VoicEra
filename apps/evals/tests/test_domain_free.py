"""Production eval code and configs stay free of domain-specific words."""

from __future__ import annotations

import re
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"tests", "fixtures", "assets"}
SUFFIXES = {".py", ".yaml", ".json"}
FORBIDDEN = re.compile(
    r"farm|crop|agri|cotton|kisan|bollworm|pesticide|कापूस|शेतकरी",
    re.IGNORECASE,
)


def test_evals_is_domain_free() -> None:
    files = [
        path
        for path in sorted(EVALS_DIR.rglob("*"))
        if path.is_file()
        and path.suffix in SUFFIXES
        and not (SKIP_DIRS & set(path.relative_to(EVALS_DIR).parts[:-1]))
    ]
    assert len(files) >= 30
    hits = [
        f"{path.relative_to(EVALS_DIR)}:{lineno}: {line.strip()}"
        for path in files
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
        if FORBIDDEN.search(line)
    ]
    assert not hits, "\n".join(hits)
