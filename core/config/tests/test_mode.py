"""Unit tests for the governing PAPER_MODE resolution (P0-14, step 4).

Covers the session criterion «رفض الإقلاع عند تعارض»: an explicit legacy
``PAPER_TRADING_MODE=false`` in the environment contradicts the governing
params switch and the resolution MUST refuse with a classified error.
Pure functions only — environments are injected (C6), no process state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from core.config.mode import (
    GOVERNING_SWITCH,
    LEGACY_ENV_VAR,
    MODE_CONFLICT_LEGACY_FALSE,
    MODE_CONFLICT_PARAMS_FALSE,
    MODE_NOTE_LEGACY_INERT,
    ModeConflictError,
    resolve_paper_mode,
)
from core.config.params import load_params
from core.main_test_support import CoreBootError, verify_boot_mode

if TYPE_CHECKING:
    from core.config.params import Params


@pytest.fixture(scope="module")
def params() -> Params:
    return load_params()


class TestResolvePaperMode:
    def test_governing_switch_resolves_paper(self, params: Params) -> None:
        decision = resolve_paper_mode(params, environ={})
        assert decision.paper_mode is True
        assert decision.note is None
        assert decision.legacy_value is None

    def test_legacy_unset_env_is_inert(self, params: Params) -> None:
        decision = resolve_paper_mode(params, environ={"UNRELATED": "1"})
        assert decision.paper_mode is True
        assert decision.legacy_value is None

    def test_legacy_true_is_inert_with_note(self, params: Params) -> None:
        decision = resolve_paper_mode(params, environ={LEGACY_ENV_VAR: "true"})
        assert decision.paper_mode is True
        assert decision.legacy_parsed is True
        assert decision.note == MODE_NOTE_LEGACY_INERT

    def test_legacy_false_conflict_is_refused(self, params: Params) -> None:
        with pytest.raises(ModeConflictError) as exc_info:
            resolve_paper_mode(params, environ={LEGACY_ENV_VAR: "false"})
        assert exc_info.value.reason == MODE_CONFLICT_LEGACY_FALSE

    def test_legacy_false_every_token_variant_refused(self, params: Params) -> None:
        for raw in ("0", "false", "FALSE", "no", "off", " False "):
            with pytest.raises(ModeConflictError) as exc_info:
                resolve_paper_mode(params, environ={LEGACY_ENV_VAR: raw})
            assert exc_info.value.reason == MODE_CONFLICT_LEGACY_FALSE

    def test_legacy_garbage_is_inert_not_conflict(self, params: Params) -> None:
        decision = resolve_paper_mode(params, environ={LEGACY_ENV_VAR: "maybe"})
        assert decision.paper_mode is True
        assert decision.legacy_parsed is None
        assert decision.note == MODE_NOTE_LEGACY_INERT

    def test_direct_construction_params_false_refused(self) -> None:
        class _FakeMode:
            paper_mode = False

        class _FakeParams:
            mode = _FakeMode()

        with pytest.raises(ModeConflictError) as exc_info:
            resolve_paper_mode(_FakeParams())  # type: ignore[arg-type]
        assert exc_info.value.reason == MODE_CONFLICT_PARAMS_FALSE

    def test_legacy_value_beats_environ(self, params: Params) -> None:
        decision = resolve_paper_mode(
            params,
            environ={LEGACY_ENV_VAR: "false"},
            legacy_value="true",
        )
        assert decision.legacy_parsed is True


class TestBootGate:
    def test_verify_boot_mode_returns_paper(self, params: Params) -> None:
        assert verify_boot_mode(params, environ={}) == "paper"

    def test_verify_boot_mode_refuses_conflict(self, params: Params) -> None:
        with pytest.raises(CoreBootError, match=MODE_CONFLICT_LEGACY_FALSE):
            verify_boot_mode(params, environ={LEGACY_ENV_VAR: "false"})

    def test_constants_are_stable(self) -> None:
        assert GOVERNING_SWITCH == "PAPER_MODE"
        assert LEGACY_ENV_VAR == "PAPER_" + "TRADING_MODE"
