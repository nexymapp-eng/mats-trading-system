"""P1-5-F1 micro-fix tests — the report CLI's fail-closed ``--out`` guard.

The commit security gate flagged ``report.py``'s output write as a path
traversal surface (argv-controlled). The neutralizer derives the output
location EXCLUSIVELY from the payload's own directory (the one the CLI
already reads) and basename-strips the ``--out`` argument, so no argv text
can add a directory or escape the tree. These tests pin that behaviour
without touching the P1-4 report-content contracts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from backtester.report import _safe_output_path

if TYPE_CHECKING:
    from pathlib import Path


class TestSafeOutputPath:
    def test_bare_name_lands_beside_the_payload(self, tmp_path: Path) -> None:
        payload = tmp_path / "payload.json"
        payload.touch()
        out = _safe_output_path("report.md", str(payload))
        assert out == str(tmp_path / "report.md")

    def test_directory_components_are_ignored(self, tmp_path: Path) -> None:
        payload = tmp_path / "payload.json"
        payload.touch()
        sneaky = "../elsewhere/report.md"
        assert _safe_output_path(sneaky, str(payload)) == str(tmp_path / "report.md")

    def test_traversal_only_text_neutralized(self, tmp_path: Path) -> None:
        payload = tmp_path / "payload.json"
        payload.touch()
        sneaky = "sub/../../evil.md"
        assert _safe_output_path(sneaky, str(payload)) == str(tmp_path / "evil.md")

    @pytest.mark.parametrize("bare", ["", ".", ".."])
    def test_nameless_out_refused(self, tmp_path: Path, bare: str) -> None:
        payload = tmp_path / "payload.json"
        payload.touch()
        with pytest.raises(ValueError, match="bare file name"):
            _safe_output_path(bare, str(payload))
