"""C1 structural guard: ``strategy/`` must not reach for the config layer.

P0-16-F1 (debt-ledger 154 / REVIEW-2026-09-14 §4-6). The review found
``core/strategy/timeframes.py`` importing ``core.config.params.get_params``
and reading ``params.yaml`` on first call — a literal violation of C1 ("لا
قراءة ملفات" inside the pure strategy package) that the existing
TEXT-based purity guards could not see: the offence looked like an
ordinary import, and no forbidden token appeared in the source.

This guard looks at the syntax instead of the words:

* it parses every PRODUCTION module of ``core/strategy/`` (``tests/`` is
  excluded on purpose: a test may legitimately load the real params file
  to build the object the calling layer would inject);
* it flags any import from ``core.config*`` and any reference to the
  loader names (``get_params`` / ``load_params`` / ``DEFAULT_PARAMS_PATH``);
* docstrings and comments are NOT scanned — this file's own subject text
  names the forbidden module, and an AST walk cannot be tripped by prose
  (the mirror image of the MEM-026/MEM-030 lesson).

``test_guard_flags_the_offence_it_forbids`` is the control that keeps this
file honest: the same checker is run over sources that DO contain the
violation and must report them, so a broken checker cannot pass silently.
"""

from __future__ import annotations

import ast
from pathlib import Path

STRATEGY_DIR = Path(__file__).resolve().parents[1]

FORBIDDEN_MODULES: tuple[str, ...] = ("core.config",)
FORBIDDEN_NAMES: tuple[str, ...] = (
    "get_params",
    "load_params",
    "DEFAULT_PARAMS_PATH",
)


def _production_modules() -> list[Path]:
    """Every ``.py`` under ``core/strategy/`` except tests and caches."""
    return sorted(
        path
        for path in STRATEGY_DIR.rglob("*.py")
        if "tests" not in path.parts and "__pycache__" not in path.parts
    )


def _offenders_in_source(name: str, source: str) -> list[str]:
    """AST walk for config imports / loader names; returns offence strings."""
    offenders: list[str] = []
    tree = ast.parse(source, filename=name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if any(
                    alias.name == module or alias.name.startswith(f"{module}.")
                    for module in FORBIDDEN_MODULES
                ):
                    offenders.append(f"{name}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if any(
                module == forbidden or module.startswith(f"{forbidden}.")
                for forbidden in FORBIDDEN_MODULES
            ):
                offenders.append(f"{name}: from {module} import ...")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            offenders.append(f"{name}: name {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_NAMES:
            offenders.append(f"{name}: attribute .{node.attr}")
    return offenders


def test_strategy_production_modules_never_import_the_config_layer() -> None:
    modules = _production_modules()
    # Non-vacuity: a scan over zero files would be green for the wrong reason.
    assert len(modules) >= 6, [p.name for p in modules]

    offenders: list[str] = []
    for path in modules:
        offenders.extend(
            _offenders_in_source(
                str(path.relative_to(STRATEGY_DIR)), path.read_text(encoding="utf-8")
            )
        )
    assert offenders == [], (
        "core/strategy production modules must receive params by injection "
        f"(C1) — offenders: {offenders}"
    )


def test_guard_flags_the_offence_it_forbids() -> None:
    """Control: the checker must report the very patterns it forbids."""
    assert (
        _offenders_in_source("control.py", "from core.config.params import get_params")
        != []
    )
    assert _offenders_in_source("control.py", "import core.config.params") != []
    assert _offenders_in_source("control.py", "value = get_params().strategy") != []
    assert _offenders_in_source("control.py", "def f(x):\n    return x\n") == []
