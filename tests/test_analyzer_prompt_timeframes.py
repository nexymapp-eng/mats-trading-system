"""FIX-A7 prompt-defect closure tests (P0-11; re-pointed in P0-16-F1).

The analyzer's market-context block must derive its timeframe count and
its alignment rows from the params matrix (``strategy.execution_timeframes``
via the single reader in ``core.strategy.timeframes``). The audited defect
hardcoded "/4 bullish timeframes" and listed a ``1d`` row the legacy scan
never produced (always rendered N/A). These tests extract the count token
and the frame rows from the rendered prompt and assert they equal the
params matrix — no frame literal is hardcoded in the assertions, so the
tests keep holding if the matrix moves in params.

C1 (P0-16-F1): the reader no longer reads params itself — the analyzer (the
calling layer) does, and hands the matrix over. The reader-side API is
therefore ``timeframe_matrix(get_params().strategy)``, and the reflection
test below monkeypatches the ANALYZER's params source, which is where the
read now lives.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import TYPE_CHECKING

from agents.technical_analysis.analyzer import build_analysis_prompt
from core.config.params import get_params
from core.strategy.timeframes import timeframe_matrix

if TYPE_CHECKING:
    import pytest

_CONSENSUS_RE = re.compile(r"(\d+)/(\d+) bullish timeframes")
_ROW_RE = re.compile(r"^  \* ([0-9]+[mhd]):", re.MULTILINE)


def _matrix_execution() -> tuple[str, ...]:
    """The repository matrix, through the same reader the analyzer uses."""
    return timeframe_matrix(get_params().strategy).execution


def _prompt() -> str:
    indicators = {
        "mtf_consensus": "Bullish",
        "bullish_tf_count": 2,
        "mtf_alignment": {"4h": "Bullish", "1h": "Neutral", "15m": "Bullish"},
    }
    return build_analysis_prompt("AAPL", "5m", indicators, None)


class TestPromptTimeframeMatrix:
    def test_count_is_derived_from_params_matrix(self) -> None:
        matches = _CONSENSUS_RE.findall(_prompt())
        assert matches == [("2", str(len(_matrix_execution())))]

    def test_rendered_rows_equal_params_execution_frames(self) -> None:
        rows = set(_ROW_RE.findall(_prompt()))
        assert rows == set(_matrix_execution())

    def test_context_frame_is_not_rendered_as_executable(self) -> None:
        rendered = set(_ROW_RE.findall(_prompt()))
        context_frames = set(get_params().strategy.context_timeframes)
        assert rendered & context_frames == set()

    def test_prompt_follows_a_changed_params_source(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Reflection with teeth: a DIFFERENT matrix must reach the prompt.

        Monkeypatches the analyzer's params source (the injection point after
        the C1 change) with a two-frame matrix; the rendered rows and the
        denominator must follow it. A prompt that ignored the injected source
        — the original FIX-A7 defect — fails here.
        """
        fake_params = SimpleNamespace(
            strategy=SimpleNamespace(
                execution_timeframes=["1m", "3m"],
                context_timeframes=["1d"],
            )
        )
        monkeypatch.setattr(
            "agents.technical_analysis.analyzer.get_params", lambda: fake_params
        )

        prompt = _prompt()
        assert set(_ROW_RE.findall(prompt)) == {"1m", "3m"}
        assert _CONSENSUS_RE.findall(prompt) == [("2", "2")]
