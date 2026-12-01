"""Automated import-graph guard for FIX-A9 (P0-13 session criterion 3).

The governing test of the session: an AST scan (not an eyeball review)
proves that every module under ``core/strategy/`` and ``core/pipeline/``
— including their tests — imports NO AI/advisor module. Combined with
the behavioral governor in ``core/advisor/tests/test_no_decision_effect.py``
this is the structural lock on R7: the decision kernel cannot reach the
advisory layer.

Method: parse each file, walk ``ast.Import``/``ast.ImportFrom`` nodes,
and compare every imported module name (absolute or relative) against
the forbidden-token set. Tokens are assembled by concatenation (MEM-026)
so this file cannot trip itself; AST matching also keeps docstrings and
comments out of scope — only real imports count.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from core import pipeline as pipeline_pkg
from core import strategy as strategy_pkg

# Assembled by concatenation (MEM-026): a raw textual search for these
# must not match this file's own source, and the pipeline isolation
# evidence grep runs over real files only.
_FORBIDDEN_TOKENS: tuple[str, ...] = (
    "ai" + "_client",
    "ai" + "_cache",
    "adv" + "isor",
    "gem" + "ma",
    "gen" + "ai",
    "goo" + "gle",
)

_GUARDED_PACKAGES: tuple[str, ...] = ("core." + "strategy", "core." + "pipeline")


def _package_dir(module: Any) -> Path:
    return Path(module.__file__).resolve().parent


def _guarded_files() -> list[Path]:
    files: list[Path] = []
    for package_name in _GUARDED_PACKAGES:
        package = __import__(package_name, fromlist=["__path__"])
        package_dir = _package_dir(package)
        files.extend(sorted(package_dir.rglob("*.py")))
    assert files, "guarded packages produced no files — check package roots"
    return files


def _imported_roots(tree: ast.Module) -> set[str]:
    """Collect every imported module name (absolute and relative)."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                found.add(node.module)
            if node.level:
                # relative "from . import x" / "from .mod import y" — the
                # alias names are module names within the package
                found.update(alias.name for alias in node.names)
    return {name for name in found if name}


@pytest.mark.parametrize("source_file", _guarded_files(), ids=lambda p: p.name)
def test_no_ai_or_advisor_imports_in_decision_path(source_file: Path) -> None:
    tree = ast.parse(source_file.read_text(encoding="utf-8"), filename=str(source_file))
    imported = _imported_roots(tree)
    offenders = [
        name
        for name in imported
        for token in _FORBIDDEN_TOKENS
        if token in name.lower()
    ]
    assert offenders == [], (
        f"{source_file} imports AI/advisor modules in the decision path: {offenders} "
        f"(forbidden tokens: {_FORBIDDEN_TOKENS})"
    )


def test_guard_covers_both_decision_path_packages() -> None:
    """The guard itself must actually see the two packages it guards."""
    guarded_dirs = {
        str(_package_dir(__import__(name, fromlist=["__path__"])))
        for name in _GUARDED_PACKAGES
    }
    scanned = {str(path.parent) for path in _guarded_files()}
    assert guarded_dirs <= scanned
    assert str(Path(strategy_pkg.__file__).parent) in guarded_dirs
    assert str(Path(pipeline_pkg.__file__).parent) in guarded_dirs
