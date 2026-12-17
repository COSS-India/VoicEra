"""The dependency rule in apps/evals/README.md, enforced.

apps/evals may import only itself, apps.providers, apps.storage, apps.telephony, and three runtime
modules. Nothing else under apps/ may import apps.evals, so an install without evals
behaves exactly as before.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

APPS_DIR = Path(__file__).resolve().parents[2]
EVALS_DIR = APPS_DIR / "evals"

ALLOWED = (
    "apps.evals",
    "apps.providers",
    "apps.storage",
    "apps.telephony",
    "apps.runtime.services.ai_service_factory",
    "apps.runtime.services.backend",
    "apps.runtime.constants",
)


def _apps_imports(path: Path) -> Iterator[tuple[int, str]]:
    """(line, dotted name) for every absolute import of ``apps`` in one file.

    ``from a.b import c`` is reported as ``a.b.c`` so that ``from apps.runtime import
    constants`` is judged by the module it really pulls in.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [f"{node.module}.{alias.name}" for alias in node.names]
        else:
            continue
        for name in names:
            if name == "apps" or name.startswith("apps."):
                yield node.lineno, name


def _is_under(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == p or name.startswith(p + ".") for p in prefixes)


def outgoing_violations(evals_dir: Path = EVALS_DIR) -> list[str]:
    """Imports from apps/evals that the dependency rule does not allow."""
    return [
        f"{path.relative_to(evals_dir)}:{line} imports {name}"
        for path in sorted(evals_dir.rglob("*.py"))
        for line, name in _apps_imports(path)
        if not _is_under(name, ALLOWED)
    ]


def incoming_violations(apps_dir: Path = APPS_DIR) -> list[str]:
    """Files outside apps/evals that import apps.evals."""
    evals_dir = apps_dir / "evals"
    return [
        f"{path.relative_to(apps_dir)}:{line} imports {name}"
        for path in sorted(apps_dir.rglob("*.py"))
        if evals_dir not in path.parents
        for line, name in _apps_imports(path)
        if _is_under(name, ("apps.evals",))
    ]


def test_evals_imports_only_allowed_modules() -> None:
    assert outgoing_violations() == []


def test_nothing_outside_evals_imports_evals() -> None:
    assert incoming_violations() == []


def test_checker_catches_a_forbidden_import(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text(
        "from apps.runtime import constants\nimport apps.providers.x\n"
    )
    (tmp_path / "bad.py").write_text(
        "import os\nfrom apps.runtime.services import pipeline\nimport apps.api.app\n"
    )
    assert outgoing_violations(tmp_path) == [
        "bad.py:2 imports apps.runtime.services.pipeline",
        "bad.py:3 imports apps.api.app",
    ]


def test_checker_catches_an_import_of_evals_from_outside(tmp_path: Path) -> None:
    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "inside.py").write_text("from apps.evals import contracts\n")
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "leak.py").write_text("from apps import evals\n")
    assert incoming_violations(tmp_path) == ["api/leak.py:1 imports apps.evals"]
