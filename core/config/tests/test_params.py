"""Unit tests for the params loader (P0-1 acceptance criteria).

Normal, boundary, and failure cases per §4.5: a valid load, the mandatory
meta attribution, boot-time range rejection, locked safety values (R1/R7),
the timing-chain consistency check, and the deterministic fingerprint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import yaml
from core.config.params import (
    DEFAULT_PARAMS_PATH,
    ParamsError,
    get_params,
    load_params,
    params_fingerprint,
)

if TYPE_CHECKING:
    from pathlib import Path

REPO_PARAMS = DEFAULT_PARAMS_PATH

# Sentinel meaning "delete this key" in _write_params overrides.
DELETE = ...


def _write_params(tmp_path: Path, overrides: dict[str, Any] | None = None) -> Path:
    """Write a mutated copy of the repo params.yaml into tmp_path."""
    raw: dict[str, Any] = yaml.safe_load(REPO_PARAMS.read_text(encoding="utf-8"))
    if overrides:
        for dotted, value in overrides.items():
            target: dict[str, Any] = raw
            parts = dotted.split(".")
            for part in parts[:-1]:
                target = target[part]
            if value is DELETE:
                del target[parts[-1]]
            else:
                target[parts[-1]] = value
    path = tmp_path / "params.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path


class TestValidLoad:
    def test_repository_params_load_and_pass_all_validators(self) -> None:
        params = load_params(REPO_PARAMS)
        assert params.mode.paper_only is True
        assert params.mode.reference_equity == 1000.0
        assert params.risk.risk_per_trade.fraction == 0.02
        assert params.risk.sizing.method == "risk_budget"
        assert params.risk.sizing.worst_case_buffer_bps == 50
        assert params.risk.sizing.min_stop_to_spread_k == 3.0
        assert params.risk.sizing.atr_stop_multiplier == 1.2
        assert params.risk.sizing.min_stop_pct_of_price == 0.004
        assert params.risk.position.max_concurrent == 4
        assert params.risk.position.max_notional_pct_of_equity == 0.40
        assert params.risk.position.min_notional == 50.0
        assert params.risk.position.allow_overnight is False
        assert params.risk.stops.daily_halt_pct == 0.05
        assert params.risk.stops.weekly_halt_pct == 0.10
        assert params.risk.stops.kill_switch_pct == 0.25
        assert params.risk.cooldown_after_daily_halt_hours == 4
        assert params.execution.entry_order_type == "marketable_limit"
        assert params.execution.max_entry_slippage_bps == 15
        assert params.execution.eod_flatten_time_et == "15:45"
        assert params.execution.eod_flatten_deadline_et == "16:05"
        assert params.execution.no_new_entries_after_et == "15:15"
        assert params.pipeline.risk_check_timeout_ms == 2000
        assert params.strategy.min_score == 65
        assert params.strategy.uses_ai_signal is False
        assert params.ai_advisor.writes_to_decision_path is False

    def test_cached_accessor_returns_same_tree(self) -> None:
        get_params.cache_clear()
        first = get_params()
        second = get_params()
        assert first is second
        get_params.cache_clear()

    def test_fingerprint_is_stable_and_content_sensitive(self, tmp_path: Path) -> None:
        baseline = params_fingerprint(load_params(REPO_PARAMS))
        assert baseline == params_fingerprint(load_params(REPO_PARAMS))
        mutated = load_params(_write_params(tmp_path, {"strategy.min_score": 66}))
        assert params_fingerprint(mutated) != baseline


class TestMetaAttribution:
    def test_missing_change_reason_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"meta.change_reason": DELETE})
        with pytest.raises(ParamsError, match="change_reason"):
            load_params(path)

    def test_empty_changed_by_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"meta.changed_by": ""})
        with pytest.raises(ParamsError, match="changed_by"):
            load_params(path)

    def test_unparsable_version_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"meta.version": "v0.1"})
        with pytest.raises(ParamsError, match="version"):
            load_params(path)


class TestRangeRejection:
    def test_fraction_above_five_pct_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"risk.risk_per_trade.fraction": 0.10})
        with pytest.raises(ParamsError, match="fraction"):
            load_params(path)

    def test_fraction_boundary_five_pct_is_accepted(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"risk.risk_per_trade.fraction": 0.05})
        params = load_params(path)
        assert params.risk.risk_per_trade.fraction == 0.05

    def test_max_concurrent_outside_range_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="max_concurrent"):
            load_params(_write_params(tmp_path, {"risk.position.max_concurrent": 20}))
        with pytest.raises(ParamsError, match="max_concurrent"):
            load_params(_write_params(tmp_path, {"risk.position.max_concurrent": 0}))

    def test_stops_threshold_ordering_is_enforced(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"risk.stops.weekly_halt_pct": 0.04})
        with pytest.raises(ParamsError, match="daily_halt < weekly_halt < kill_switch"):
            load_params(path)

    def test_non_positive_atr_stop_multiplier_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"risk.sizing.atr_stop_multiplier": 0})
        with pytest.raises(ParamsError, match="atr_stop_multiplier"):
            load_params(path)

    def test_min_stop_pct_of_price_out_of_range_is_rejected(
        self, tmp_path: Path
    ) -> None:
        path = _write_params(tmp_path, {"risk.sizing.min_stop_pct_of_price": 1.5})
        with pytest.raises(ParamsError, match="min_stop_pct_of_price"):
            load_params(path)


class TestPipelineSection:
    """The P0-6 fail-closed gate deadline (pipeline.risk_check_timeout_ms)."""

    def test_repository_risk_check_timeout_loads(self) -> None:
        params = load_params(REPO_PARAMS)
        assert params.pipeline.risk_check_timeout_ms == 2000

    def test_zero_timeout_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="risk_check_timeout_ms"):
            load_params(_write_params(tmp_path, {"pipeline.risk_check_timeout_ms": 0}))

    def test_timeout_above_sanity_ceiling_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="risk_check_timeout_ms"):
            load_params(
                _write_params(tmp_path, {"pipeline.risk_check_timeout_ms": 60_001})
            )

    def test_timeout_boundary_is_accepted(self, tmp_path: Path) -> None:
        params = load_params(
            _write_params(tmp_path, {"pipeline.risk_check_timeout_ms": 60_000})
        )
        assert params.pipeline.risk_check_timeout_ms == 60_000


class TestLockedSafetyValues:
    def test_paper_only_false_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"mode.paper_only": False})
        with pytest.raises(ParamsError, match="paper_only"):
            load_params(path)

    def test_uses_ai_signal_true_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"strategy.uses_ai_signal": True})
        with pytest.raises(ParamsError, match="uses_ai_signal"):
            load_params(path)

    def test_ai_writes_to_decision_path_true_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"ai_advisor.writes_to_decision_path": True})
        with pytest.raises(ParamsError, match="writes_to_decision_path"):
            load_params(path)

    def test_allow_overnight_true_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"risk.position.allow_overnight": True})
        with pytest.raises(ParamsError, match="allow_overnight"):
            load_params(path)


class TestTimingChain:
    def test_broken_flatten_order_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"execution.eod_flatten_time_et": "17:30"})
        with pytest.raises(ParamsError, match="timing chain"):
            load_params(path)

    def test_invalid_hhmm_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"execution.no_new_entries_after_et": "24:15"})
        with pytest.raises(ParamsError, match="HH:MM"):
            load_params(path)


class TestFailClosedIO:
    def test_missing_file_raises_params_error(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="not found"):
            load_params(tmp_path / "does-not-exist.yaml")

    def test_malformed_yaml_raises_params_error(self, tmp_path: Path) -> None:
        path = tmp_path / "params.yaml"
        path.write_text("mode: [broken\n  yaml", encoding="utf-8")
        with pytest.raises(ParamsError, match="cannot read"):
            load_params(path)

    def test_non_mapping_top_level_is_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "params.yaml"
        path.write_text("- just\n- a\n- list\n", encoding="utf-8")
        with pytest.raises(ParamsError, match="YAML mapping"):
            load_params(path)

    def test_unknown_extra_field_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"mode.some_new_knob": 1})
        with pytest.raises(ParamsError, match="extra_forbidden"):
            load_params(path)


class TestTimeframeMatrix:
    """FIX-A7 (P0-11): the two matrix lists are disjoint by construction —
    the legacy defect class (a context frame such as ``1d`` appearing as
    executable) must be unrepresentable at load time."""

    def test_repository_matrix_is_disjoint(self) -> None:
        params = load_params(REPO_PARAMS)
        assert (
            set(params.strategy.execution_timeframes)
            & set(params.strategy.context_timeframes)
        ) == set()

    def test_overlapping_matrix_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(
            tmp_path,
            {"strategy.context_timeframes": ["1d", "1h"]},
        )
        with pytest.raises(ParamsError, match="FIX-A7"):
            load_params(path)


class TestComplianceBlock:
    """P0-12: the compliance.shariah_gate block — the static haram screens
    (ported verbatim from the legacy criteria lists) plus the §11.1
    re-review horizon are the only config the R8 gate may read."""

    def test_repository_compliance_block_loads_with_legacy_lists(self) -> None:
        params = load_params(REPO_PARAMS)
        gate = params.compliance.shariah_gate
        assert gate.re_review_months == 6
        screens = gate.static_screens
        assert screens.haram_sectors == {
            "Financial Services": "Conventional Banking & Insurance"
        }
        assert "Banks—Diversified" in screens.haram_industries
        assert "Beverages—Brewers" in screens.haram_industries
        assert len(screens.haram_industries) == 17
        assert len(screens.haram_industry_substrings) == 12
        substrings = {
            entry.substring: entry.reason for entry in screens.haram_industry_substrings
        }
        assert substrings["bank"] == "Conventional Banking"
        assert substrings["pork"] == "Pork-related"

    def test_blank_reason_in_static_list_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(
            tmp_path,
            {"compliance.shariah_gate.static_screens.haram_sectors": {"Tobacco": ""}},
        )
        with pytest.raises(ParamsError, match="non-empty"):
            load_params(path)

    def test_blank_substring_entry_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(
            tmp_path,
            {
                "compliance.shariah_gate.static_screens.haram_industry_substrings": [
                    {"substring": "  ", "reason": "Alcohol"}
                ]
            },
        )
        with pytest.raises(ParamsError, match="substring"):
            load_params(path)

    def test_zero_re_review_months_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"compliance.shariah_gate.re_review_months": 0})
        with pytest.raises(ParamsError, match="re_review_months"):
            load_params(path)

    def test_unknown_compliance_field_is_rejected(self, tmp_path: Path) -> None:
        path = _write_params(tmp_path, {"compliance.shariah_gate.auto_approve": True})
        with pytest.raises(ParamsError, match="extra_forbidden"):
            load_params(path)
