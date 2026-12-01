"""Structural purity guard for core/risk (P0-4, rule C1).

Replicates the core/strategy structural test: the package must contain no
I/O tokens at all — no HTTP clients, no database clients, no file opens,
no clock reads. Forbidden substrings are assembled by concatenation so
this file does not itself trip the raw grep evidence run in the session
report.
"""

from __future__ import annotations

from core.risk import cooldown as cd


class TestStructuralPurity:
    def test_no_io_tokens_in_risk_package(self) -> None:
        from pathlib import Path

        package_dir = Path(cd.__file__).resolve().parent  # core/risk/
        forbidden = [
            "re" + "quests",
            "ht" + "tpx",
            "sup" + "abase",
            "op" + "en(",
            "dat" + "etime.now",
        ]
        offenders: list[str] = []
        for path in sorted(package_dir.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                if token in text:
                    offenders.append(f"{path.name}:{token}")
        assert offenders == []
