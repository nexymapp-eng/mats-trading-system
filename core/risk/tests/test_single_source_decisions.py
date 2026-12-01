"""Single-source risk-decision guard for core/ (P0-7, FIX-A2).

The FIX-A2 acceptance predicate: outside ``core/risk/`` and
``core/config/`` no live file may override, raise, or re-assign a risk
threshold. Every threshold must reach the decision path through
``core.config.params`` and the ``from_params`` constructors of
``core.risk`` (R5) — never through in-code adjustment.

Session evidence command (pathspec form; git grep 2.44 has no GNU
``--exclude-dir``):

    git grep -nEi "override|threshold\\s*\\+\\=|min_score\\s*=" -- core/ ':!*tests*'

Forbidden patterns are assembled by concatenation so this file does not
itself trip the raw grep evidence run in the session report.
"""

from __future__ import annotations

import re
from pathlib import Path

import core

# Only the risk unit and the params loader may carry these tokens.
ALLOWED_TOP_PACKAGES: tuple[str, ...] = ("risk", "config")

# Case-insensitive token: the legacy override mechanisms (workflow.py
# BTC bearish override, btc_proxy.py in-module gates) all hinge on it.
_OVERRIDE_TOKEN = "over" + "ride"
# threshold +=  (the legacy effective_threshold bump pattern)
_THRESHOLD_RAISE = "threshold" + r"\s*\+\="
# min_score =  (re-assigning the decision threshold in code)
_MIN_SCORE_ASSIGN = "min_score" + r"\s*="


def _scannable_files() -> list[tuple[Path, str]]:
    """Yield (relative_path, text) for every non-test ``core/`` module."""
    core_root = Path(core.__file__).resolve().parent
    files: list[tuple[Path, str]] = []
    for path in sorted(core_root.rglob("*.py")):
        rel = path.relative_to(core_root)
        if any("tests" in part or "__pycache__" in part for part in rel.parts):
            continue
        files.append((rel, path.read_text(encoding="utf-8")))
    return files


class TestSingleSourceRiskDecisions:
    def test_no_override_token_outside_risk_and_config(self) -> None:
        offenders: list[str] = []
        for rel, text in _scannable_files():
            if rel.parts[0] in ALLOWED_TOP_PACKAGES:
                continue
            if _OVERRIDE_TOKEN in text.lower():
                offenders.append(str(rel))
        assert offenders == [], f"override tokens outside risk/config: {offenders}"

    def test_no_threshold_raise_or_min_score_reassignment(self) -> None:
        patterns = (
            re.compile(_THRESHOLD_RAISE, re.IGNORECASE),
            re.compile(_MIN_SCORE_ASSIGN, re.IGNORECASE),
        )
        offenders: list[str] = []
        for rel, text in _scannable_files():
            if rel.parts[0] in ALLOWED_TOP_PACKAGES:
                continue
            for pattern in patterns:
                if pattern.search(text):
                    offenders.append(f"{rel}:{pattern.pattern}")
        assert offenders == [], f"threshold mutations outside risk/config: {offenders}"
