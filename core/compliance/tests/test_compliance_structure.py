"""Structural guards for core/compliance (P0-12).

AST-based (not text-grep) so docstrings and identifiers cannot trip them
(MEM-026/030 lesson applied at authoring time):

1. the package imports no market-data/network/DB shim (yfinance, HTTP
   clients, sockets, supabase) and nothing from the legacy ``agents``
   tree — the legacy shariah agent was I/O-heavy; the port must stay a
   pure kernel plus an injected-read gate;
2. the mandated pipeline order places ``shariah_gate`` before ``risk``
   and ``size`` (the composition contract P0-14 wires).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE_DIR = Path(__file__).resolve().parents[1]
PIPELINE_INIT = Path(__file__).resolve().parents[2] / "pipeline" / "__init__.py"

FORBIDDEN_ROOTS: frozenset[str] = frozenset(
    {
        "yfinance",
        "requests",
        "httpx",
        "urllib",
        "urllib3",
        "socket",
        "aiohttp",
        "supabase",
        "psycopg",
        "agents",
    }
)


def _production_modules() -> list[Path]:
    return sorted(
        path
        for path in PACKAGE_DIR.glob("*.py")
        if path.name != "__init__.py" or path.read_text(encoding="utf-8").strip() != ""
    )


def _import_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_compliance_imports_no_io_or_legacy_modules() -> None:
    modules = _production_modules()
    assert modules, "core/compliance must contain production modules"
    for path in modules:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        roots = _import_roots(tree)
        violations = roots & FORBIDDEN_ROOTS
        assert not violations, (
            f"{path.name} imports forbidden roots: {sorted(violations)}"
        )


def test_mandated_pipeline_order_puts_shariah_gate_before_risk_and_size() -> None:
    """The pipeline composition docstring (established P0-1, wired P0-14)
    is the ordering mandate: signal, validate, shariah_gate, risk, size…"""
    docstring = ast.get_docstring(ast.parse(PIPELINE_INIT.read_text(encoding="utf-8")))
    assert docstring is not None, "pipeline __init__ must document the order"
    order = docstring.replace(",", " ").split()
    gate_pos = order.index("shariah_gate")
    assert gate_pos < order.index("risk") < order.index("size"), docstring


@pytest.mark.parametrize("path", [PIPELINE_INIT])
def test_order_guard_reads_a_live_file(path: Path) -> None:
    assert path.is_file(), f"missing {path}"
